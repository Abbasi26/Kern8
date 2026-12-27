"""Loopback HTTP/1.0 service. No ambient credentials, cookies, CORS or prompt logs."""
import hmac
import ipaddress
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time

from urllib.parse import parse_qs, unquote

from . import briefing
from .history import to_jsonl, to_markdown
from .runtime import Invalid, clock
from .sessions import HEADER, session_id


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

    def param(self, query, name, default=None):
        values = query.get(name)
        if not values:
            return default
        if len(values) != 1:
            raise Invalid("duplicate_" + name)
        return values[0]

    def scope(self, query=None):
        """Session, agent and workspace from headers (or query for GET)."""
        values = {}
        for key, header in (("session", HEADER), ("agent", "X-Kern8-Agent"),
                            ("workspace", "X-Kern8-Workspace")):
            found = self.headers.get_all(header, [])
            if len(found) > 1:
                raise Invalid("duplicate_" + key + "_header")
            values[key] = unquote(found[0]) if found else None
        if query is not None:
            asked = self.param(query, "session_id")
            if asked is not None and values["session"] is not None and asked != values["session"]:
                raise Invalid("session_mismatch")
            values["session"] = values["session"] or asked
        if values["session"] is not None:
            session_id(values["session"])
        return values["session"], values["agent"] or "", values["workspace"] or ""

    def markdown_wanted(self, query):
        fmt = self.param(query, "format", "")
        if fmt not in ("", "json", "markdown", "md"):
            raise Invalid("invalid_format")
        return fmt in ("markdown", "md") or (not fmt and "text/markdown" in (self.headers.get("Accept") or ""))

    def text(self, code, body, mime="text/markdown"):
        self.send_data(code, body.encode(), mime + "; charset=utf-8")

    def history(self):
        store = self.server.runtime.history
        if store is None:
            raise Invalid("history_disabled", 404)
        return store

    def limit(self, query, default, high):
        raw = self.param(query, "limit")
        if raw is None:
            return default
        if len(raw) > 8 or not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= high:
            raise Invalid("invalid_limit")
        return int(raw)

    def route(self):
        start = clock()
        method, rt = self.command, self.server.runtime
        path, _, raw_query = self.path.partition("?")
        try:
            query = parse_qs(raw_query, keep_blank_values=True, max_num_fields=32)
        except ValueError:
            raise Invalid("invalid_query") from None
        if method == "GET" and path in ASSETS:
            filename, mime = ASSETS[path]
            return self.send_data(200, Path(__file__).with_name(filename).read_bytes(), mime+"; charset=utf-8")
        keys = self.headers.get_all("Authorization", [])
        if len(keys) != 1 or not hmac.compare_digest(keys[0].encode("latin1"), self.server.auth):
            raise Invalid("unauthorized", 401)
        filtered = path in ("/v1/jobs", "/v1/history/search", "/v1/history/sessions")
        session, agent, workspace = self.scope(query if method == "GET" and filtered else None)
        if method == "GET" and path == "/v1/status":
            return self.json(200, rt.status())
        if method == "GET" and path == "/v1/briefing":
            data = briefing.build(rt, self.server.info)
            if self.markdown_wanted(query):
                return self.text(200, briefing.markdown(data))
            return self.json(200, data)
        if method == "GET" and path == "/v1/models":
            return self.json(200, dict(object="list", data=[dict(id="kern8", object="model",
                                                                  created=0, owned_by="local")]))
        if method == "GET" and path == "/v1/jobs":
            return self.json(200, dict(object="list", session_id=session, data=rt.list_jobs(session)))
        if path.startswith("/v1/jobs/") and method in ("GET", "DELETE"):
            job = rt.visible(rt.get(path[len("/v1/jobs/"):]), session)
            if method == "DELETE":
                return self.json(200, rt.cancel(job))
            with rt.cv:
                view = job.view()
            return self.json(200, view)
        if method == "POST" and path == "/v1/jobs":
            job = rt.submit(self.read_body(), start, session, agent, workspace)
            return self.json(202, dict(id=job.id, session_id=job.session) if job.session else dict(id=job.id))
        if method == "POST" and path == "/v1/chat/completions":
            data = self.read_body()
            stream = data.pop("stream", False)
            if type(stream) is not bool or data.pop("model", "kern8") != "kern8" or "messages" not in data:
                raise Invalid("expected_kern8_chat")
            return self.chat(rt.submit(data, start, session, agent, workspace), stream)
        if path == "/v1/sessions" and method == "GET":
            items = rt.sessions.list()
            if session is not None:
                items = [s for s in items if s.id == session]
            return self.json(200, dict(object="list", data=[rt.session_view(s) for s in items],
                                       **rt.sessions.info()))
        if path == "/v1/sessions" and method == "POST":
            data = self.read_body()
            if set(data) - {"session_id", "agent", "workspace", "ports"}:
                raise Invalid("unsupported_fields")
            sid = data.get("session_id", session)
            if session is not None and sid != session:
                raise Invalid("session_mismatch")
            item = rt.sessions.open(sid, data.get("agent", agent), data.get("workspace", workspace),
                                    data.get("ports", False))
            return self.json(201, rt.session_view(item))
        if path.startswith("/v1/sessions/") and method in ("GET", "DELETE"):
            sid = session_id(unquote(path[len("/v1/sessions/"):]))
            if session is not None and sid != session:
                raise Invalid("foreign_session", 403)
            if method == "DELETE":
                return self.json(200, rt.close_session(sid))
            return self.json(200, rt.session_view(rt.sessions.get(sid)))
        if path == "/v1/history/sessions" and method == "GET":
            store = self.history()
            return self.json(200, dict(object="list", data=store.sessions(
                self.param(query, "agent"), self.param(query, "workspace"), self.limit(query, 50, 500),
                session_id=session)))
        if path.startswith("/v1/history/sessions/") and method == "GET":
            store = self.history()
            sid = session_id(unquote(path[len("/v1/history/sessions/"):]))
            if session is not None and sid != session:
                raise Invalid("foreign_session", 403)
            turns = store.turns(sid)
            fmt = self.param(query, "format", "")
            if fmt == "jsonl":
                return self.text(200, to_jsonl(turns), "application/x-ndjson")
            if self.markdown_wanted(query):
                return self.text(200, to_markdown(sid, turns))
            return self.json(200, dict(session_id=sid, turns=turns))
        if path == "/v1/history/search" and method == "GET":
            store = self.history()
            hits = store.search(self.param(query, "q", ""), session, self.param(query, "agent"),
                                self.param(query, "workspace"), self.param(query, "role"),
                                self.limit(query, 20, 200))
            return self.json(200, dict(object="list", fts=store.fts, data=hits))
        if path == "/v1/history/ingest" and method == "POST":
            data = self.read_body()
            if set(data) != {"turns"} or type(data["turns"]) is not list:
                raise Invalid("expected_turns")
            if session is not None and any(not isinstance(t, dict) or t.get("session_id") != session
                                           for t in data["turns"]):
                raise Invalid("foreign_session", 403)
            return self.json(200, self.history().append(data["turns"]))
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


def bind_address(host):
    """Loopback or one concrete interface address (for example a Tailscale IP). Never a wildcard."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise Invalid("host must be a literal IP address") from None
    if address.is_unspecified or address.is_multicast:
        raise Invalid("refusing wildcard or multicast bind address")
    return str(address)


class Server(ThreadingHTTPServer):
    daemon_threads = False
    request_queue_size = 64
    allow_reuse_address = False

    def __init__(self, port, runtime, key, host="127.0.0.1", info=None):
        if not key.isascii() or not key.isprintable() or " " in key or not 24 <= len(key) <= 256:
            raise Invalid("KERN8_TOKEN must contain 24 to 256 printable ASCII characters without spaces")
        self.auth = ("Bearer " + key).encode()
        self.runtime = runtime
        self.limit = threading.BoundedSemaphore(80)
        host = bind_address(host)
        if ":" in host:
            self.address_family = socket.AF_INET6
        super().__init__((host, port), Handler)
        self.info = dict(info or {}, host=host, port=self.server_port)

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
