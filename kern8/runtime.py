"""One private trust domain. No prompts, completions or keys on disk unless --history-db opts in."""
from collections import Counter, deque
from dataclasses import dataclass, field
import math
import secrets
import threading
import time

from .errors import Invalid
from .native import BackendError, Profile
from .history import job_turns, reply_turn
from .sessions import Registry


def clock():
    return time.monotonic_ns() // 1_000_000


def integer(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        raise Invalid("invalid_" + name)
    return value


def messages(data):
    items = data.get("messages")
    if "prompt" in data and items is None:
        items = [{"role": "user", "content": data["prompt"]}]
    if type(items) is not list or not 1 <= len(items) <= 128:
        raise Invalid("invalid_messages")
    result = []
    size = 0
    for m in items:
        if type(m) is not dict or set(m) != {"role", "content"} or m["role"] not in ("system", "user", "assistant"):
            raise Invalid("invalid_role_or_fields")
        s = m["content"]
        if not isinstance(s, str) or not s.strip() or chr(0) in s:
            raise Invalid("invalid_content")
        try:
            size += len(s.encode())
        except UnicodeError:
            raise Invalid("invalid_utf8") from None
        if size > 262144:
            raise Invalid("prompt_too_large", 413)
        result.append(dict(m))
    return tuple(result)


@dataclass
class Job:
    messages: tuple
    output: int
    due: int
    weight: int
    temperature: int
    seed: int
    created: int
    id: str = field(default_factory=lambda: "k8-" + secrets.token_hex(12))
    state: str = "preparing"
    cancel: threading.Event = field(default_factory=threading.Event)
    parts: list = field(default_factory=list)
    tokens: object = None
    prepared: int = 0
    started: int = 0
    first: int = 0
    ended: int = 0
    error: str = ""
    meta: dict = field(default_factory=dict)
    session: str = ""
    agent: str = ""
    workspace: str = ""

    def view(self, content=True):
        result = dict(id=self.id, state=self.state, elapsed_ms=(self.ended or clock()) - self.created,
                      due_ms=self.due, weight=self.weight, **self.meta)
        if self.prepared:
            result["prepare_ms"] = self.prepared - self.created
        if self.started:
            result["queue_ms"] = self.started - self.prepared
        if self.first:
            result["ttft_ms"] = self.first - self.created
        if self.error:
            result["error"] = self.error
        if self.session:
            result["session_id"] = self.session
        if content:
            result["content"] = "".join(self.parts)
        return result


@dataclass
class Slot:
    index: int
    profile: Profile
    previous: object = None
    active: str = ""


class Runtime:
    def __init__(self, backend, capacity=32, workers=1, policy="robust", max_wait=30000,
                 retention=300, rates=(250, 20, 50, 80), monitor=None, *, history=None,
                 sessions=None):
        if not 1 <= workers <= min(8, backend.props.slots) or not 1 <= capacity <= 64:
            raise Invalid("invalid_capacity_or_slot_count")
        self.backend, self.capacity = backend, capacity
        self.policy, self.max_wait, self.retention = policy, max_wait, retention
        self.cv = threading.Condition()
        self.stopping = False
        self.monitor = monitor
        self.history = history
        self.sessions = sessions if sessions is not None else Registry()
        self.stop_event = threading.Event()
        self.jobs = {}
        self.finished = deque()
        self.stats = Counter()
        self.latencies = deque(maxlen=256)
        self.slots = [Slot(i, Profile(*rates)) for i in range(workers)]
        self.threads = [threading.Thread(target=self.worker, args=(slot,)) for slot in self.slots]
        self.threads += [threading.Thread(target=self.prepare) for _ in range(min(2, capacity))]
        self.threads.append(threading.Thread(target=self.reap))
        if monitor is not None:
            self.threads.append(threading.Thread(target=self.sample_gpu))
        for t in self.threads:
            t.start()

    def sample_gpu(self):
        while not self.stop_event.is_set():
            sample = self.monitor.read()
            with self.cv:
                self.monitor.update(sample, time.monotonic())
                self.cv.notify_all()
            self.stop_event.wait(1)

    def reap(self):
        with self.cv:
            while not self.stopping:
                self.prune()
                self.cv.wait(1)

    def prune(self):
        while self.finished and (len(self.finished) > 64 or
                                 clock() - self.finished[0].ended >= self.retention * 1000):
            self.jobs.pop(self.finished.popleft().id, None)

    def submit(self, data, created=None, session=None, agent="", workspace=""):
        if not isinstance(data, dict):
            raise Invalid("object_required")
        data = dict(data)
        body_session = data.pop("session_id", None)
        if body_session is not None and session is not None and body_session != session:
            raise Invalid("session_mismatch")
        session = session if session is not None else body_session
        agent = data.pop("agent", None) or agent
        workspace = data.pop("workspace", None) or workspace
        allowed = {"prompt", "messages", "weight", "due_ms", "max_tokens", "temperature", "seed"}
        if set(data) - allowed or ("prompt" in data and "messages" in data):
            raise Invalid("unsupported_fields")
        temp = data.get("temperature", 0)
        if type(temp) not in (int, float) or not 0 <= temp <= 2:
            raise Invalid("invalid_temperature")
        job = Job(messages(data), integer(data.get("max_tokens", 128), 1, 32767, "max_tokens"),
                  integer(data.get("due_ms", 0), 0, 86400000, "due_ms"),
                  integer(data.get("weight", 1), 1, 1000, "weight"), round(temp * 1000),
                  integer(data.get("seed", 42), 0, 2147483647, "seed"), created or clock())
        with self.cv:
            self.prune()
            if self.stopping:
                raise Invalid("shutting_down", 503)
            if sum(not j.ended for j in self.jobs.values()) >= self.capacity:
                self.stats["rejected"] += 1
                raise Invalid("queue_full", 429)
            if session is not None:
                item = self.sessions.ensure(session, agent, workspace)
                job.session = item.id
                job.agent = item.agent or self.sessions.check_agent(agent)
                job.workspace = item.workspace or self.sessions.check_workspace(workspace)
            else:
                job.agent = self.sessions.check_agent(agent)
                job.workspace = self.sessions.check_workspace(workspace)
            self.jobs[job.id] = job
            self.stats["submitted"] += 1
            if self.history is not None:
                self.history.record(job_turns(job, job.session, job.agent, job.workspace))
            self.cv.notify_all()
        return job

    def visible(self, job, session=None):
        """Scoped callers only see their own jobs. Unscoped callers keep full access."""
        if session is not None and job.session != session:
            raise Invalid("unknown_or_expired", 404)
        return job

    def list_jobs(self, session=None):
        with self.cv:
            self.prune()
            items = [j for j in self.jobs.values() if session is None or j.session == session]
            return [j.view(False) for j in sorted(items, key=lambda j: (j.created, j.id))]

    def session_view(self, item):
        with self.cv:
            mine = [j for j in self.jobs.values() if j.session == item.id]
            view = item.view(len(self.slots))
            view["jobs"] = dict(Counter(j.state for j in mine))
            return view

    def close_session(self, sid):
        with self.cv:
            item = self.sessions.close(sid)
            cancelled = 0
            for job in list(self.jobs.values()):
                if job.session == item.id and not job.ended:
                    self.cancel(job)
                    cancelled += 1
            view = item.view(len(self.slots))
            view.update(closed=True, cancelled=cancelled)
            return view

    def get(self, key):
        with self.cv:
            self.prune()
            if key not in self.jobs:
                raise Invalid("unknown_or_expired", 404)
            return self.jobs[key]

    def finish(self, job, state, error=""):
        if job.ended:
            return
        job.state, job.error, job.ended = state, error, clock()
        if self.history is not None:
            self.history.record([reply_turn(job, job.session, job.agent, job.workspace)])
        job.messages, job.tokens = (), None
        self.stats[state] += 1
        if state == "done":
            self.latencies.append(job.ended - job.created)
            complete = bool(job.parts and job.meta["generated"] and job.meta["stop"] != "limit")
            job.meta["complete"] = complete
            job.meta["on_time"] = bool(complete and job.due and job.ended - job.created <= job.due)
            if job.meta["on_time"]:
                self.stats["on_time"] += 1
            if complete:
                self.stats["complete"] += 1
        self.finished.append(job)
        self.prune()
        self.cv.notify_all()

    def cancel(self, job):
        with self.cv:
            if not job.ended:
                job.cancel.set()
                if job.state in ("preparing", "queued"):
                    self.finish(job, "cancelled")
                self.cv.notify_all()
            return job.view(False)

    def failure(self, job, exc):
        if job.cancel.is_set():
            self.finish(job, "cancelled")
        else:
            self.finish(job, "failed", str(exc) if isinstance(exc, BackendError) else "internal")

    def prepare(self):
        while True:
            with self.cv:
                if self.stopping:
                    return
                job = next((j for j in self.jobs.values() if j.state == "preparing"), None)
                if job is None:
                    self.cv.wait()
                    continue
                job.state = "tokenizing"
            try:
                tokens = self.backend.prepare(job)
                with self.cv:
                    if job.cancel.is_set():
                        self.finish(job, "cancelled")
                    else:
                        job.tokens, job.prepared, job.state = tokens, clock(), "queued"
                        job.meta["prompt_tokens"] = tokens.length
                        self.cv.notify_all()
            except Exception as exc:
                with self.cv:
                    self.failure(job, exc)

    def worker(self, slot):
        while True:
            with self.cv:
                if self.stopping:
                    return
                # Admit one request at a time under pressure. No running work is killed.
                if self.monitor and self.monitor.view()["pressure"] and any(s.active for s in self.slots):
                    self.cv.wait(1)
                    continue
                pending = [j for j in self.jobs.values() if j.state == "queued"]
                if not pending:
                    self.cv.wait()
                    continue
                try:
                    choice = self.backend.choose(pending, slot, clock(), self.max_wait, self.policy)
                except Exception as exc:
                    self.failure(pending[0], exc)
                    continue
                job = pending[choice.index]
                slot.active = job.id
                job.started, job.state = clock(), "running"
                job.meta.update(slot=slot.index, prefix=choice.prefix, window=choice.window,
                                forced=bool(choice.forced))
                self.cv.notify_all()

            def on_part(part):
                with self.cv:
                    job.first = job.first or clock()
                    job.parts.append(part)
                    self.cv.notify_all()

            try:
                usage = self.backend.generate(job, slot, on_part)
                with self.cv:
                    if job.cancel.is_set():
                        slot.previous = None
                        self.finish(job, "cancelled")
                    else:
                        self.backend.lib.k8_observe(slot.profile, job.tokens.length, choice.prefix, usage)
                        slot.previous = job.tokens
                        job.meta.update(generated=usage.predicted, prompt_n=usage.fresh,
                                        prefill_ms=usage.prefill_ms, decode_ms=usage.decode_ms,
                                        stop=("none", "eos", "word", "limit")[usage.stop])
                        self.finish(job, "done")
                    slot.active = ""
            except Exception as exc:
                with self.cv:
                    slot.previous, slot.active = None, ""
                    self.failure(job, exc)

    def status(self):
        with self.cv:
            times = sorted(self.latencies)
            return dict(gpu=self.monitor.view() if self.monitor else None, policy=self.policy, capacity=self.capacity, context=self.backend.props.context,
                        states=dict(Counter(j.state for j in self.jobs.values() if not j.ended)),
                        counters=dict(self.stats), p95_ms=times[math.ceil(.95 * len(times))-1] if times else None,
                        slots=[dict(slot=s.index, busy=bool(s.active), **s.profile.snapshot()) for s in self.slots],
                        sessions=self.sessions.info()["active"],
                        history=self.history is not None)

    def close(self):
        with self.cv:
            self.stopping = True
            self.stop_event.set()
            for job in list(self.jobs.values()):
                self.cancel(job)
            self.cv.notify_all()
        for thread in self.threads:
            thread.join()
        self.backend.close()
        if self.history is not None:
            self.history.close()
