#!/usr/bin/env python3
"""Provision a dedicated headless Linux node (Ubuntu/Debian with systemd) for Kern8 Live.

Default is render-only: the plan and every generated file are printed, nothing on the
system changes and no root rights are needed. --out DIR writes the same files into a
staging tree. Only --apply changes the host, and only after an explicit confirmation
(--yes or typing APPLY). The script never partitions, formats or wipes storage and
never writes the service token into a unit file, a process argument or stdout.

Kern8 OS (os/) is not touched: this profile targets a regular Linux installation.
"""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
UNIT = "kern8-live.service"
GOVERNOR_UNIT = "kern8-cpu-performance.service"
SLEEP_TARGETS = ("sleep.target", "suspend.target", "hibernate.target", "hybrid-sleep.target",
                 "suspend-then-hibernate.target")
FORBIDDEN = ("mkfs", "wipefs", "parted", "fdisk", "sgdisk", "dd", "blkdiscard", "shred", "mkswap")
UNSAFE = set('"\\$%;`\n\r\t\'')


class Refused(Exception):
    pass


def path_arg(value, name):
    if (not value.startswith("/") or UNSAFE & set(value) or not value.isprintable()
            or " " in value or any(p in ("", ".", "..") for p in value[1:].split("/"))):
        raise Refused(f"{name} must be an absolute path without spaces, quotes or systemd specifiers")
    return value


def host_arg(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise Refused("--host must be a literal IP address") from None
    if address.is_unspecified or address.is_multicast:
        raise Refused("refusing wildcard bind address; use loopback or the Tailscale IP")
    return str(address)


def tailnet_ip():
    tool = shutil.which("tailscale")
    if not tool:
        raise Refused("tailscale is not installed; pass --tailnet-ip explicitly")
    out = subprocess.run([tool, "ip", "-4"], capture_output=True, text=True, timeout=10)
    first = out.stdout.split()[0] if out.returncode == 0 and out.stdout.split() else ""
    if not first or not ipaddress.ip_address(first) in ipaddress.ip_network("100.64.0.0/10"):
        raise Refused("no Tailscale IPv4 address found; is the node logged in?")
    return first


def options():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = p.add_argument_group("mode")
    mode.add_argument("--out", type=Path, help="write the rendered files into this staging directory")
    mode.add_argument("--apply", action="store_true", help="install on this host (root, Linux, systemd)")
    mode.add_argument("--yes", action="store_true", help="confirm --apply non-interactively")
    svc = p.add_argument_group("service")
    svc.add_argument("--repo", default=str(ROOT), help="Kern8 checkout on the node (WorkingDirectory)")
    svc.add_argument("--python", default="/usr/bin/python3")
    svc.add_argument("--user", default="kern8")
    svc.add_argument("--env-file", default="/etc/kern8/kern8.env")
    svc.add_argument("--port", type=int, default=8787)
    svc.add_argument("--backend", type=int, default=8080)
    bind = svc.add_mutually_exclusive_group()
    bind.add_argument("--host", default="127.0.0.1", help="bind address (loopback by default)")
    bind.add_argument("--tailnet-ip", help="bind only to this Tailscale address")
    bind.add_argument("--tailnet", action="store_true", help="detect the Tailscale IPv4 address and bind to it")
    svc.add_argument("--server", help="llama-server binary for managed mode")
    svc.add_argument("--model", help="GGUF model for managed mode")
    svc.add_argument("--context", type=int, default=4096)
    svc.add_argument("--workers", type=int, default=1)
    svc.add_argument("--capacity", type=int, default=32)
    svc.add_argument("--cpu", action="store_true")
    svc.add_argument("--monitor-gpu", type=int)
    svc.add_argument("--history", action="store_true", help="enable the durable raw history store")
    svc.add_argument("--session-ports", type=int, help="first port of the per-session port pool")
    svc.add_argument("--memory-max", help="systemd MemoryMax, e.g. 85%% or 12G")
    svc.add_argument("--watchdog-sec", type=int, default=30)
    tune = p.add_argument_group("optional host tuning (off unless requested)")
    tune.add_argument("--host-tuning", action="store_true", help="all of --governor --no-sleep --panic-reboot")
    tune.add_argument("--governor", action="store_true", help="CPU scaling governor performance at boot")
    tune.add_argument("--no-sleep", action="store_true", help="mask sleep targets, ignore lid and idle actions")
    tune.add_argument("--panic-reboot", action="store_true", help="kernel.panic=10 and panic on oops")
    a = p.parse_args()
    if a.host_tuning:
        a.governor = a.no_sleep = a.panic_reboot = True
    return a


def validate(a):
    for name in ("repo", "python", "env_file", "server", "model"):
        value = getattr(a, name)
        if value is not None:
            path_arg(value, "--" + name.replace("_", "-"))
    if bool(a.server) != bool(a.model):
        raise Refused("--server and --model belong together")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", a.user) or a.user == "root":
        raise Refused("invalid --user")
    if not re.fullmatch(r"/etc/kern8/[a-zA-Z0-9_-]+\.env", a.env_file):
        raise Refused("--env-file must be a dedicated /etc/kern8/NAME.env")
    if a.monitor_gpu is not None and not 0 <= a.monitor_gpu <= 255:
        raise Refused("invalid --monitor-gpu")
    if a.session_ports is not None:
        first = a.session_ports
        last = first + 32 * 8 - 1
        if first < 1024 or last > 65535 or any(first <= p <= last for p in (a.port, a.backend)):
            raise Refused("invalid or overlapping --session-ports")
    for name, low, high in (("port", 1, 65535), ("backend", 1, 65535), ("context", 64, 32768),
                            ("workers", 1, 8), ("capacity", 1, 64), ("watchdog_sec", 5, 3600)):
        if not low <= getattr(a, name) <= high:
            raise Refused(f"--{name.replace('_', '-')} expected {low}..{high}")
    if a.port == a.backend:
        raise Refused("--port and --backend must differ")
    if a.memory_max is not None and not re.fullmatch(r"(?:[1-9][0-9]*[KMGT]?|(?:[1-9][0-9]?|100)%)", a.memory_max):
        raise Refused("invalid --memory-max")
    if a.tailnet:
        a.bind = tailnet_ip()
    else:
        a.bind = host_arg(a.tailnet_ip or a.host)
    a.tailscale = a.tailnet or a.tailnet_ip is not None
    if a.tailscale and not ipaddress.ip_address(a.bind) in ipaddress.ip_network("100.64.0.0/10"):
        raise Refused("--tailnet-ip must be in 100.64.0.0/10")
    return a


def exec_start(a):
    cmd = [a.python, "-m", "kern8", "--port", str(a.port), "serve", "--host", a.bind,
           "--backend", str(a.backend), "--workers", str(a.workers), "--capacity", str(a.capacity)]
    if a.server:
        cmd += ["--server", a.server, "--model", a.model, "--context", str(a.context)]
    if a.cpu:
        cmd.append("--cpu")
    if a.monitor_gpu is not None:
        cmd += ["--monitor-gpu", str(a.monitor_gpu)]
    if a.history:
        cmd += ["--history-db", "/var/lib/kern8/history.sqlite3"]
    if a.session_ports:
        cmd += ["--session-ports", str(a.session_ports)]
    return " ".join(cmd)


def unit(a):
    after = "network-online.target" + (" tailscaled.service" if a.tailscale else "")
    lines = [
        "# Generated by scripts/node/provision_node.py. Token lives only in the EnvironmentFile.",
        "[Unit]",
        "Description=Kern8 Live local inference service",
        f"Documentation=file://{a.repo}/docs/NODE.md",
        f"After={after}",
        f"Wants={after}",
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        "Type=notify",
        "NotifyAccess=main",
        f"User={a.user}",
        f"Group={a.user}",
        f"WorkingDirectory={a.repo}",
        f"EnvironmentFile={a.env_file}",
        "Environment=PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1",
        f"ExecStart={exec_start(a)}",
        "Restart=always",
        "RestartSec=5",
        "TimeoutStartSec=240",
        "TimeoutStopSec=30",
        f"WatchdogSec={a.watchdog_sec}",
        "OOMPolicy=stop",
        "OOMScoreAdjust=-500",
    ]
    if a.memory_max:
        lines.append(f"MemoryMax={a.memory_max}")
    lines += [
        "StateDirectory=kern8",
        "StateDirectoryMode=0750",
        "UMask=0077",
        "NoNewPrivileges=yes",
        "PrivateTmp=yes",
        "ProtectSystem=strict",
        "ProtectHome=read-only",
        "ProtectKernelTunables=yes",
        "ProtectKernelModules=yes",
        "ProtectControlGroups=yes",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
        "LockPersonality=yes",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ]
    return "\n".join(lines)


def env_template(a):
    return "\n".join([
        "# Kern8 Live environment. Mode 0640 root:%s. Never commit this file." % a.user,
        "# --apply generates KERN8_TOKEN once and keeps an existing value on later runs.",
        "KERN8_TOKEN=<generated on apply, never printed>",
        "",
    ])


def governor_unit():
    return "\n".join([
        "# Generated by scripts/node/provision_node.py",
        "[Unit]",
        "Description=Kern8 node: CPU scaling governor performance",
        "ConditionPathExists=/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor",
        "",
        "[Service]",
        "Type=oneshot",
        "RemainAfterExit=yes",
        "ExecStart=/bin/sh -c 'for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do echo performance > \"$g\" || true; done'",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])


def sysctl():
    return "# Generated by scripts/node/provision_node.py: reboot 10 s after a kernel panic\nkernel.panic = 10\nkernel.panic_on_oops = 1\n"


def logind():
    return "\n".join([
        "# Generated by scripts/node/provision_node.py: headless node never sleeps",
        "[Login]",
        "HandleSuspendKey=ignore",
        "HandleHibernateKey=ignore",
        "HandleLidSwitch=ignore",
        "HandleLidSwitchExternalPower=ignore",
        "HandleLidSwitchDocked=ignore",
        "IdleAction=ignore",
        "",
    ])


def agents_md(a):
    host = a.bind
    address = f"[{host}]" if ":" in host else host
    tuning = [name for flag, name in ((a.governor, "CPU governor performance"),
                                      (a.no_sleep, "sleep and suspend disabled"),
                                      (a.panic_reboot, "auto-reboot 10 s after kernel panic")) if flag]
    return "\n".join([
        "# Kern8 Node",
        "",
        f"- Service: {UNIT} (systemd, Restart=always, watchdog {a.watchdog_sec} s, OOM policy stop)",
        f"- API: http://{address}:{a.port}/v1 with Authorization: Bearer $KERN8_TOKEN",
        f"- Token: {a.env_file} (root and group {a.user} only); never paste it into prompts",
        f"- Live briefing: KERN8_HOST={host} {a.python} -m kern8 --port {a.port} briefing --markdown",
        f"- Model: {Path(a.model).name if a.model else 'external llama-server on port %d' % a.backend}",
        f"- Workers {a.workers}, capacity {a.capacity}" + (", CPU only" if a.cpu else ""),
        "- Sessions: send X-Kern8-Session (or --session / KERN8_SESSION) to isolate your jobs",
        "- History: " + ("on, /var/lib/kern8/history.sqlite3 (python -m kern8 history ...)" if a.history else "off"),
        f"- Network: {'Tailscale only (' + host + ')' if a.tailscale else 'loopback only' if ipaddress.ip_address(host).is_loopback else host}",
        "- Host tuning: " + (", ".join(tuning) if tuning else "none"),
        f"- Logs: journalctl -u {UNIT}",
        "- This node profile never partitions, formats or wipes disks.",
        "",
    ])


def render(a):
    files = {
        f"/etc/systemd/system/{UNIT}": (unit(a), 0o644),
        "/etc/kern8/AGENTS.md": (agents_md(a), 0o644),
    }
    if a.governor:
        files[f"/etc/systemd/system/{GOVERNOR_UNIT}"] = (governor_unit(), 0o644)
    if a.panic_reboot:
        files["/etc/sysctl.d/90-kern8-node.conf"] = (sysctl(), 0o644)
    if a.no_sleep:
        files["/etc/systemd/logind.conf.d/90-kern8-node.conf"] = (logind(), 0o644)
    return files


def plan(a):
    steps = [["useradd", "--system", "--home-dir", "/var/lib/kern8", "--shell", "/usr/sbin/nologin", a.user],
             ["install", "-d", "-m", "0750", "-g", a.user, str(Path(a.env_file).parent)],
             ["systemctl", "daemon-reload"]]
    if a.panic_reboot:
        steps.append(["sysctl", "--system"])
    if a.no_sleep:
        steps.append(["systemctl", "mask", *SLEEP_TARGETS])
    if a.governor:
        steps.append(["systemctl", "enable", "--now", GOVERNOR_UNIT])
    steps.append(["systemctl", "enable", "--now", UNIT])
    for step in steps:
        if Path(step[0]).name in FORBIDDEN:
            raise Refused("refusing storage command " + step[0])
    return steps


def show(a, files, steps):
    out = ["# Kern8 node plan (render-only, nothing changed)", ""]
    out.append(f"Bind {a.bind}:{a.port}, user {a.user}, repo {a.repo}")
    out.append(f"Env file {a.env_file} (token generated on apply only, never printed)")
    out.append("")
    for name, (text, mode) in files.items():
        out += [f"=== {name} (mode {mode:o})", text.rstrip("\n"), ""]
    out.append(f"=== {a.env_file} (mode 640, created on apply only if missing)")
    out.append(env_template(a).rstrip("\n"))
    out.append("")
    out.append("=== commands on --apply")
    out += ["  " + " ".join(s) for s in steps]
    return "\n".join(out) + "\n"


def stage(root, files, a):
    if root.is_symlink() or (root.exists() and (not root.is_dir() or any(root.iterdir()))):
        raise Refused("--out requires an empty directory")
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    for name, (text, mode) in files.items():
        target = root / name.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.chmod(target, mode)
    env = root / a.env_file.lstrip("/")
    env.parent.mkdir(parents=True, exist_ok=True)
    with env.open("x", encoding="utf-8", newline="\n") as f:
        f.write(env_template(a))
    os.chmod(env, 0o640)


def confirm(a):
    if a.yes:
        return
    if not sys.stdin.isatty():
        raise Refused("--apply needs --yes or an interactive confirmation")
    try:
        answer = input("Type APPLY to install the Kern8 node profile on this host: ")
    except EOFError:
        raise Refused("--apply needs --yes or an interactive confirmation") from None
    if answer.strip() != "APPLY":
        raise Refused("not confirmed")


def apply(a, files, steps):
    confirm(a)
    if not sys.platform.startswith("linux") or not Path("/run/systemd/system").is_dir():
        raise Refused("--apply needs Linux with systemd")
    if os.geteuid() != 0:
        raise Refused("--apply needs root (sudo)")
    env = Path(a.env_file)
    if env.parent.is_symlink() or env.is_symlink() or (env.exists() and not env.is_file()):
        raise Refused("invalid token file or directory")
    account = subprocess.run(["id", "-u", a.user], capture_output=True)
    if account.returncode != 0:
        subprocess.run(steps[0], check=True)
    elif account.stdout.strip() == b"0":
        raise Refused("refusing a privileged service account")
    subprocess.run(steps[1], check=True)
    for name, (text, mode) in files.items():
        target = Path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".kern8-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                os.fchmod(f.fileno(), mode)
            os.replace(tmp, target)
        finally:
            Path(tmp).unlink(missing_ok=True)
    if not env.exists():
        fd = os.open(env, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(env_template(a).replace("<generated on apply, never printed>", secrets.token_hex(32)))
        shutil.chown(env, "root", a.user)
    for step in steps[2:]:
        subprocess.run(step, check=True)
    print(f"Installed. Check: systemctl status {UNIT} and journalctl -u {UNIT}")


def main():
    a = options()
    try:
        validate(a)
        if a.apply and a.out:
            raise Refused("use either --apply or --out")
        files, steps = render(a), plan(a)
        if a.apply:
            return apply(a, files, steps)
        if a.out:
            stage(a.out, files, a)
            print(f"Rendered {len(files) + 1} files into {a.out} (nothing on the host changed)")
            return
        sys.stdout.write(show(a, files, steps))
    except Refused as exc:
        sys.exit(f"provision_node: {exc}")


if __name__ == "__main__":
    main()
