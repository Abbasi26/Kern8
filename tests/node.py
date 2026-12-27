"""Render-only checks for the headless node provisioning profile. Never changes the host."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "node" / "provision_node.py"
SECRET = "never-in-output-" + "x" * 24


def run(*args, ok=True):
    env = dict(os.environ, KERN8_TOKEN=SECRET)
    res = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                         timeout=30, env=env, stdin=subprocess.DEVNULL, encoding="utf-8")
    assert (res.returncode == 0) == ok, (args, res.returncode, res.stdout, res.stderr)
    return res.stdout + res.stderr


full = ["--repo", "/opt/kern8", "--tailnet-ip", "100.101.102.103", "--server", "/opt/llama/llama-server",
        "--model", "/srv/models/qwen.gguf", "--workers", "2", "--history", "--session-ports", "20000",
        "--memory-max", "85%", "--host-tuning"]
plan = run(*full)
assert plan == run(*full), "render must be deterministic"
assert SECRET not in plan and "nothing changed" in plan
unit = plan.split("=== /etc/systemd/system/kern8-live.service")[1].split("===")[0]
for line in ("Restart=always", "Type=notify", "WatchdogSec=30", "OOMPolicy=stop", "MemoryMax=85%",
             "EnvironmentFile=/etc/kern8/kern8.env", "After=network-online.target tailscaled.service",
             "ProtectSystem=strict", "NoNewPrivileges=yes", "WorkingDirectory=/opt/kern8"):
    assert line in unit, line
exec_line = next(l for l in unit.splitlines() if l.startswith("ExecStart="))
assert "--host 100.101.102.103" in exec_line and "--history-db /var/lib/kern8/history.sqlite3" in exec_line
assert "TOKEN" not in exec_line and "0.0.0.0" not in plan
def check_cli(rendered):
    line = next(l for l in rendered.splitlines() if l.startswith("ExecStart="))
    # Exercise the actual CLI with no token. Reaching the token gate means
    # argparse accepted every option. No server, model or service is started.
    command = [sys.executable, *line.split()[1:]]
    proc = subprocess.run(command, cwd=ROOT, env=dict(os.environ, KERN8_TOKEN=""),
                          capture_output=True, timeout=15)
    assert proc.returncode == 2 and b"set KERN8_TOKEN first" in proc.stderr, proc


check_cli(plan)
assert "kernel.panic = 10" in plan and "HandleLidSwitch=ignore" in plan and "scaling_governor" in plan
assert "systemctl mask sleep.target" in plan and "systemctl enable --now kern8-live.service" in plan
for word in ("mkfs", "wipefs", "parted", "fdisk", " dd ", "blkdiscard"):
    assert word not in plan, word
assert "Tailscale only (100.101.102.103)" in plan

minimal = run("--repo", "/opt/kern8")
check_cli(minimal)
assert "--host 127.0.0.1" in minimal and "tailscaled" not in minimal
assert "kernel.panic" not in minimal and "sleep.target" not in minimal and "Host tuning: none" in minimal

with tempfile.TemporaryDirectory() as name:
    out = Path(name)
    assert "nothing on the host changed" in run(*full, "--out", str(out))
    staged = sorted(str(p.relative_to(out)).replace(os.sep, "/") for p in out.rglob("*") if p.is_file())
    assert staged == ["etc/kern8/AGENTS.md", "etc/kern8/kern8.env",
                      "etc/sysctl.d/90-kern8-node.conf", "etc/systemd/logind.conf.d/90-kern8-node.conf",
                      "etc/systemd/system/kern8-cpu-performance.service",
                      "etc/systemd/system/kern8-live.service"], staged
    env = (out / "etc/kern8/kern8.env").read_text(encoding="utf-8")
    assert SECRET not in env and "generated on apply" in env
    assert all(SECRET not in p.read_text(encoding="utf-8") for p in out.rglob("*") if p.is_file())
    assert "empty directory" in run(*full, "--out", str(out), ok=False)

# Refusals: wildcard bind, unsafe paths, half-managed mode, unconfirmed apply.
repo = ("--repo", "/opt/kern8")  # the checkout default is a Windows path on Windows runners
assert "wildcard" in run(*repo, "--host", "0.0.0.0", ok=False)
assert "absolute path" in run("--repo", "/opt/kern 8", ok=False)
assert "absolute path" in run("--repo", "/opt/%h", ok=False)
assert "belong together" in run(*repo, "--server", "/opt/llama-server", ok=False)
assert "100.64.0.0/10" in run(*repo, "--tailnet-ip", "192.168.0.10", ok=False)
assert "--yes" in run(*repo, "--apply", ok=False)
assert "either --apply or --out" in run(*repo, "--apply", "--yes", "--out", "x", ok=False)
for flag, value in (("--user", "root"), ("--user", "-bad"), ("--memory-max", "85%%"),
                    ("--memory-max", "0G"), ("--env-file", "/etc/elsewhere.env"),
                    ("--env-file", "/etc/../test.env"), ("--monitor-gpu", "-1"),
                    ("--session-ports", "65400"), ("--session-ports", "8700")):
    run(*repo, flag, value, ok=False)
print("node provisioning render, staging and refusal checks OK")
