"""Briefing, session isolation and durable raw history against the mock backend."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import service
from kern8.history import Store, parse_turns, to_jsonl
from kern8.native import Backend
from kern8.notify import Notifier
from kern8.runtime import Invalid, Runtime
from kern8.server import Server, bind_address
from kern8.sessions import Registry

KEY = service.KEY
ENV = dict(os.environ, KERN8_TOKEN=KEY, PYTHONIOENCODING="utf-8")


def client_for(port):
    def call(method, route, body=None, code=200, session=None, raw=False, headers=None):
        conn = HTTPConnection("127.0.0.1", port, timeout=20)
        h = {"Content-Type": "application/json", "Authorization": "Bearer " + KEY}
        if session:
            h["X-Kern8-Session"] = session
        h.update(headers or {})
        try:
            conn.request(method, "/v1/" + route, None if body is None else json.dumps(body), h)
            resp = conn.getresponse()
            data = resp.read()
            assert resp.status == code, (method, route, resp.status, data)
            return data.decode() if raw else json.loads(data)
        finally:
            conn.close()
    return call


def wait(call, key, session=None, states=("done", "cancelled", "failed")):
    until = time.monotonic() + 15
    while time.monotonic() < until:
        row = call("GET", "jobs/" + key, session=session)
        if row["state"] in states:
            return row
        time.sleep(.01)
    raise AssertionError("timeout")


def mcp(port, requests, *extra):
    lines = "".join(json.dumps(dict(jsonrpc="2.0", **r)) + "\n" for r in requests)
    res = subprocess.run([sys.executable, "-m", "kern8.mcp", "--port", str(port), *extra], input=lines,
                         text=True, capture_output=True, check=True, timeout=30, env=ENV, cwd=ROOT,
                         encoding="utf-8")
    return {r["id"]: r for r in map(json.loads, res.stdout.splitlines())}


def cli(*args):
    res = subprocess.run([sys.executable, "-m", "kern8", *args], text=True, capture_output=True,
                         timeout=30, env=ENV, cwd=ROOT, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    return res.stdout


def unit(tmp):
    # Bind addresses: loopback or one interface, never a wildcard.
    assert bind_address("100.101.102.103") == "100.101.102.103"
    for bad in ("0.0.0.0", "::", "localhost", "224.0.0.1"):
        try:
            bind_address(bad)
        except Invalid:
            continue
        raise AssertionError(bad)
    # Registry: ids, limits, port blocks.
    reg = Registry(limit=2, port_base=30000, port_block=4)
    a = reg.open("a", "codex", "/w/a", ports=True)
    b = reg.open(None, ports=True)
    assert a.ports == (30000, 30003) and b.ports == (30004, 30007) and b.id.startswith("s-")
    for bad in (lambda: reg.open("c"), lambda: reg.open("a b"), lambda: Registry(port_base=None).open("x", ports=True)):
        try:
            bad()
        except Invalid:
            continue
        raise AssertionError("registry accepted invalid input")
    reg.close("a")
    assert reg.open("c", ports=True).ports == (30000, 30003)
    # Store: FTS and LIKE fallback, append-only, persistence, redaction.
    secret = "s3cr3t-token-value-0123456789"
    for fts in (True, False):
        path = tmp / f"unit-{fts}.sqlite3"
        store = Store(path, fts=fts, secrets=(secret,))
        turns = [dict(session_id="u1", role="user", harness="claude-code", cwd="/w/u",
                      content="Warum ist die Historie append-only? token " + secret),
                 dict(session_id="u1", role="assistant", harness="claude-code", cwd="/w/u",
                      blocks=[dict(type="text", text="Weil nichts verloren gehen soll."),
                              dict(type="tool_call", name="grep", input=dict(pattern="append")),
                              dict(type="tool_result", name="grep", output="history.py:1 append-only",
                                   headers={"Authorization": "Bearer abcdefghijklmnop"})]),
                 dict(session_id="u2", role="user", harness="codex", content="Ganz anderes Thema")]
        assert store.append(turns) == dict(inserted=3, skipped=0)
        assert store.append(turns[:1])["skipped"] == 1
        hits = store.search("verloren")
        assert [h["session_id"] for h in hits] == ["u1"] and hits[0]["role"] == "assistant", hits
        assert store.search("history.py append", agent="claude-code")[0]["seq"] == 1
        assert store.search("Thema", agent="claude-code") == []
        assert store.search("", agent="codex")[0]["session_id"] == "u2"
        assert store.search("***") == []
        full = store.turns("u1")
        assert [t["seq"] for t in full] == [0, 1] and full[1]["blocks"][1]["input"] == dict(pattern="append")
        assert full[1]["blocks"][2]["headers"]["Authorization"] == "[REDACTED]"
        assert secret not in json.dumps(full) and "[REDACTED]" in full[0]["content"]
        try:
            with store.lock:
                store.db.execute("UPDATE turns SET text='x'")
            raise AssertionError("update allowed")
        except sqlite3.DatabaseError:
            pass
        assert store.info()["fts"] == fts or not fts
        store.close()
        assert secret.encode() not in path.read_bytes()
        again = Store(path, fts=fts)
        assert again.info()["turns"] == 3 and len(again.turns("u1")) == 2
        # Handoff round trip through funes JSONL keeps ids and content.
        other = Store(tmp / f"handoff-{fts}.sqlite3", fts=fts)
        exported = to_jsonl(again.turns("u1"))
        assert other.append(parse_turns(exported)) == dict(inserted=2, skipped=0)
        assert other.append(parse_turns(exported))["skipped"] == 2
        assert [t["blocks"] for t in other.turns("u1")] == [json.loads(l)["blocks"] for l in exported.splitlines()]
        other.close()
        again.close()
    for bad in ([dict(role="user", content="x")], [dict(session_id="a:b", role="user", content="x")],
                [dict(session_id="ok", role="User!", content="x")], []):
        store = Store(":memory:")
        try:
            store.append(bad)
            raise AssertionError(bad)
        except Invalid:
            pass
        finally:
            store.close()
    # systemd notify protocol.
    if hasattr(socket, "AF_UNIX") and sys.platform != "win32":
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.bind(str(tmp / "notify"))
            sock.settimeout(2)
            n = Notifier(dict(NOTIFY_SOCKET=str(tmp / "notify"), WATCHDOG_USEC="2000000"))
            assert n.ready() and sock.recv(64) == b"READY=1"
            assert n.tick() and sock.recv(64) == b"WATCHDOG=1"
            assert not n.tick()
    assert not Notifier({}).ready()
    print("registry, history store (FTS5 and LIKE), redaction, handoff and notify OK")


def live(tmp, fixture):
    db = tmp / "live.sqlite3"
    store = Store(db, secrets=(KEY,))
    rt = Runtime(Backend(fixture, 15000), capacity=16, workers=1, policy="edf_prefix", retention=30,
                 history=store, sessions=Registry(limit=8, port_base=20000, port_block=8))
    srv = Server(0, rt, KEY, info=dict(backend_mode="external llama-server"))
    thread = threading.Thread(target=srv.serve_forever)
    thread.start()
    call = client_for(srv.server_port)
    try:
        # Briefing as JSON and markdown.
        b = call("GET", "briefing")
        assert b["listen"]["port"] == srv.server_port and b["history"]["enabled"] and b["history"]["fts"]
        assert b["sessions"]["header"] == "X-Kern8-Session" and b["sessions"]["port_pool"]["first"] == 20000
        assert b["routing"]["mode"] == "off" and b["limits"]["context_tokens_per_slot"] == 512
        assert "kern8_history_search" in b["mcp"]["tools"] and "GET /v1/briefing" in b["endpoints"]
        assert call("GET", "briefing") == b
        md = call("GET", "briefing?format=markdown", raw=True)
        assert md.startswith("# Kern8 Live Briefing") and "History: on (FTS5" in md
        assert call("GET", "briefing", raw=True, headers={"Accept": "text/markdown"}) == md
        call("GET", "briefing?format=xml", code=400)
        assert KEY not in md and KEY not in json.dumps(b)
        # Sessions.
        alpha = call("POST", "sessions", dict(session_id="alpha", agent="codex", workspace="/w/alpha", ports=True), 201)
        beta = call("POST", "sessions", dict(session_id="beta", agent="claude-code", ports=True), 201)
        assert alpha["ports"] == dict(first=20000, last=20007) and beta["ports"]["first"] == 20008
        call("POST", "sessions", dict(session_id="alpha"), 409)
        call("POST", "sessions", dict(session_id="alpha", bad=1), 400)
        prompt = dict(prompt="Once upon a time", max_tokens=8)
        a = call("POST", "jobs", prompt, 202, session="alpha")
        assert a["session_id"] == "alpha"
        b2 = call("POST", "jobs", dict(prompt, session_id="beta"), 202)
        call("POST", "jobs", dict(prompt, session_id="beta"), 400, session="alpha")
        u = call("POST", "jobs", prompt, 202)
        assert wait(call, a["id"], "alpha")["content"] == "Grüße 🌍"
        wait(call, b2["id"], "beta")
        wait(call, u["id"])
        assert [j["id"] for j in call("GET", "jobs", session="alpha")["data"]] == [a["id"]]
        assert [j["id"] for j in call("GET", "jobs?session_id=beta")["data"]] == [b2["id"]]
        assert len(call("GET", "jobs")["data"]) == 3
        call("GET", "jobs?session_id=beta", code=400, session="alpha")
        call("GET", "jobs/" + a["id"], code=404, session="beta")
        call("DELETE", "jobs/" + a["id"], code=404, session="beta")
        call("GET", "jobs/" + u["id"], code=404, session="alpha")
        assert call("GET", "jobs/" + a["id"])["session_id"] == "alpha"
        assert [s["id"] for s in call("GET", "sessions", session="alpha")["data"]] == ["alpha"]
        assert len(call("GET", "sessions")["data"]) == 2
        assert call("GET", "sessions/alpha")["jobs"] == {"done": 1}
        call("DELETE", "sessions/beta", code=403, session="alpha")
        call("GET", "sessions/nobody", code=404)
        # Cross-session cancel protection on a running job.
        service.ready.clear()
        service.release.clear()
        held = call("POST", "jobs", dict(prompt="hold", max_tokens=8), 202, session="beta")["id"]
        assert service.ready.wait(5)
        call("DELETE", "jobs/" + held, code=404, session="alpha")
        assert call("GET", "jobs/" + held, session="beta")["state"] == "running"
        closed = call("DELETE", "sessions/beta", session="beta")
        assert closed["closed"] and closed["cancelled"] == 1
        service.release.set()
        assert wait(call, held)["state"] == "cancelled"
        assert [s["id"] for s in call("GET", "sessions")["data"]] == ["alpha"]
        # Implicit sessions from the header.
        imp = call("POST", "jobs", dict(prompt="Once upon a time with " + KEY, max_tokens=8), 202,
                   session="gamma", headers={"X-Kern8-Agent": "opencode", "X-Kern8-Workspace": "/w/g%C3%A4"})
        wait(call, imp["id"], "gamma")
        g = call("GET", "sessions/gamma")
        assert g["implicit"] and g["agent"] == "opencode" and g["workspace"] == "/w/gä"
        # Repeat the same conversation: request turns dedupe, replies are appended.
        a2 = call("POST", "jobs", prompt, 202, session="alpha")
        wait(call, a2["id"], "alpha")
        store.flush()
        sessions = {s["session_id"]: s for s in call("GET", "history/sessions")["data"]}
        assert {"alpha", "beta", "gamma", u["id"]} <= set(sessions), sessions
        alpha_turns = call("GET", "history/sessions/alpha")["turns"]
        assert [t["role"] for t in alpha_turns] == ["user", "assistant", "assistant"], alpha_turns
        assert alpha_turns[0]["content"] == "Once upon a time" and alpha_turns[1]["content"] == "Grüße 🌍"
        assert alpha_turns[1]["meta"]["job_id"] == a["id"] and alpha_turns[0]["workspace"] == "/w/alpha"
        assert alpha_turns[0]["agent"] == "codex"
        beta_turns = call("GET", "history/sessions/beta")["turns"]
        assert beta_turns[-1]["meta"]["state"] == "cancelled" and beta_turns[-1]["content"] == "Grüße "
        gamma = call("GET", "history/sessions/gamma")["turns"]
        assert KEY not in json.dumps(gamma) and "[REDACTED]" in gamma[0]["content"]
        assert KEY.encode() not in db.read_bytes()
        hits = call("GET", "history/search?q=Gr%C3%BC%C3%9Fe&agent=codex")["data"]
        assert hits and {h["session_id"] for h in hits} == {"alpha"}
        assert call("GET", "history/search?q=hold&session_id=beta")["data"][0]["role"] == "user"
        call("GET", "history/search?limit=0", code=400)
        call("GET", "history/sessions/unknown", code=404)
        handoff = call("GET", "history/sessions/alpha?format=markdown", raw=True)
        assert handoff.startswith("# Kern8 Handoff: alpha") and "Grüße 🌍" in handoff
        jsonl = call("GET", "history/sessions/alpha?format=jsonl", raw=True)
        assert len(jsonl.splitlines()) == 3 and json.loads(jsonl.splitlines()[0])["harness"] == "codex"
        moved = [dict(json.loads(l), session_id="alpha-copy") for l in jsonl.splitlines()]
        assert call("POST", "history/ingest", dict(turns=moved)) == dict(inserted=3, skipped=0)
        assert call("POST", "history/ingest", dict(turns=moved))["skipped"] == 3
        call("POST", "history/ingest", dict(turns=[], extra=1), 400)
        print("briefing JSON and markdown, session isolation, cross-session cancel guard and live history OK")

        # MCP: briefing, bound session, jobs, history search, handoff and ingest.
        out = mcp(srv.server_port, [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-11-25")),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/call", params=dict(name="kern8_briefing", arguments=dict(format="markdown"))),
            dict(id=3, method="tools/call", params=dict(name="kern8_session_open",
                                                         arguments=dict(session_id="delta", agent="mcp-agent"))),
            dict(id=4, method="tools/call", params=dict(name="kern8_submit", arguments=dict(prompt="Once upon a time", max_tokens=8))),
            dict(id=5, method="tools/call", params=dict(name="kern8_jobs", arguments={})),
            dict(id=6, method="tools/call", params=dict(name="kern8_history_search", arguments=dict(q="Grüße", session_id="alpha"))),
            dict(id=7, method="tools/call", params=dict(name="kern8_history_get", arguments=dict(session_id="alpha", format="markdown"))),
            dict(id=8, method="tools/call", params=dict(name="kern8_history_ingest", arguments=dict(
                turns=[dict(session_id="mcp-note", role="user", harness="mcp-agent", content="Übergabe für den nächsten Agenten")]))),
            dict(id=9, method="tools/call", params=dict(name="kern8_get", arguments=dict(id=a["id"]))),
            dict(id=10, method="tools/call", params=dict(name="kern8_history_get", arguments=dict(session_id="../x"))),
            dict(id=11, method="tools/call", params=dict(name="kern8_sessions", arguments={})),
        ])
        text = lambda i: out[i]["result"]["content"][0]["text"]
        assert text(2).startswith("# Kern8 Live Briefing")
        assert json.loads(text(3))["id"] == "delta"
        job = json.loads(text(4))
        assert job["session_id"] == "delta"
        assert [j["id"] for j in json.loads(text(5))["data"]] == [job["id"]]
        assert json.loads(text(6))["data"][0]["session_id"] == "alpha"
        assert text(7).startswith("# Kern8 Handoff: alpha")
        assert json.loads(text(8)) == dict(inserted=1, skipped=0)
        assert out[9]["result"].get("isError") and text(9) == "unknown_or_expired"
        assert out[10]["error"]["code"] == -32602
        assert [s["id"] for s in json.loads(text(11))["data"]] == ["delta"]
        out = mcp(srv.server_port, [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-11-25")),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/call", params=dict(name="kern8_jobs", arguments={})),
            dict(id=3, method="tools/call", params=dict(name="kern8_session_close", arguments={})),
        ], "--session", "delta")
        assert [j["session_id"] for j in json.loads(out[2]["result"]["content"][0]["text"])["data"]] == ["delta"]
        assert json.loads(out[3]["result"]["content"][0]["text"])["closed"]
        print("MCP briefing, bound sessions, history search, handoff and ingest OK")

        # CLI against the service and offline against the database.
        port = str(srv.server_port)
        assert cli("--port", port, "briefing", "--markdown").startswith("# Kern8 Live Briefing")
        assert json.loads(cli("--port", port, "--session", "alpha", "jobs"))["data"][0]["session_id"] == "alpha"
        opened = json.loads(cli("--port", port, "--agent", "cli", "sessions", "open", "epsilon", "--ports"))
        assert opened["agent"] == "cli" and "ports" in opened
        assert json.loads(cli("--port", port, "sessions", "close", "epsilon"))["closed"]
        assert "Grüße" in cli("--port", port, "history", "show", "alpha", "--format", "markdown")
        assert json.loads(cli("--port", port, "history", "search", "Übergabe"))["data"][0]["session_id"] == "mcp-note"
        note = tmp / "note.jsonl"
        note.write_text(json.dumps(dict(session_id="cli-note", role="user", harness="cli", content="Datei-Import")) + "\n",
                        encoding="utf-8")
        assert json.loads(cli("--port", port, "history", "ingest", str(note)))["inserted"] == 1
        store.flush()
    finally:
        service.release.set()
        srv.shutdown()
        thread.join()
        rt.close()
        srv.server_close()
    hits = json.loads(cli("history", "--db", str(db), "search", "Datei-Import"))
    assert hits[0]["session_id"] == "cli-note"
    assert "Kern8 Handoff: alpha" in cli("history", "--db", str(db), "show", "alpha", "--format", "markdown")
    listed = json.loads(cli("history", "--db", str(db), "list", "--by-agent", "codex"))
    assert {s["session_id"] for s in listed} >= {"alpha", "alpha-copy"}
    print("CLI briefing, sessions and history (service and offline database) OK")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        tmp = Path(name)
        unit(tmp)
        with ThreadingHTTPServer(("127.0.0.1", 0), service.Mock) as fixture:
            threading.Thread(target=fixture.serve_forever, daemon=True).start()
            try:
                live(tmp, fixture.server_port)
            finally:
                fixture.shutdown()
