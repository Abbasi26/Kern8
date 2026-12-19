"""Loopback HTTP/1.0 service. No ambient credentials, cookies, CORS or prompt logs."""
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time

from .runtime import Invalid, clock


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise Invalid("duplicate_keys")
    return obj


ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}


class Handler(BaseHTTPRequestHandler):
    server_version = "Kern8"
    sys_version = ""

    def log_message(self, *args):
        pass

    def send_data(self, code, body, mime):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def json(self, code, obj):
        self.send_data(code, encode(obj), "application/json; charset=utf-8")

    def read_body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 8:
            raise Invalid("length_required", 411)
        if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
            raise Invalid("json_required", 415)
        length = int(lengths[0])
        if length > 524288:
            raise Invalid("body_too_large", 413)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise Invalid("short_body")
        try:
            data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
        except (ValueError, RecursionError):
            raise Invalid("invalid_json") from None
        if not isinstance(data, dict):
            raise Invalid("object_required")
        return data

    def chat(self, job, stream):
        rt = self.server.runtime
        created = int(time.time())
        base = dict(id=job.id, created=created, model="kern8")

        def chunk(delta, reason=None):
            data = dict(**base, object="chat.completion.chunk",
                        choices=[dict(index=0, delta=delta, finish_reason=reason)])
            self.wfile.write(b"data: " + encode(data) + b"\n\n")

        try:
            if stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                chunk(dict(role="assistant"))
            cursor = 0
            while True:
                with rt.cv:
                    rt.cv.wait_for(lambda: job.ended or (stream and len(job.parts) > cursor), timeout=5)
                    done = job.ended
                    parts = job.parts[cursor:] if stream else []
                    cursor += len(parts)
                if stream:
                    for part in parts:
                        chunk(dict(content=part))
                    if not parts and not done:
                        self.wfile.write(b": waiting\n\n")
                if done:
                    break
            if job.state != "done":
                err = dict(error=dict(message=job.error or job.state, type="kern8"))
                if stream:
                    self.wfile.write(b"data: " + encode(err) + b"\n\n")
                else:
                    self.json(422 if job.error == "context_limit" else 502, err)
            else:
                finish = "length" if job.meta["stop"] == "limit" else "stop"
                if stream:
                    chunk({}, finish)
                else:
                    n, m = job.meta["prompt_tokens"], job.meta["generated"]
                    message = dict(role="assistant", content="".join(job.parts))
                    self.json(200, dict(**base, object="chat.completion",
                                        choices=[dict(index=0, message=message, finish_reason=finish)],
                                        usage=dict(prompt_tokens=n, completion_tokens=m, total_tokens=n+m)))
            if stream:
                self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            rt.cancel(job)

    def route(self):
        start = clock()
        method, path, rt = self.command, self.path, self.server.runtime
        if method == "GET" and path in ASSETS:
            filename, mime = ASSETS[path]
            return self.send_data(200, Path(__file__).with_name(filename).read_bytes(), mime+"; charset=utf-8")
        keys = self.headers.get_all("Authorization", [])
        if len(keys) != 1 or not hmac.compare_digest(keys[0].encode("latin1"), self.server.auth):
            raise Invalid("unauthorized", 401)
        if method == "GET" and path == "/v1/status":
            return self.json(200, rt.status())
        if method == "GET" and path == "/v1/models":
            return self.json(200, dict(object="list", data=[dict(id="kern8", object="model",
                                                                  created=0, owned_by="local")]))
        if path.startswith("/v1/jobs/") and method in ("GET", "DELETE"):
            job = rt.get(path[len("/v1/jobs/"):])
            if method == "DELETE":
                return self.json(200, rt.cancel(job))
            with rt.cv:
                view = job.view()
            return self.json(200, view)
        if method == "POST" and path == "/v1/jobs":
            job = rt.submit(self.read_body(), start)
            return self.json(202, dict(id=job.id))
        if method == "POST" and path == "/v1/chat/completions":
            data = self.read_body()
            stream = data.pop("stream", False)
            if type(stream) is not bool or data.pop("model", "kern8") != "kern8" or "messages" not in data:
                raise Invalid("expected_kern8_chat")
            return self.chat(rt.submit(data, start), stream)
        raise Invalid("unknown_route", 404)

    def handle_api(self):
        try:
            try:
                self.route()
            except Invalid as exc:
                self.json(exc.status, dict(error=dict(message=str(exc), type="kern8")))
        except OSError:
            pass

    do_GET = do_POST = do_DELETE = handle_api


class Server(ThreadingHTTPServer):
    daemon_threads = False
    request_queue_size = 64
    allow_reuse_address = False

    def __init__(self, port, runtime, key):
        if not key.isascii() or not key.isprintable() or " " in key or not 24 <= len(key) <= 256:
            raise Invalid("KERN8_TOKEN must contain 24 to 256 printable ASCII characters without spaces")
        self.auth = ("Bearer " + key).encode()
        self.runtime = runtime
        self.limit = threading.BoundedSemaphore(80)
        super().__init__(("127.0.0.1", port), Handler)

    def process_request(self, request, address):
        if not self.limit.acquire(blocking=False):
            self.shutdown_request(request)
            return
        request.settimeout(10)
        try:
            super().process_request(request, address)
        except BaseException:
            self.limit.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.limit.release()

    def handle_error(self, request, client_address):
        # Never include bodies or the request line in logs.
        pass
