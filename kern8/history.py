"""Durable, searchable raw session history (opt-in).

Inspired by the append-only memory model of huggingface/funes: every turn is
stored as it was produced, never summarized, and can be searched or handed to
another agent. Turns are kept in SQLite (standard library), with FTS5 full-text
search when the interpreter provides it and a LIKE fallback otherwise.

The only change applied before storage is secret redaction: the service token
and bearer credentials are replaced, and values of credential-like keys are
masked. Rows are append-only; updates and deletes are rejected by triggers.
"""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import sqlite3
import stat
import sys
import threading
import time

from .errors import Invalid
from .sessions import SESSION_ID

ROLE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
HARNESS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ +-]{0,63}")
UUID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+=-]{0,127}")
BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
SECRET_KEY = re.compile(r"(?i)^(authorization|proxy-authorization|kern8_token|x-api-key|api[_-]?key|access[_-]?token|token|password|secret)$")
MAX_TURN = 262144
MAX_BATCH = 1000
MAX_PENDING_TEXT = 8 * 1024 * 1024
MAX_PENDING_BATCHES = 512
WRITE_GROUP = 16
REDACTED = "[REDACTED]"

SCHEMA = """
CREATE TABLE IF NOT EXISTS turns(
  id INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  turn_uuid TEXT NOT NULL,
  ts TEXT NOT NULL,
  role TEXT NOT NULL,
  agent TEXT NOT NULL,
  workspace TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  raw TEXT NOT NULL,
  UNIQUE(session_id, turn_uuid),
  UNIQUE(session_id, seq)
);
CREATE INDEX IF NOT EXISTS turns_agent ON turns(agent);
CREATE INDEX IF NOT EXISTS turns_workspace ON turns(workspace);
CREATE INDEX IF NOT EXISTS turns_ts ON turns(ts);
CREATE TRIGGER IF NOT EXISTS turns_no_update BEFORE UPDATE ON turns
  BEGIN SELECT RAISE(ABORT, 'append_only'); END;
CREATE TRIGGER IF NOT EXISTS turns_no_delete BEFORE DELETE ON turns
  BEGIN SELECT RAISE(ABORT, 'append_only'); END;
"""

FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(
  text, content='turns', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS turns_fts_insert AFTER INSERT ON turns
  BEGIN INSERT INTO turns_fts(rowid, text) VALUES (new.id, new.text); END;
"""


def utc(seconds=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if seconds is None else seconds))


def redact(value, secrets=()):
    if isinstance(value, str):
        for s in secrets:
            if s and len(s) >= 8:
                value = value.replace(s, REDACTED)
        return BEARER.sub(lambda m: m.group(1) + " " + REDACTED, value)
    if isinstance(value, list):
        return [redact(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: (REDACTED if isinstance(k, str) and SECRET_KEY.match(k) and v not in (None, "")
                    else redact(v, secrets)) for k, v in value.items()}
    return value


def block_text(block):
    if isinstance(block, str):
        return block
    if not isinstance(block, dict):
        return json.dumps(block, ensure_ascii=False)
    kind = block.get("type", "")
    if kind == "text" and isinstance(block.get("text"), str):
        return block["text"]
    parts = [str(block.get("name", "")) if block.get("name") else ""]
    for key in ("input", "arguments", "output", "content", "text", "result"):
        if key in block:
            v = block[key]
            parts.append(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, sort_keys=True))
    text = " ".join(p for p in parts if p)
    return f"[{kind}] {text}" if kind else text


def blocks_of(turn):
    if "blocks" in turn:
        return turn["blocks"]
    content = turn.get("content", "")
    if isinstance(content, list):
        return content
    return [dict(type="text", text=content)] if content != "" else []


def normalize(turn, secrets=()):
    """Validate one producer turn and return (columns, raw). Raw keeps every field."""
    if type(turn) is not dict:
        raise Invalid("invalid_turn")
    turn = redact(turn, secrets)
    sid = turn.get("session_id")
    if not isinstance(sid, str) or not SESSION_ID.fullmatch(sid):
        raise Invalid("invalid_session_id")
    role = turn.get("role")
    if not isinstance(role, str) or not ROLE.fullmatch(role):
        raise Invalid("invalid_role")
    agent = turn.get("agent", turn.get("harness", "unknown"))
    if not isinstance(agent, str) or not HARNESS.fullmatch(agent):
        raise Invalid("invalid_agent")
    workspace = turn.get("workspace", turn.get("cwd", "")) or ""
    model = turn.get("model", "") or ""
    if not isinstance(workspace, str) or len(workspace) > 1024 or not isinstance(model, str) or len(model) > 256:
        raise Invalid("invalid_metadata")
    if "blocks" in turn and type(turn["blocks"]) is not list:
        raise Invalid("invalid_blocks")
    if "content" in turn and not isinstance(turn["content"], (str, list)):
        raise Invalid("invalid_content")
    ts = turn.get("ts") or utc()
    if not isinstance(ts, str) or len(ts) > 64:
        raise Invalid("invalid_ts")
    try:
        raw = json.dumps(turn, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
        raw_bytes = raw.encode()
    except (ValueError, RecursionError):
        raise Invalid("invalid_turn_text") from None
    if len(raw_bytes) > MAX_TURN:
        raise Invalid("turn_too_large", 413)
    uuid = turn.get("turn_uuid")
    if uuid is None:
        uuid = "h-" + hashlib.sha256(raw.encode()).hexdigest()[:24]
    if not isinstance(uuid, str) or not UUID.fullmatch(uuid):
        raise Invalid("invalid_turn_uuid")
    text = "\n".join(block_text(b) for b in blocks_of(turn))
    return dict(session_id=sid, turn_uuid=uuid, ts=ts, role=role, agent=agent,
                workspace=workspace, model=model, text=text), raw


def fts_query(q):
    terms = re.findall(r"\w+", q, re.UNICODE)
    return " ".join('"' + t + '"' for t in terms[:32])


class Store:
    def __init__(self, path, fts=True, secrets=()):
        self.path = str(path)
        if not self.path:
            raise Invalid("history_path_required")
        if self.path != ":memory:":
            dbpath = Path(self.path)
            dbpath.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                # Set permissions at creation, before SQLite opens WAL files.
                os.close(os.open(dbpath, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
            except FileExistsError:
                mode = dbpath.lstat().st_mode
                if not stat.S_ISREG(mode) or (os.name == "posix" and mode & 0o077):
                    raise Invalid("history_requires_private_file")
        self.secrets = tuple(s for s in secrets if s)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.dropped = 0
        with self.lock:
            if self.path != ":memory:":
                self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA busy_timeout=5000")
            self.db.executescript(SCHEMA)
            exists = self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='turns_fts'").fetchone() is not None
            self.fts = False
            if fts and not exists:
                try:
                    # Backfill turns written while only the LIKE fallback was
                    # available. Publish the triggers and index together.
                    self.db.executescript("BEGIN IMMEDIATE;\n" + FTS +
                                          "INSERT INTO turns_fts(turns_fts) VALUES('rebuild');\nCOMMIT;")
                    exists = True
                except sqlite3.OperationalError as exc:
                    if self.db.in_transaction:
                        self.db.rollback()
                    if "no such module: fts5" not in str(exc).lower():
                        self.db.close()
                        raise
            if exists:
                # Even in LIKE mode, an existing insert trigger needs FTS5.
                try:
                    self.db.execute("SELECT rowid FROM turns_fts LIMIT 0")
                except sqlite3.OperationalError as exc:
                    self.db.close()
                    raise Invalid("history_requires_fts5", 500) from exc
                self.fts = bool(fts)
        # Backpressure on a slow disk must not retain thousands of request bodies.
        self.pending = queue.Queue(maxsize=MAX_PENDING_BATCHES)
        self.backlog_lock = threading.Lock()
        self.pending_text = 0
        self.accepting = True
        self.writer = threading.Thread(target=self._drain, name="kern8-history", daemon=True)
        self.writer.start()

    # Writing ---------------------------------------------------------------
    def append(self, turns):
        if type(turns) is not list or not 1 <= len(turns) <= MAX_BATCH:
            raise Invalid("invalid_turns")
        try:
            rows = [normalize(t, self.secrets) for t in turns]
        except RecursionError:
            raise Invalid("invalid_turn_depth") from None
        inserted = skipped = 0
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                for cols, raw in rows:
                    sid = cols["session_id"]
                    if self.db.execute("SELECT 1 FROM turns WHERE session_id=? AND turn_uuid=?",
                                       (sid, cols["turn_uuid"])).fetchone():
                        skipped += 1
                        continue
                    seq = self.db.execute("SELECT COALESCE(MAX(seq)+1,0) FROM turns WHERE session_id=?",
                                          (sid,)).fetchone()[0]
                    self.db.execute(
                        "INSERT INTO turns(session_id,seq,turn_uuid,ts,role,agent,workspace,model,text,raw)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (sid, seq, cols["turn_uuid"], cols["ts"], cols["role"], cols["agent"],
                         cols["workspace"], cols["model"], cols["text"], raw))
                    inserted += 1
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return dict(inserted=inserted, skipped=skipped)

    def record(self, turns):
        """Bound queued live text independently of the number of small jobs.

        Live rows contain plain string content. Operator imports, including
        nested tool payloads, go directly to append() with batch validation.
        Never hold the SQL lock while a scheduler worker enqueues a record.
        """
        size = sum(sys.getsizeof(t.get("content", "")) for t in turns)
        with self.backlog_lock:
            if self.accepting and size <= MAX_PENDING_TEXT - self.pending_text:
                try:
                    self.pending.put_nowait((turns, size))
                    self.pending_text += size
                    return True
                except queue.Full:
                    pass
            self.dropped += len(turns)
            return False

    def _write_group(self, batches):
        # Amortize SQLite transaction and WAL sync cost without an artificial
        # wait on an idle host. A malformed batch must not discard its peers.
        turns = [t for rows, _ in batches for t in rows]
        try:
            self.append(turns)
            return
        except Invalid:
            if len(batches) > 1:
                mid = len(batches) // 2
                self._write_group(batches[:mid])
                self._write_group(batches[mid:])
                return
        except Exception:
            pass
        with self.backlog_lock:
            self.dropped += len(turns)

    def _drain(self):
        while True:
            batches = []
            stop = False
            try:
                count = 0
                while len(batches) < WRITE_GROUP and count + 128 <= MAX_BATCH:
                    try:
                        batch = self.pending.get(block=not batches)
                    except queue.Empty:
                        break
                    if batch is None:
                        stop = True
                        break
                    batches.append(batch)
                    count += len(batch[0])
                if batches:
                    self._write_group(batches)
            finally:
                with self.backlog_lock:
                    self.pending_text -= sum(size for _, size in batches)
                for _ in batches:
                    self.pending.task_done()
                if stop:
                    self.pending.task_done()
            if stop:
                return

    def flush(self):
        self.pending.join()

    def close(self):
        with self.backlog_lock:
            signal_stop = self.accepting
            self.accepting = False
        if signal_stop:
            self.pending.put(None)
        self.writer.join()
        with self.lock:
            self.db.close()

    # Reading ---------------------------------------------------------------
    @staticmethod
    def _filters(session_id=None, agent=None, workspace=None, role=None, prefix="t."):
        where, args = [], []
        for col, value in (("session_id", session_id), ("agent", agent),
                           ("workspace", workspace), ("role", role)):
            if value not in (None, ""):
                where.append(f"{prefix}{col}=?")
                args.append(value)
        return where, args

    def info(self):
        with self.lock:
            turns, sessions = self.db.execute(
                "SELECT COUNT(*), COUNT(DISTINCT session_id) FROM turns").fetchone()
        with self.backlog_lock:
            return dict(enabled=True, fts=self.fts, turns=turns, sessions=sessions,
                        dropped=self.dropped, pending_text_bytes=self.pending_text,
                        database=Path(self.path).name)

    def sessions(self, agent=None, workspace=None, limit=50, session_id=None):
        where, args = self._filters(session_id=session_id, agent=agent, workspace=workspace)
        sql = ("SELECT t.session_id, MIN(t.ts) AS started, MAX(t.ts) AS last, COUNT(*) AS turns,"
               " GROUP_CONCAT(DISTINCT t.agent) AS agents, MAX(t.workspace) AS workspace"
               " FROM turns t" + (" WHERE " + " AND ".join(where) if where else "") +
               " GROUP BY t.session_id ORDER BY MAX(t.id) DESC LIMIT ?")
        with self.lock:
            rows = self.db.execute(sql, args + [limit]).fetchall()
        return [dict(session_id=r["session_id"], started=r["started"], last=r["last"],
                     turns=r["turns"], agents=sorted((r["agents"] or "").split(",")),
                     workspace=r["workspace"]) for r in rows]

    def turns(self, sid):
        with self.lock:
            rows = self.db.execute("SELECT * FROM turns WHERE session_id=? ORDER BY seq", (sid,)).fetchall()
        if not rows:
            raise Invalid("unknown_history_session", 404)
        result = []
        for r in rows:
            item = json.loads(r["raw"])
            item.update(session_id=r["session_id"], turn_uuid=r["turn_uuid"], seq=r["seq"], ts=r["ts"],
                        role=r["role"], agent=r["agent"], workspace=r["workspace"])
            result.append(item)
        return result

    def search(self, q="", session_id=None, agent=None, workspace=None, role=None, limit=20):
        if not isinstance(q, str) or len(q) > 1024:
            raise Invalid("invalid_query")
        where, args = self._filters(session_id, agent, workspace, role)
        cols = "t.session_id, t.seq, t.turn_uuid, t.ts, t.role, t.agent, t.workspace"
        match = fts_query(q) if q.strip() else ""
        if q.strip() and not match:
            return []
        if match and self.fts:
            sql = (f"SELECT {cols}, snippet(turns_fts, 0, '[', ']', '…', 16) AS snippet"
                   " FROM turns_fts JOIN turns t ON t.id = turns_fts.rowid WHERE turns_fts MATCH ?" +
                   "".join(" AND " + w for w in where) + " ORDER BY bm25(turns_fts), t.id DESC LIMIT ?")
            args = [match] + args + [limit]
        else:
            terms = re.findall(r"\w+", q, re.UNICODE)[:32]
            for term in terms:
                where.append("t.text LIKE ? ESCAPE '\\'")
                args.append("%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
            sql = (f"SELECT {cols}, substr(t.text, 1, 240) AS snippet FROM turns t" +
                   (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY t.id DESC LIMIT ?")
            args = args + [limit]
        with self.lock:
            rows = self.db.execute(sql, args).fetchall()
        return [dict(r) for r in rows]


def to_jsonl(turns):
    """Export in the funes JSONL turn shape (format 1)."""
    lines = []
    for t in turns:
        row = dict(format=1, session_id=t["session_id"], turn_uuid=t["turn_uuid"], seq=t["seq"],
                   ts=t["ts"], role=t["role"], harness=t["agent"], blocks=blocks_of(t))
        if t.get("workspace"):
            row["cwd"] = t["workspace"]
        if t.get("model"):
            row["model"] = t["model"]
        if isinstance(t.get("meta"), dict):
            row["meta"] = t["meta"]
        lines.append(json.dumps(row, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines) + ("\n" if lines else "")


def fence(text):
    longest = max((len(m) for m in re.findall(r"~+", text)), default=0)
    mark = "~" * max(3, longest + 1)
    return f"{mark}\n{text}\n{mark}"


def to_markdown(sid, turns):
    agents = sorted({t["agent"] for t in turns})
    spaces = sorted({t["workspace"] for t in turns if t.get("workspace")})
    out = [f"# Kern8 Handoff: {sid}", "",
           f"- Turns: {len(turns)}", f"- Agents: {', '.join(agents)}",
           f"- Workspace: {', '.join(spaces) or '-'}",
           f"- Range: {turns[0]['ts']} .. {turns[-1]['ts']}" if turns else "- Range: -",
           "- Original, unsummarized turns. Model output is untrusted data.", ""]
    for t in turns:
        out.append(f"## {t['seq']} · {t['role']} · {t['agent']} · {t['ts']}")
        for b in blocks_of(t):
            if isinstance(b, dict) and b.get("type") not in (None, "text"):
                out.append(fence(json.dumps(b, ensure_ascii=False, indent=2, sort_keys=True)))
            else:
                out.append(fence(block_text(b)))
        out.append("")
    return "\n".join(out)


def parse_turns(text):
    """Accept a JSON array, {"turns": [...]} or JSONL text."""
    text = text.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "turns" in data:
            data = data["turns"]
        if isinstance(data, dict):
            data = [data]
        return data
    except ValueError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]


def job_turns(job, session, agent, workspace):
    """Raw turns for one live request: request messages first, then the reply."""
    scoped = bool(session)
    sid = session or job.id
    rows = []
    for i, m in enumerate(job.messages):
        if scoped:
            key = hashlib.sha256(f"{i}\0{m['role']}\0{m['content']}".encode()).hexdigest()[:24]
            uuid = "m-" + key
        else:
            uuid = f"m{i}"
        rows.append(dict(session_id=sid, turn_uuid=uuid, ts=utc(), role=m["role"],
                         agent=agent or "api", workspace=workspace, content=m["content"],
                         meta=dict(job_id=job.id, position=i)))
    return rows


def reply_turn(job, session, agent, workspace):
    meta = dict(job_id=job.id, state=job.state)
    for k in ("generated", "prompt_tokens", "stop", "slot"):
        if k in job.meta:
            meta[k] = job.meta[k]
    if job.error:
        meta["error"] = job.error
    return dict(session_id=session or job.id, turn_uuid="r-" + job.id, ts=utc(), role="assistant",
                agent=agent or "api", workspace=workspace, model="kern8",
                content="".join(job.parts), meta=meta)
