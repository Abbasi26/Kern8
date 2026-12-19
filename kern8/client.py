"""Synchronous loopback client for scripts, the CLI and the MCP adapter."""
from http.client import HTTPConnection
import json
import time


class Client:
    def __init__(self, token, port=8787, timeout=600):
        self.headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        self.port = port
        self.timeout = timeout

    def request(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            conn.request(method, "/v1/" + path, json.dumps(body).encode() if body is not None else None,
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
            conn.request("POST", "/v1/chat/completions", json.dumps(body).encode(), self.headers)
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
            item = self.request("GET", "jobs/" + job_id)
            if item["state"] in ("done", "cancelled", "failed"):
                return item
            time.sleep(.05)
        raise TimeoutError("job still pending")
