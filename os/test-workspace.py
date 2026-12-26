"""Process-level workspace checks. Use only a temporary directory."""
from pathlib import Path
import fcntl
import os
import subprocess as sp
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)

    def home(*args, stdin=b'', status=0):
        proc = sp.run([exe, *args], input=stdin, cwd=root, capture_output=True, timeout=10)
        assert proc.returncode == status, (args,proc)
        return proc.stdout.decode()

    home("../bad",status=2)
    home("work",stdin="note log Größe 42\ntask audit Check\nsnapshot\ndone audit\n".encode())
    assert "D audit Check" in home("work",stdin=b"tasks\n")
    assert "T audit Check" in home("work",stdin=b"restore\nfind Check\n")
    assert "(empty)" in home("other",stdin=b"list\n")
    out = home("work",stdin=b"note a x\0y\nnote b "+b"z"*3000+b"\ncalc 6 * 7\nstatus\n")
    assert out.count("ERR invalid input") == 2 and "42\n" in out and "used=2/" in out
    assert "ERR invalid input" in home("work",stdin=b"delete log")
    target = root/"export.k8"
    home("work","export",target)
    assert target.stat().st_mode & 0o777 == 0o600
    home("work","export",target,status=2)
    home("copy","import",target)
    home("copy","import",target,status=2)
    assert "Größe 42" in home("copy",stdin=b"get log\n")
    state = root/"work/state"
    original = state.read_bytes()
    for bad in (original[:-1],original+b"extra\n",b"K8HOME1\nN x 1\nN x 2\nEND\n"):
        state.write_bytes(bad)
        home("work",status=2)
        assert state.read_bytes()==bad
    state.write_bytes(original)
    fd = os.open(root/"work",os.O_DIRECTORY|os.O_RDONLY)
    fcntl.flock(fd,fcntl.LOCK_EX)
    home("work",status=2)
    os.close(fd)
    home("work")
    (root/"link").symlink_to(root/"work")
    home("link",status=2)
    entries = b"".join(f"note a{i} test\n".encode() for i in range(129))
    out = home("full",stdin=entries+b"status\n")
    assert out.count("OK saved") == 128 and "used=128/128" in out and "ERR" in out
print("Workspace process, lock, storage, quotas and transfer checks OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"test.txt"
    doc.write_bytes(b"first\r\n\nsite Bonn\n")
    home("book","ingest",doc,"manual")
    out = home("book",stdin=b"find Bonn\nbased manual_3 Where?\nbased none Where?\n")
    assert "SOURCE [manual_3] site Bonn" in out and "ERR missing source" in out
    doc.write_bytes(b"changed\n"+b"a"*513+b"\n")
    home("book","ingest",doc,"bad",status=2)
    assert "changed" not in home("book",stdin=b"list\n")
print("Atomic document import and source selection OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"source.txt"
    doc.write_bytes(b"Original source\n")
    home("work","ingest",doc,"src")
    home("work",stdin=b"note n old\npin p old\ntask t old\ndone t\nsnapshot\n")
    out = home("work",stdin="update n Grüße\nupdate p new pin\nupdate t new task\nlist\n".encode())
    assert out.count("OK saved") == 3 and "N n Grüße" in out and "P p new pin" in out
    assert "D t new task" in out and "R src_1 Original source" in out
    state = root/"work/state"
    original = state.read_bytes()
    out = home("work",stdin=b"update missing no\nupdate src_1 changed\nupdate n \nupdate n "+b"x"*513+b"\nupdate n a\x1bb\n")
    assert out.count("ERR") == 5 and state.read_bytes()==original
    assert "D t new task" in home("work",stdin=b"get t\n")
    target = root/"updated.k8"
    home("work","export",target)
    home("copy","import",target)
    assert "N n Grüße" in home("copy",stdin=b"get n\n")
    assert "D t old" in home("work",stdin=b"restore\nget t\n")
    assert "P p old" in home("work",stdin=b"get p\n")
print("Atomic operator edits preserve types, source records, persistence and snapshot OK")
