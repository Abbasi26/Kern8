"""Use an installed CPU llama-server and a local tiny GGUF to exercise lifecycle."""
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
env = dict(os.environ, KERN8_TOKEN=secrets.token_hex(32), PYTHONUTF8="1")
with socket.socket() as a, socket.socket() as b:
    a.bind(("127.0.0.1",0))
    b.bind(("127.0.0.1",0))
    frontend, backend = str(a.getsockname()[1]), str(b.getsockname()[1])
cmd = [sys.executable, "-m", "kern8", "--port", frontend]
args = ["serve","--backend",backend,"--server",str(Path(sys.argv[1]).resolve()),
        "--model",str(Path(sys.argv[2]).resolve()),"--chat-template","chatml","--context","128","--cpu"]
proc = subprocess.Popen(cmd+args, cwd=root, env=env)
try:
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("service terminated")
        result = subprocess.run(cmd+["status"], cwd=root, env=env, capture_output=True, timeout=5)
        if result.returncode == 0:
            assert json.loads(result.stdout)["context"] == 128
            break
        time.sleep(.15)
    else:
        raise TimeoutError("service not ready")
    out = subprocess.check_output(cmd+["ask","Once upon a time","--tokens","16"],cwd=root,env=env,timeout=30)
    assert out.strip(), "empty model response"
    print("managed CPU inference and CLI stream OK")
finally:
    if proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=20)
if sys.platform != "win32":
    assert proc.returncode == 0
    with socket.socket() as s:
        assert s.connect_ex(("127.0.0.1",int(backend))) != 0
