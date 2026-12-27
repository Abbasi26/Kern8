"""Synchronous loopback client for scripts, the CLI and the MCP adapter."""
from http.client import HTTPConnection
import json
import time
from urllib.parse import quote


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


class Client:
    def __init__(self, token, port=8787, timeout=600, *, session=None, agent=None, workspace=None,
                 host="127.0.0.1"):
        self.headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        self.port = port
        self.host = host
        self.timeout = timeout
        self.scope(session, agent, workspace)

    def scope(self, session=None, agent=None, workspace=None):
        """Bind later requests to a session. None removes the header."""
        for header, value in (("X-Kern8-Session", session), ("X-Kern8-Agent", agent),
                              ("X-Kern8-Workspace", workspace)):
            if value:
                self.headers[header] = quote(value, safe="/:._-@+= ")
            else:
                self.headers.pop(header, None)
        return self

    def text(self, path, accept="text/markdown"):
        conn = HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.request("GET", "/v1/" + path, None, dict(self.headers, Accept=accept))
            resp = conn.getresponse()
            raw = resp.read()
            if resp.status >= 400:
                raise RuntimeError(json.loads(raw)["error"]["message"])
            return raw.decode("utf-8")
        finally:
            conn.close()

    def request(self, method, path, body=None, *, deadline=None):
        timeout = self.timeout
        if deadline is not None:
            timeout = min(timeout, deadline - time.monotonic())
            if timeout <= 0:
                raise TimeoutError("deadline expired")
        conn = HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request(method, "/v1/" + path, encode(body) if body is not None else None,
                         self.headers)
            resp = conn.getresponse()
            data = json.loads(resp.read())
            if resp.status >= 400:
                raise RuntimeError(data["error"]["message"])
            return data
        finally:
            conn.close()

    def ask(self, messages, **options):
        conn = HTTPConnection(self.host, self.port, timeout=self.timeout)
        body = dict(messages=messages, stream=True, model="kern8", **options)
        try:
            conn.request("POST", "/v1/chat/completions", encode(body), self.headers)
            resp = conn.getresponse()
            if resp.status != 200:
                raise RuntimeError(json.loads(resp.read())["error"]["message"])
            for line in resp:
                if not line.startswith(b"data: "):
                    continue
                if line.strip() == b"data: [DONE]":
                    return
                item = json.loads(line[6:])
                if "error" in item:
                    raise RuntimeError(item["error"]["message"])
                yield item["choices"][0]["delta"].get("content", "")
            raise RuntimeError("interrupted stream")
        finally:
            conn.close()

    def wait(self, job_id, timeout=600):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            item = self.request("GET", "jobs/" + job_id, deadline=end)
            if time.monotonic() >= end:
                break
            if item["state"] in ("done", "cancelled", "failed"):
                return item
            time.sleep(min(.05, max(0, end-time.monotonic())))
        raise TimeoutError("job still pending")
