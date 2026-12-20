"""Offline regression tests for local engine comparison and token isolation."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

root = Path(__file__).resolve().parents[1]
secret = "local-test-value"
requests = []


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def begin(self):
        requests.append(self.headers.get("Authorization"))
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        assert self.path == "/v1/models"
        self.begin()
        self.wfile.write(b'{"data":[{"id":"test"}]}')

    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        self.begin()
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == "test" and body["temperature"] == 0
        choice = {"finish_reason":"stop"}
        choice["delta" if body["stream"] else "message"] = {"content":"prefix</think>PC17" if len(requests)==3 else "391"}
        payload = json.dumps(dict(choices=[choice], usage=dict(completion_tokens=2))).encode()
        if body["stream"]:
            payload = b"data: " + payload + b"\n\ndata: [DONE]\n\n"
        self.wfile.write(payload)


with HTTPServer(("127.0.0.1", 0), Stub) as server:
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        for engine in ("live","colibri","llama"):
            for mode in ([],["--no-stream"]):
                requests.clear()
                cmd = [sys.executable,"scripts/engine_lab.py",engine,"--port",str(server.server_port),
                       "--long","--strict",*mode]
                run = subprocess.run(cmd, cwd=root, env=dict(os.environ,KERN8_TOKEN=secret),
                                     capture_output=True, timeout=20)
                assert run.returncode == 2, (run.stdout, run.stderr)
                result = json.loads(run.stdout)
                assert "error" not in result and result["passed"] == 1 and result["total"] == 7
                assert result["final_passed"] == 2 and result["rows"][1]["reasoning_marker"]
                assert not result["rows"][1]["passed"]
                assert len(requests) == 8
                assert all(x == ("Bearer "+secret if engine=="live" else None) for x in requests)
                assert secret.encode() not in run.stdout
                for row in result["rows"]:
                    assert row["tokens"] == 2 and (row["first_text_ms"] is None) == bool(mode)
    finally:
        server.shutdown()
        worker.join()
print("Loopback streaming, usage, grading and credential separation OK")
