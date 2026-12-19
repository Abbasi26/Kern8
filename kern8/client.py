"""Synchronous loopback client for scripts, the CLI and the MCP adapter."""
from http.client import HTTPConnection
import json
import time


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


class Client:
    def __init__(self, token, port=8787, timeout=600):
        self.headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        self.port = port
        self.timeout = timeout

    def request(self, method, path, body=None, *, deadline=None):
        timeout = self.timeout
        if deadline is not None:
            timeout = min(timeout, deadline - time.monotonic())
            if timeout <= 0:
                raise TimeoutError("deadline expired")
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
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
        conn = HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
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
