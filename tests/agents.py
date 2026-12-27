from pathlib import Path
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from kern8.agents import History, evidence, verify_evidence
from kern8.mcp import Adapter


class Fake:
    def __init__(self):
        self.items = []
        self.cancelled = []

    def request(self, method, path, body=None):
        if method=="POST":
            self.items.append(body)
            return dict(id="k8-"+str(len(self.items)).zfill(24))
        if path=="status":
            return {"slots":[]}
        index = int(path[-1])
        if method=="DELETE":
            self.cancelled.append(index)
            return {}
        line = 2 if index==2 else 1
        return dict(state="done",complete=True,content=json.dumps(dict(line=line,quote="ERROR 42")))


h = History().append("system", "Check the log")
a,b = h.fork("a"), h.fork("b")
assert a.parent is b.parent and len(h.messages())==1
assert verify_evidence('{"line":true,"quote":"ok"}',["ok"]) is None
assert verify_evidence('{"line":1,"quote":"OK"}',["ok"]) is None
fake = Fake()
assert evidence(fake,"OK\nERROR 42","error?",attempts=4,parallel=True)["attempt"]==2
assert fake.cancelled==[3,4]
fake = Fake()
assert evidence(fake,"OK\nERROR 42","error?",attempts=4)["submitted"]==2
assert not evidence(Fake(),"OK","error?",attempts=1)["verified"]
adapter = Adapter(Fake())
def request(method, **params):
    return adapter.handle(dict(jsonrpc="2.0",method=method,params=params,id=1))
assert "error" in request("tools/list")
assert "result" in request("initialize",protocolVersion="2025-11-25")
assert adapter.handle(dict(jsonrpc="2.0",method="notifications/initialized")) is None
names = [t["name"] for t in request("tools/list")["result"]["tools"]]
assert names[:4]==["kern8_status","kern8_submit","kern8_get","kern8_cancel"], names
assert "error" in request("tools/call",name="kern8_get",arguments={"id":"../status"})
assert "error" in request("tools/call",name="shell")
print("history, checked evidence, branch cancellation and MCP lifecycle OK")

from kern8.gpu import Monitor, parse_sample
now = __import__("time").monotonic()
m = Monitor(0,768)
m.update(parse_sample("8192, 7000, 1150, 80"), now-1)
m.update(parse_sample("8192, 7800, 340, 100"), now)
assert m.view()["pressure"] and m.view()["joules"]==90
m.update(parse_sample("8192, 7100, 1000, [N/A]"), now)
assert not m.view()["pressure"] and m.view()["peak_used_mib"]==7800
m.update(None,now)
assert not m.view()["available"]
print("GPU sample handling and estimated energy OK")

# A provider can block beyond the requested deadline even when its data is valid.
import threading
import time
class Late:
    def __init__(self):
        self.release = threading.Event()
        self.cleaned = threading.Event()
    def request(self, method, path, body=None):
        if method == 'POST':
            return {'id':'test'}
        if method == 'DELETE':
            self.cleaned.set()
            return {}
        self.release.wait(3)
        return dict(state='done', complete=True, content='{"line":1,"quote":"OK"}')

from kern8.agents import _wait_until

class EarlyWake:
    calls = 0

    def is_set(self):
        return self.calls >= 2

    def wait(self, left):
        self.calls += 1
        return self.is_set()

assert _wait_until(EarlyWake(), time.monotonic()+1)
late = Late()
start = time.monotonic()
try:
    result = evidence(late, "OK", "status?", timeout=.15)
    assert result["timed_out"] and not result["verified"] and .15 <= time.monotonic()-start < 1
finally:
    late.release.set()
assert late.cleaned.wait(2)
print("deadline and cleanup after blocked transport OK")


class MalformedBackend:
    def request(self, method, path):
        return json.loads("not JSON")


adapter = Adapter(MalformedBackend())
adapter.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
adapter.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
bad_backend = adapter.handle({
    "jsonrpc": "2.0", "id": 7, "method": "tools/call",
    "params": {"name": "kern8_status", "arguments": {}},
})
assert bad_backend["id"] == 7 and bad_backend["error"]["code"] == -32603
assert "not JSON" not in bad_backend["error"]["message"]
bad_arguments = adapter.handle({
    "jsonrpc": "2.0", "id": 8, "method": "tools/call",
    "params": {"name": "not_a_tool", "arguments": {}},
})
assert bad_arguments["error"]["code"] == -32602
print("MCP distinguishes malformed backend JSON from invalid tool arguments")
