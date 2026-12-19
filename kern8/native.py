"""ctypes binding for include/k8_live.h. Load only the library beside this package."""
import ctypes as c
import json
import os
from pathlib import Path

U = c.c_uint
Poll = c.CFUNCTYPE(c.c_int, c.c_void_p)
Emit = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_void_p, c.c_size_t)
ROOT = Path(__file__).resolve().parents[1]
POLICIES = ("fifo", "prefix", "optimal", "robust", "edf_prefix")
ERRORS = ("ok", "argument", "backend_unavailable", "backend_protocol",
          "cancelled", "context_limit", "backend_timeout", "memory")


class BackendError(Exception):
    pass


def check(code):
    if code:
        raise BackendError(ERRORS[code] if 0 < code < len(ERRORS) else "backend_error")


class Endpoint(c.Structure):
    _fields_ = [("port", U), ("timeout", U), ("poll", Poll), ("user", c.c_void_p)]


class Props(c.Structure):
    _fields_ = [("context", U), ("slots", U)]


class Usage(c.Structure):
    _fields_ = [("fresh", c.c_int)] + [(s, U) for s in ("predicted", "stop", "prefill_ms", "decode_ms")]


class Tokens(c.Structure):
    _fields_ = [("tokens", c.POINTER(c.c_int))] + [(s, U) for s in ("length", "output", "due_ms", "weight")]


class Pending(c.Structure):
    _fields_ = [("job", Tokens), ("age", U)]


class Profile(c.Structure):
    _fields_ = [(s, U) for s in ("prefill_tps", "decode_tps", "overhead_ms", "reuse_pct")]

    def snapshot(self):
        return {k: getattr(self, k) for k, _ in self._fields_}


class Choice(c.Structure):
    _fields_ = [(s, U) for s in ("index", "prefix", "window", "forced")]


def load():
    path = ROOT / ("k8live.dll" if os.name == "nt" else "libk8live.so")
    # Python 3.8+ excludes PATH from default DLL dependency lookup.
    directory = None
    if os.name == "nt" and not (ROOT / "libcurl.dll").exists() and os.environ.get("VCPKG_ROOT"):
        directory = os.add_dll_directory(str(Path(os.environ["VCPKG_ROOT"]) / "installed/x64-windows/bin"))
    try:
        lib = c.CDLL(str(path))
    finally:
        if directory:
            directory.close()
    ptr = c.POINTER
    signatures = {
        "k8_live_abi": (U, []), "k8_live_init": (c.c_int, []), "k8_live_shutdown": (None, []),
        "k8_properties": (c.c_int, [ptr(Endpoint), ptr(Props)]),
        "k8_prepare": (c.c_int, [ptr(Endpoint), c.c_char_p, ptr(c.c_int), U, ptr(U)]),
        "k8_generate": (c.c_int, [ptr(Endpoint), ptr(Tokens), U, U, U, Emit, ptr(Usage)]),
        "k8_choose": (c.c_int, [ptr(Pending), U, ptr(Tokens), ptr(Profile), U, U, c.c_int, ptr(Choice)]),
        "k8_observe": (None, [ptr(Profile), U, U, ptr(Usage)]),
    }
    for name, (result, args) in signatures.items():
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    if lib.k8_live_abi() != 1:
        raise BackendError("wrong_abi")
    return lib


class Backend:
    def __init__(self, port, timeout=300000):
        self.lib = load()
        self.port, self.timeout = port, timeout
        self.props = Props()
        check(self.lib.k8_live_init())
        try:
            check(self.lib.k8_properties(Endpoint(port, 5000, Poll(), None), self.props))
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.lib:
            self.lib.k8_live_shutdown()
            self.lib = None

    def endpoint(self, job):
        return Endpoint(self.port, self.timeout, Poll(lambda _: int(job.cancel.is_set())), None)

    def prepare(self, job):
        cap = self.props.context
        if job.output + 1 >= cap:
            raise BackendError("context_limit")
        ids, n = (c.c_int * cap)(), U()
        body = json.dumps(job.messages, ensure_ascii=False).encode()
        check(self.lib.k8_prepare(self.endpoint(job), body, ids, cap, c.byref(n)))
        if n.value + job.output >= cap:
            raise BackendError("context_limit")
        return Tokens(ids, n.value, job.output, 0, job.weight)

    def choose(self, jobs, slot, now, max_wait, policy):
        items = (Pending * len(jobs))()
        for item, job in zip(items, jobs):
            item.job = job.tokens
            item.age = min(4294967295, max(0, now - job.created))
            item.job.due_ms = max(1, job.due - item.age) if job.due else 0
        result = Choice()
        check(self.lib.k8_choose(items, len(jobs), slot.previous, slot.profile,
                                 self.props.context, max_wait, POLICIES.index(policy), result))
        return result

    def generate(self, job, slot, sink):
        usage, errors = Usage(), []

        @Emit
        def emit(_, data, length):
            try:
                if job.cancel.is_set():
                    return 1
                sink(c.string_at(data, length).decode("utf-8"))
                return 0
            except Exception as exc:
                errors.append(exc)
                return 1

        rc = self.lib.k8_generate(self.endpoint(job), job.tokens, slot.index,
                                  job.temperature, job.seed, emit, c.byref(usage))
        if errors:
            raise BackendError("stream_data")
        check(rc)
        return usage
