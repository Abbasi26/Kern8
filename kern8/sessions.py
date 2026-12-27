"""Session registry for parallel agents on one Kern8 Live host.

A session is an isolated work context inside the existing trust domain: it owns
its jobs, carries agent and workspace metadata and can reserve a block of ports
as a hint for the agent's own tools. Kern8 never binds the reserved ports.
"""
from dataclasses import dataclass, field
import re
import secrets
import threading
import time
import zlib

from .errors import Invalid

SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+=-]{0,127}")
AGENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ +-]{0,63}")
HEADER = "X-Kern8-Session"


def session_id(value, name="session_id"):
    if not isinstance(value, str) or not SESSION_ID.fullmatch(value):
        raise Invalid("invalid_" + name)
    return value


def agent_name(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or not AGENT.fullmatch(value):
        raise Invalid("invalid_agent")
    return value


def workspace_path(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or len(value) > 1024 or any(ord(c) < 32 for c in value):
        raise Invalid("invalid_workspace")
    return value


@dataclass
class Session:
    id: str
    agent: str = ""
    workspace: str = ""
    created: float = field(default_factory=time.time)
    implicit: bool = False
    ports: tuple = ()
    block: int = -1

    def view(self, workers=1):
        result = dict(id=self.id, agent=self.agent, workspace=self.workspace,
                      created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.created)),
                      implicit=self.implicit, slot_hint=zlib.crc32(self.id.encode()) % max(1, workers))
        if self.ports:
            result["ports"] = dict(first=self.ports[0], last=self.ports[1])
        return result


class Registry:
    def __init__(self, limit=32, port_base=None, port_block=8):
        if not 1 <= limit <= 256 or not 1 <= port_block <= 256:
            raise Invalid("invalid_session_limits")
        if port_base is not None and not 1024 <= port_base <= 65535 - limit * port_block + 1:
            raise Invalid("invalid_session_port_base")
        self.limit, self.port_base, self.port_block = limit, port_base, port_block
        self.lock = threading.RLock()
        self.items = {}

    def _block(self):
        used = {s.block for s in self.items.values()}
        return next(i for i in range(self.limit) if i not in used)

    def open(self, sid=None, agent="", workspace="", ports=False, implicit=False):
        sid = session_id(sid) if sid is not None else "s-" + secrets.token_hex(8)
        agent, workspace = agent_name(agent), workspace_path(workspace)
        if type(ports) is not bool:
            raise Invalid("invalid_ports")
        if ports and self.port_base is None:
            raise Invalid("no_port_pool", 409)
        with self.lock:
            if sid in self.items:
                raise Invalid("session_exists", 409)
            if len(self.items) >= self.limit:
                raise Invalid("too_many_sessions", 429)
            item = Session(sid, agent, workspace, implicit=implicit)
            item.block = self._block()
            if ports:
                first = self.port_base + item.block * self.port_block
                item.ports = (first, first + self.port_block - 1)
            self.items[sid] = item
            return item

    def ensure(self, sid, agent="", workspace=""):
        with self.lock:
            item = self.items.get(session_id(sid))
            if item is None:
                return self.open(sid, agent, workspace, implicit=True)
            return item

    def get(self, sid):
        with self.lock:
            item = self.items.get(session_id(sid))
            if item is None:
                raise Invalid("unknown_session", 404)
            return item

    def close(self, sid):
        with self.lock:
            item = self.get(sid)
            del self.items[sid]
            return item

    def list(self):
        with self.lock:
            return sorted(self.items.values(), key=lambda s: (s.created, s.id))

    @staticmethod
    def check_agent(value):
        return agent_name(value)

    @staticmethod
    def check_workspace(value):
        return workspace_path(value)

    def info(self):
        with self.lock:
            pool = None
            if self.port_base is not None:
                pool = dict(first=self.port_base, block=self.port_block,
                            last=self.port_base + self.limit * self.port_block - 1)
            return dict(active=len(self.items), max=self.limit, header=HEADER, port_pool=pool)
