"""Black-box service tests. Optional argument is a real local llama-server port."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
import os
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kern8.native import Backend
from kern8.runtime import Runtime
from kern8.server import Server
from kern8.client import Client
from scripts.live_benchmark import replay

KEY = "test-only" * 4
ready = threading.Event()
release = threading.Event()


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, value):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        assert self.path == "/props"
        self.send(dict(total_slots=2, default_generation_settings=dict(n_ctx=512)))

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/apply-template":
            return self.send(dict(prompt=data["messages"][-1]["content"]))
        if self.path == "/tokenize":
            return self.send(dict(tokens=list(map(ord, data["content"]))))
        assert self.path == "/completion" and data["stream"]
        text = "".join(map(chr, data["prompt"]))
        if text == "error":
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def event(**row):
            buf = b"data: " + json.dumps(row, ensure_ascii=False).encode() + b"\r\n\r\n"
            self.wfile.write(buf[:3])
            self.wfile.write(buf[3:])

        try:
            event(content="Grüße ", stop=False)
            if text == "hold":
                ready.set()
                assert release.wait(10)
            if text == "partial":
                return
            event(content="🌍", stop=False)
            event(content="", stop=True, stop_type="eos", truncated=text=="cut", tokens_predicted=5,
                  timings=dict(prompt_n=len(text)//2, prompt_ms=11.2, predicted_ms=50.4))
        except OSError:
            pass


class Pressure:
    def read(self):
        return None

    def update(self, sample, now):
        pass

    def view(self):
        return {"pressure":True}


def run(port, real=False, workers=1, pressure=False):
    runtime = Runtime(Backend(port, 15000), capacity=16, workers=workers, policy="edf_prefix", retention=2,
                      monitor=Pressure() if pressure else None)
    server = Server(0, runtime, KEY)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()

    def call(method, route, body=None, code=200, token=KEY, stream=False):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=20)
        try:
            conn.request(method, "/v1/" + route, None if body is None else json.dumps(body),
                         {"Content-Type": "application/json", "Authorization": "Bearer " + token})
            resp = conn.getresponse()
            raw = resp.read()
            assert resp.status == code, (resp.status, raw)
            return raw.decode() if stream else json.loads(raw)
        finally:
            conn.close()

    def submit(s, due=0):
        return "jobs/" + call("POST", "jobs", dict(prompt=s, max_tokens=16, due_ms=due), 202)["id"]

    def wait(key, states=("done", "cancelled", "failed")):
        until = time.monotonic() + 15
        while time.monotonic() < until:
            row = call("GET", key)
            if row["state"] in states:
                return row
            time.sleep(.01)
        raise AssertionError("request timeout")

    try:
        call("GET", "status", code=401, token="wrong")
        assert call("GET", "models")["data"][0]["id"] == "kern8"
        call("POST", "jobs", {"prompt":"", "weight":1}, 400)
        call("POST", "jobs", {"prompt":"x", "max_tokens":True}, 400)
        call("POST", "jobs", {"prompt":"x", "bad":1}, 400)
        body = dict(model="kern8", messages=[dict(role="user",content="Once upon a time")], max_tokens=16)
        reply = call("POST", "chat/completions", body)
        assert reply["usage"]["completion_tokens"] > 0
        body["stream"] = True
        events = call("POST", "chat/completions", body, stream=True)
        assert events.endswith("data: [DONE]\n\n") and '"finish_reason":"' in events
        item = wait(submit("Once upon a time", 10000))
        assert item["state"]=="done" and item["generated"] > 0 and item["ttft_ms"] >= 0, item
        print("HTTP, streaming, native worker OK", item["generated"], "tokens", item["stop"])
        requests = [
            {"id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}},
            {"method":"notifications/initialized"},
            {"id":2,"method":"tools/call","params":{"name":"kern8_submit","arguments":{"prompt":"hello","max_tokens":12}}},
            {"id":3,"method":"tools/call","params":{"name":"kern8_status"}},
        ]
        lines = "".join(json.dumps(dict(jsonrpc="2.0",**r))+chr(10) for r in requests)
        res = subprocess.run([sys.executable,"-m","kern8.mcp","--port",str(server.server_port)],
                             input=lines, text=True, capture_output=True, check=True, timeout=15,
                             env=dict(os.environ,KERN8_TOKEN=KEY),cwd=Path(__file__).resolve().parents[1])
        replies = [json.loads(v)["result"] for v in res.stdout.splitlines()]
        task = json.loads(replies[1]["content"][0]["text"])["id"]
        assert wait("jobs/"+task)["state"]=="done"
        assert json.loads(replies[2]["content"][0]["text"])["slots"]
        print("MCP subprocess to HTTP to native engine OK")
        batch = [dict(prompt="Once upon a time",output=8,due_ms=10000,weight=5,expected="Grüße 🌍",at_ms=i*25) for i in range(3)]
        measurement = replay(Client(KEY,server.server_port),batch,20)
        assert len(measurement["results"])==3 and all(j["state"]=="done" for j in measurement["results"])
        assert "Once upon a time" not in json.dumps(measurement)
        if not real:
            assert measurement["correct_points"]==15
        if real:
            return
        assert item["content"] == "Grüße 🌍" and item["on_time"]
        for s, why in [("partial","backend_protocol"),("cut","backend_protocol"),
                       ("error","backend_unavailable"),("x"*496,"context_limit")]:
            assert wait(submit(s))["error"] == why
        repeated = "a"*80
        wait(submit(repeated))
        wait(submit(repeated))
        assert any(s["reuse_pct"] < 80 for s in call("GET","status")["slots"]) or workers==2
        ready.clear()
        release.clear()
        active = submit("hold")
        assert ready.wait(5)
        if pressure:
            later_key = submit("pending")
            wait(later_key, ["queued"])
            time.sleep(.15)
            assert call("GET",later_key)["state"]=="queued"
        elif workers == 2:
            later = wait(submit("concurrent"))
            assert later["slot"] != call("GET",active)["slot"]
        else:
            group = [submit("backlog"+str(i)) for i in range(14)]
            urgent = submit("urgent", 3000)
            wait(urgent, ["queued"])
            call("POST", "jobs", {"prompt":"one too many"}, 429)
            call("DELETE", group[2])
            assert wait(group[2])["state"]=="cancelled"
            assert call("GET",active)["content"]=="Grüße "
        call("DELETE",active)
        release.set()
        assert wait(active)["state"]=="cancelled"
        if pressure:
            assert wait(later_key)["state"]=="done"
        if workers == 1:
            assert wait(urgent)["state"]=="done"
            assert runtime.get(urgent[5:]).started <= runtime.get(group[0][5:]).started or not runtime.get(group[0][5:]).started
            for key in group:
                wait(key)
        assert wait(submit("after"))["state"]=="done"
        with runtime.cv:
            runtime.finished[0].ended -= 5000
            expired = runtime.finished[0].id
        call("GET","jobs/"+expired,code=404)
        print("failure isolation, cancellation, overload, expiry and dispatch OK, slots",workers)
    finally:
        release.set()
        server.shutdown()
        thread.join()
        runtime.close()
        server.server_close()


if __name__ == "__main__":
    if len(sys.argv)>1:
        run(int(sys.argv[1]), True)
    else:
        with ThreadingHTTPServer(("127.0.0.1",0), Mock) as fixture:
            threading.Thread(target=fixture.serve_forever,daemon=True).start()
            try:
                run(fixture.server_port)
                run(fixture.server_port, workers=2)
                run(fixture.server_port, workers=2, pressure=True)
            finally:
                fixture.shutdown()
