"""Run with python -m kern8 from the project directory."""
import argparse
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

from .client import Client
from .gpu import Monitor
from .native import Backend, BackendError, POLICIES
from .routing import BLOCK_SIZE, BLOCKS, ROUTING, SLACK
from .runtime import Runtime, Invalid
from .server import Server


def number(low, high):
    def parse(s):
        value = int(s)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"expected {low}..{high}")
        return value
    return parse


@contextmanager
def engine(a):
    if a.no_thinking and not (a.server and a.model):
        raise Invalid("--no-thinking requires a managed llama-server")
    if not a.server and not a.model:
        yield None
        return
    if not a.server or not a.model or not a.server.is_file() or not a.model.is_file():
        raise Invalid("provide both --server and --model as local files")
    cmd = [str(a.server.resolve()), "-m", str(a.model.resolve()), "--host", "127.0.0.1",
           "--port", str(a.backend), "--offline", "--no-webui", "--no-context-shift",
           "-np", str(a.workers), "-c", str(a.context * a.workers), "--no-kv-unified",
           "--cache-ram", str(a.cache_ram), "--fit", "on", "--fit-target", str(a.reserve)]
    if a.cpu:
        cmd.extend(["-ngl", "0"])
    if a.no_thinking:
        cmd.extend(["--chat-template-kwargs", '{"enable_thinking":false}'])
    if a.chat_template:
        cmd.extend(["--chat-template", a.chat_template])
    env = {k:v for k,v in os.environ.items()
           if k.upper() != "KERN8_TOKEN" and not k.upper().startswith("LLAMA_ARG_")}
    # Refuse to attach to an already-running process in managed mode.
    import socket
    with socket.socket() as test:
        test.bind(("127.0.0.1", a.backend))
    with subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=sys.stderr) as proc:
        try:
            deadline = time.monotonic() + 180
            while proc.poll() is None and time.monotonic() < deadline:
                h = HTTPConnection("127.0.0.1", a.backend, timeout=1)
                try:
                    h.request("GET", "/health")
                    if h.getresponse().status == 200 and proc.poll() is None:
                        break
                except (OSError, HTTPException):
                    pass
                finally:
                    h.close()
                time.sleep(.25)
            else:
                raise RuntimeError("llama-server startup failed")
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()


def serve(a, token):
    if a.port == a.backend:
        raise Invalid("different service and backend ports required")
    with engine(a) as proc:
        backend = Backend(a.backend, a.timeout * 1000)
        try:
            rt = Runtime(backend, a.capacity, a.workers, a.policy, a.max_wait, a.retention,
                         (a.prefill, a.decode, a.overhead, a.reuse),
                         Monitor(a.monitor_gpu, a.reserve) if a.monitor_gpu is not None else None,
                         routing=a.routing, routing_block_size=a.routing_block_size,
                         routing_blocks=a.routing_blocks, routing_slack=a.routing_slack)
        except BaseException:
            backend.close()
            raise
        http = None
        stopping = False

        def stop(*_):
            nonlocal stopping
            stopping = True

        try:
            http = Server(a.port, rt, token)
            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            print(json.dumps(dict(listen=f"http://127.0.0.1:{a.port}/v1", **rt.status())), flush=True)
            http.timeout = .25
            while not stopping:
                if proc is not None and proc.poll() is not None:
                    raise RuntimeError("owned backend exited")
                http.handle_request()
        finally:
            rt.close()
            if http:
                http.server_close()


def main():
    parser = argparse.ArgumentParser(prog="kern8")
    parser.add_argument("--port", type=number(1,65535), default=8787)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("key", help="generate a token on stdout")
    sub.add_parser("status")
    s = sub.add_parser("serve")
    s.add_argument("--server", type=Path)
    s.add_argument("--model", type=Path)
    s.add_argument("--backend", type=number(1,65535), default=8080)
    s.add_argument("--context", type=number(64,32768), default=4096, help="tokens per slot in managed mode")
    s.add_argument("--monitor-gpu", type=number(0,255), help="NVIDIA device index for memory pressure control")
    s.add_argument("--reserve", type=number(0,1048576), default=768, help="llama.cpp fit target, MiB")
    s.add_argument("--cache-ram", type=number(0,1048576), default=0, help="backend prompt cache, MiB")
    s.add_argument("--cpu", action="store_true")
    s.add_argument("--chat-template")
    s.add_argument("--no-thinking", action="store_true", help="request enable_thinking=false from a compatible managed template")
    s.add_argument("--workers", type=number(1,8), default=1)
    s.add_argument("--capacity", type=number(1,64), default=32)
    s.add_argument("--policy", choices=POLICIES, default="robust")
    s.add_argument("--routing", choices=ROUTING, default="off", help="slot assignment before --policy")
    s.add_argument("--routing-block-size", type=number(1,32768), default=BLOCK_SIZE,
                   help="tokens per prefix block")
    s.add_argument("--routing-blocks", type=number(1,32768), default=BLOCKS,
                   help="maximum prefix blocks per slot")
    s.add_argument("--routing-slack", type=number(0,64), default=SLACK,
                   help="extra jobs allowed above the lowest load before cache_aware assignment")
    s.add_argument("--max-wait", type=number(0,86400000), default=30000, help="age guard in ms, 0 disables")
    s.add_argument("--retention", type=number(1,3600), default=300, help="seconds")
    s.add_argument("--timeout", type=number(1,3600), default=300, help="seconds per backend HTTP request")
    s.add_argument("--prefill", type=number(1,10000000), default=250)
    s.add_argument("--decode", type=number(1,10000000), default=20)
    s.add_argument("--reuse", type=number(0,100), default=80)
    s.add_argument("--overhead", type=number(0,60000), default=50)
    for name in ("ask", "submit"):
        q = sub.add_parser(name)
        q.add_argument("prompt", help="use - to read stdin")
        q.add_argument("--tokens", type=number(1,32767), default=128)
        q.add_argument("--due-ms", type=number(0,86400000), default=0)
        q.add_argument("--weight", type=number(1,1000), default=1)
    for name in ("get", "cancel"):
        sub.add_parser(name).add_argument("job")
    a = parser.parse_args()
    if a.cmd == "key":
        print(secrets.token_hex(32))
        return
    token = os.environ.get("KERN8_TOKEN", "")
    if not token:
        parser.error("set KERN8_TOKEN first (generate via python -m kern8 key)")
    if a.cmd == "serve":
        return serve(a, token)
    client = Client(token, a.port)
    if a.cmd == "status":
        result = client.request("GET", "status")
    elif a.cmd in ("get", "cancel"):
        result = client.request("DELETE" if a.cmd == "cancel" else "GET", "jobs/" + a.job)
    else:
        text = sys.stdin.read(524289) if a.prompt == "-" else a.prompt
        options = dict(max_tokens=a.tokens, due_ms=a.due_ms, weight=a.weight)
        if a.cmd == "ask":
            for part in client.ask([dict(role="user",content=text)], **options):
                print(part, end="", flush=True)
            print()
            return
        result = client.request("POST","jobs",dict(prompt=text,**options))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (Invalid, BackendError, OSError, HTTPException, RuntimeError, ValueError) as exc:
        sys.exit(f"Kern8: {exc}")
