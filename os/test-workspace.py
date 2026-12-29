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

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"sources.txt"
    doc.write_text("".join(f"match source {i:02} " + "x"*480 + "\n" for i in range(19)), encoding="utf-8")
    home("work", "ingest", doc, "src")
    home("work", stdin=b"note n match unrelated\npin p match memory\ntask t match pending\ntask d match finished\ndone d\n")
    state = root/"work/state"
    original = state.read_bytes()
    for offset, count, nxt in [(0,8,"8"), (8,8,"16"), (16,3,"end"), (19,0,"end"), (128,0,"end")]:
        out = home("work", stdin=f"browse sources {offset} match\n".encode())
        rows = [r for r in out.splitlines() if r.startswith("R ")]
        assert len(rows)==count
        assert all(r.startswith(f"R src_{i+1} match source {i:02} ") and r.endswith("x"*480)
                   for i,r in enumerate(rows,offset))
        assert f"PAGE offset={offset} shown={count} total=19 next={nxt}" in out
        assert "unrelated" not in out
    out = home("work", stdin=b"browse todo 0 match\nbrowse done 0 match\nbrowse pins 0\nbrowse notes 0\nbrowse all 0 no-match\n")
    assert "T t match pending\nPAGE offset=0 shown=1 total=1 next=end" in out
    assert "D d match finished\nPAGE offset=0 shown=1 total=1 next=end" in out
    assert "P p match memory" in out and "N n match unrelated" in out
    assert "PAGE offset=0 shown=0 total=0 next=end" in out
    out = home("work", stdin=b"browse source 0\nbrowse all -1\nbrowse all 129\nbrowse all 999999999999999999999\nbrowse all 0x\nbrowse all\n")
    assert out.count("ERR browse")==6 and state.read_bytes()==original
print("Bounded source and task paging OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"sources.txt"
    doc.write_text("Site PC17 is Bonn.\nDevice owner is Ada.\nNot selected.\n", encoding="utf-8")
    home("work", "ingest", doc, "guide")
    home("work", stdin=b"note n Private note\n")
    state = root/"work/state"
    original = state.read_bytes()
    out = home("work", stdin=b"based guide_2,guide_1 Where?\n")
    assert "SOURCE [guide_2] Device owner is Ada.\nSOURCE [guide_1] Site PC17 is Bonn.\nERR no model" in out
    assert "Not selected" not in out and "Private note" not in out
    out = home("work", stdin=b"based guide_1,guide_2,guide_3 Where?\n")
    assert "SOURCE [guide_1] Site PC17 is Bonn.\nSOURCE [guide_2] Device owner is Ada.\nSOURCE [guide_3] Not selected.\nERR no model" in out
    for keys in ("guide_1,guide_1", "guide_1,missing", "guide_1,n", "guide_1,",
                 ",guide_1", "guide_1,,guide_2", "guide_1,guide_2,guide_3,n"):
        out = home("work", stdin=f"based {keys} Where?\n".encode())
        assert "ERR " in out and "SOURCE [" not in out, out
    assert state.read_bytes()==original
print("Explicit bounded multi-source selection and atomic validation OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"source.txt"
    doc.write_text("Original source\n")
    home("work", "ingest", doc, "src")
    home("work", stdin=b"note draft Local fact\npin existing Old pin\ntask todo Follow up\ndone todo\nsnapshot\n")
    out = home("work", stdin=b"rename draft fact\nrename todo finished\npromote fact\nunpin existing\nbrowse all 0\n")
    assert out.count("OK saved")==4 and "P fact Local fact" in out
    assert "N existing Old pin" in out and "D finished Follow up" in out
    assert "R src_1 Original source" in out and "PAGE offset=0 shown=4 total=4 next=end" in out
    state = root/"work/state"
    original = state.read_bytes()
    out = home("work", stdin=b"rename fact existing\nrename fact fact\nrename fact bad key\nrename fact ../bad\nrename src_1 changed\nrename missing x\npromote finished\nunpin src_1\npromote fact\nunpin existing\n")
    assert out.count("ERR")==10 and state.read_bytes()==original
    assert "P fact Local fact" in home("work", stdin=b"get fact\n")
    assert "(empty)" in home("work", stdin=b"get draft\n")
    target = root/"organized.k8"
    home("work", "export", target)
    home("copy", "import", target)
    assert "P fact Local fact" in home("copy",stdin=b"get fact\n")
    assert "D finished Follow up" in home("copy",stdin=b"get finished\n")
    out = home("work", stdin=b"restore\nget draft\nget todo\nget existing\n")
    assert "N draft Local fact" in out and "D todo Follow up" in out and "P existing Old pin" in out
print("Operator organization preserves contents, type, provenance, snapshot and transfer OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    old, new, bad = (root/name for name in ("old.txt", "new.txt", "bad.txt"))
    old.write_text("Old one\n\nOld three\n")
    new.write_text("\nNew two\n")
    bad.write_text("Valid first\n" + "x"*513 + "\n")
    home("work", "ingest", old, "guide")
    home("work", "ingest", old, "guide_1")
    home("work", stdin=b"note guide_4 Personal note\nsnapshot\n")
    state = root/"work/state"
    previous = state.read_bytes()
    home("work", "ingest", new, "guide", status=2)
    home("work", "replace-source", new, "missing", status=2)
    home("work", "replace-source", bad, "guide", status=2)
    new.write_text("New one\n\n\nCollision\n")
    home("work", "replace-source", new, "guide", status=2)
    new.write_text("\n\n")
    home("work", "replace-source", new, "guide", status=2)
    assert state.read_bytes()==previous
    new.write_text("\nNew two\n")
    out = home("work", "replace-source", new, "guide")
    assert "Replaced 2 source lines with 1" in out
    out = home("work", stdin=b"browse all 0\nbased guide_2 Where?\nbased guide_1 Where?\n")
    assert "R guide_2 New two" in out and "SOURCE [guide_2] New two" in out
    assert "R guide_1_1 Old one" in out and "R guide_1_3 Old three" in out
    assert "N guide_4 Personal note" in out and "ERR missing source" in out
    assert "R guide_1 Old one" not in out and "R guide_3 Old three" not in out
    home("work", stdin=b"restore\n")
    assert state.read_bytes()==previous
print("Atomic source document refresh without mixing groups OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    target = root/"recovered.k8"
    for op in ("export","recover"):
        home("absent",op,target,status=2)
        assert not (root/"absent").exists() and not target.exists()
    home("desk",stdin=b"note original keep\nsnapshot\nupdate original changed\n")
    state, snap = root/"desk/state", root/"desk/snapshot"
    state.write_bytes(b"broken\n")
    original=snap.read_bytes()
    home("desk",status=2)
    home("desk","export",target,status=2)
    fd = os.open(root/"desk",os.O_DIRECTORY|os.O_RDONLY)
    fcntl.flock(fd,fcntl.LOCK_EX)
    home("desk","recover",target,status=2)
    os.close(fd)
    assert not target.exists()
    home("desk","recover",target)
    assert target.read_bytes()==original and target.stat().st_mode & 0o777==0o600
    home("desk","recover",target,status=2)
    home("copy","import",target)
    assert "N original keep" in home("copy",stdin=b"list\n")
    assert state.read_bytes()==b"broken\n" and snap.read_bytes()==original
    snap.write_bytes(original[:-1])
    home("desk","recover",root/"torn.k8",status=2)
    assert not (root/"torn.k8").exists()
    snap.unlink()
    snap.symlink_to(target)
    home("desk","recover",root/"linked.k8",status=2)
    assert not (root/"linked.k8").exists()
print("Read-only snapshot rescue after corrupt state, lock and non-overwrite checks OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"handbook.txt"
    doc.write_text("Site state for PC17 is Bonn.\nPC170 site B.\nPC17 site A.\n"
                   "PC17 site C.\nGröße 42.\nPC17 state for site at PC17.\n"
                   + "other topic\n"*12, encoding="utf-8")
    home("desk","ingest",doc,"src")
    home("desk",stdin=b"pin hidden pc17 site token\nnote private pc17 site\n")
    state=root/"desk/state"
    original=state.read_bytes()
    out=home("desk",stdin=b"recall SITE pc17 Pc17\n")
    assert out.splitlines()[1:]==[
        "MATCH [src_3] PC17 site A.", "MATCH [src_4] PC17 site C.",
        "MATCH [src_6] PC17 state for site at PC17.", "MATCH [src_1] Site state for PC17 is Bonn.",
        "MATCHES shown=4 total=4"], out
    out=home("desk",stdin=b"research pc17 site | Where?\n")
    assert "ERR 4 matching sources" in out and "SOURCE [" not in out and "ERR no model" not in out
    out=home("desk",stdin=b"research pc17 bonn | Where?\n")
    assert out.splitlines()[1:]==["SOURCE [src_1] Site state for PC17 is Bonn.","ERR no model"],out
    out=home("desk",stdin=b"recall PC1\nresearch token | Where?\nresearch pc17 missing | What?\n")
    assert out.splitlines()[1:]==["UNKNOWN"]*3
    out=home("desk",stdin="recall Größe\nrecall größe\nrecall other\n".encode())
    assert out.count("MATCH [src_5]")==2 and "MATCHES shown=8 total=12" in out
    out=home("desk",stdin=b"recall !\nresearch | where\nresearch pc17 |  \nresearch missing\n"
                          b"recall a b c d e f g h i\nrecall "+b"x"*513+b"\n")
    assert out.count("ERR ")==6 and "MATCH [" not in out and state.read_bytes()==original
    doc.write_bytes(b"PC17 moved to Berlin.\n")
    home("desk","replace-source",doc,"src")
    out=home("desk",stdin=b"recall pc17\nrecall bonn\n")
    assert "MATCH [src_1] PC17 moved to Berlin." in out and "Bonn" not in out and "UNKNOWN" in out
print("Bounded source recall, stable ranking, ambiguity, abstention and refresh OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"scope.txt"
    for prefix, content in (("desk", "Site Bonn\nSite Paris\n"), ("desk_1", "Site Berlin\n"), ("desk2", "Site London\n")):
        doc.write_text(content)
        home("work", "ingest", doc, prefix)
    home("work", stdin=b"note desk_9 Site private\n")
    state = root/"work/state"
    original = state.read_bytes()
    out = home("work", stdin=b"recall site\n")
    assert "MATCHES shown=4 total=4" in out
    out = home("work", stdin=b"recall-source desk site\nresearch-source desk site | Where?\n")
    assert "MATCH [desk_1] Site Bonn" in out and "MATCH [desk_2] Site Paris" in out
    assert "MATCHES shown=2 total=2" in out and "SOURCE [desk_1] Site Bonn" in out
    assert "SOURCE [desk_2] Site Paris" in out and "ERR no model" in out
    assert not any(x in out for x in ("Berlin", "London", "private"))
    out = home("work", stdin=b"recall-source desk_1 site\n")
    assert "MATCH [desk_1_1] Site Berlin" in out and "MATCHES shown=1 total=1" in out
    out = home("work", stdin=b"recall-source missing site\nresearch-source desk Berlin | Where?\nrecall-source ../bad site\nrecall-source desk\n")
    assert out.count("UNKNOWN")==2 and out.count("ERR source scope")==2 and "SOURCE [" not in out
    assert state.read_bytes()==original
print("Document scoped lexical retrieval isolates nested/unrelated prefixes OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    state = root/"work/state"
    home("work", stdin=b"task t1 Review\ntask t2 Test\nnote n Private\ntask t3 Leave open\nsnapshot\n")
    original = state.read_bytes()
    for bad in (b"t1,missing", b"t1,n", b"t1,t1", b"t1,", b",t1", b"t1, t2",
                b"t1,t2,t3,t4,t5,t6,t7,t8,t9"):
        out = home("work", stdin=b"done-many " + bad + b"\n")
        assert "ERR command or storage" in out and state.read_bytes()==original
    out = home("work", stdin=b"done-many t1,t2\nget t1\nget t2\nget t3\nget n\n")
    assert out.count("OK saved")==1 and "D t1 Review" in out and "D t2 Test" in out
    assert "T t3 Leave open" in out and "N n Private" in out
    finished = state.read_bytes()
    backup = root/"tasks.k8"
    home("work", "export", backup)
    home("copy", "import", backup)
    assert (root/"copy/state").read_bytes()==finished
    out = home("work", stdin=b"open-many t2,t1\nget t1\nget t2\n")
    assert "T t1 Review" in out and "T t2 Test" in out
    assert state.read_bytes()==original
    home("work", stdin=b"done-many t1,t2\nrestore\n")
    assert state.read_bytes()==original
    # Exercise exact batch limit with nine valid keys, not a missing-key error.
    home("limit", stdin=b"".join(f"task k{i} Task {i}\n".encode() for i in range(9)))
    state = root/"limit/state"
    original = state.read_bytes()
    out = home("limit", stdin=b"done-many k0,k1,k2,k3,k4,k5,k6,k7,k8\n")
    assert "ERR command or storage" in out and state.read_bytes()==original
    out = home("limit", stdin=b"done-many k0,k1,k2,k3,k4,k5,k6,k7\nbrowse done 0\n")
    assert "PAGE offset=0 shown=8 total=8 next=end" in out
print("Atomic bounded task batch completion and reopening OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"catalog.txt"
    doc.write_text("First secret\n\nThird secret\n")
    for prefix in ("z", "guide_1", "guide", "h", "g", "f", "e", "d", "c", "b"):
        home("catalog", "ingest", doc, prefix)
    home("catalog",stdin=b"note guide_99 Private note\n")
    state=root/"catalog/state"
    original=state.read_bytes()
    out=home("catalog",stdin=b"documents 0\ndocuments 8\ndocuments 128\n")
    assert [line.split()[1] for line in out.splitlines() if line.startswith("DOCUMENT ")]==["[b]", "[c]", "[d]", "[e]", "[f]", "[g]", "[guide]", "[guide_1]", "[h]", "[z]"]
    assert "DOCUMENT [b] lines=2 first=1 last=3" in out
    assert "DOCUMENT [guide] lines=2 first=1 last=3" in out
    assert "DOCUMENT [guide_1] lines=2 first=1 last=3" in out
    assert "DOCUMENTS offset=0 shown=8 total=10 ungrouped=0 next=8" in out
    assert "DOCUMENTS offset=8 shown=2 total=10 ungrouped=0 next=end" in out
    assert "DOCUMENTS offset=128 shown=0 total=10 ungrouped=0 next=end" in out
    assert "secret" not in out and "Private" not in out and state.read_bytes()==original
    out=home("catalog",stdin=b"documents\ndocuments -1\ndocuments 129\ndocuments 0x\ndocuments 0 extra\n")
    assert out.count("ERR documents OFFSET")==5
    backup=root/"legacy.k8"
    backup.write_text("K8HOME1\nR legacy Legacy source\nR p_01 Noncanonical\nR p_65537 Overlimit\nR p_65536 Valid\nEND\n")
    home("legacy", "import", backup)
    out=home("legacy",stdin=b"documents 0\n")
    assert "DOCUMENT [p] lines=1 first=65536 last=65536" in out
    assert "DOCUMENTS offset=0 shown=1 total=1 ungrouped=3 next=end" in out
print("Bounded document catalog, exact groups, metadata only, legacy counts OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"sources.txt"
    doc.write_text("Old one\n\nOld three\n")
    home("work", "ingest", doc, "guide")
    home("work", "ingest", doc, "guide_1")
    home("work", "ingest", doc, "occupied")
    home("work", stdin=b"note conflict_1 Personal note\nnote guide_2 Other note\nsnapshot\n")
    state = root/"work/state"
    previous = state.read_bytes()
    for arg in ("guide occupied", "guide conflict", "missing new", "guide guide", "guide ../bad",
                "guide " + "x"*25, "guide a b", "guide", "guide  new"):
        assert "ERR" in home("work", stdin=f"rename-source {arg}\n".encode())
        assert state.read_bytes() == previous
    out = home("work", stdin=b"rename-source guide manual\ndocuments 0\nrecall-source manual old\nrecall-source guide old\nbrowse all 0\n")
    assert "OK saved" in out
    assert "DOCUMENT [manual] lines=2 first=1 last=3" in out
    assert "DOCUMENT [guide]" not in out
    assert "MATCH [manual_1] Old one" in out and "MATCH [manual_3] Old three" in out
    assert "UNKNOWN" in out
    assert "R guide_1_1 Old one" in out and "N guide_2 Other note" in out
    assert "R occupied_1 Old one" in out and "N conflict_1 Personal note" in out
    target = root/"renamed.k8"
    home("work", "export", target)
    home("copy", "import", target)
    assert "R manual_3 Old three" in home("copy", stdin=b"get manual_3\n")
    home("work", stdin=b"restore\n")
    assert state.read_bytes() == previous
print("Atomic document prefix rename preserves rows, neighbors, snapshot and transfer OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"sources.txt"
    doc.write_text("Old one\n\nOld three\n")
    home("work", "ingest", doc, "guide")
    home("work", "ingest", doc, "guide_1")
    home("work", stdin=b"note guide_2 Other note\nsnapshot\n")
    state = root/"work/state"
    previous = state.read_bytes()
    for arg in ("missing", "../bad", "guide extra", "x"*25, ""):
        assert "ERR" in home("work", stdin=f"remove-source {arg}\n".encode())
        assert state.read_bytes() == previous
    out = home("work", stdin=b"remove-source guide\ndocuments 0\nrecall-source guide old\nbrowse all 0\n")
    assert "OK saved" in out
    assert "DOCUMENT [guide]" not in out and "DOCUMENT [guide_1] lines=2" in out
    assert "UNKNOWN" in out and "R guide_1_1 Old one" in out and "N guide_2 Other note" in out
    assert "R guide_1 Old one" not in out and "R guide_3 Old three" not in out
    remaining = state.read_bytes()
    assert "ERR" in home("work", stdin=b"remove-source guide\n")
    assert state.read_bytes() == remaining
    backup = root/"remaining.k8"
    home("work", "export", backup)
    home("copy", "import", backup)
    assert (root/"copy/state").read_bytes() == remaining
    home("work", stdin=b"restore\n")
    assert state.read_bytes() == previous
print("Atomic document removal preserves neighbors, snapshot and transfer OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/"source.txt"
    doc.write_bytes("first\r\n\nGröße 42".encode())
    home("work", "ingest", doc, "guide")
    state = root/"work/state"
    assert state.read_bytes() == "K8HOME1\nR guide_1 first\nR guide_3 Größe 42\nEND\n".encode()
    original = state.read_bytes()
    for payload in (b"valid\ninvalid\r", b"valid\ninvalid\0", b"valid\n\xc3",
                    b"valid\n"+b"x"*513, b"\n"*65536+b"x"):
        doc.write_bytes(payload)
        home("work", "replace-source", doc, "guide", status=2)
        assert state.read_bytes() == original
    doc.write_bytes(b"\n"+b"x"*512)
    home("work", "replace-source", doc, "guide")
    assert state.read_bytes() == b"K8HOME1\nR guide_2 "+b"x"*512+b"\nEND\n"
    doc.write_bytes(b"one")
    home("work", "ingest", doc, "single")
    assert "R single_1 one" in home("work", stdin=b"get single_1\n")
print("Document final line import, strict bounds and atomic replacement OK")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    doc = root/'windows.txt'
    doc.write_bytes(b'\xef\xbb\xbfSite Bonn\r\n\r\nlast')
    home('book','ingest',doc,'manual')
    assert 'R manual_1 Site Bonn\n' in (root/'book/state').read_text()
    assert 'R manual_3 last\n' in (root/'book/state').read_text()
    doc.write_bytes(b'\xef\xbb\xbf'+b'x'*512+b'\r\n')
    home('book','replace-source',doc,'manual')
    assert 'R manual_1 '+ 'x'*512+'\n' in (root/'book/state').read_text()
    state=root/'book/state'
    saved=state.read_bytes()
    for payload in (b'\xef\xbb\xbf', b'\xef\xbb\xbf\r\n', b'\xef\xbb\xbf'+b'x'*513, b'\xef\xbb\xbf\x00'):
        doc.write_bytes(payload)
        home('book','replace-source',doc,'manual',status=2)
        assert state.read_bytes()==saved
    doc.write_bytes(b'\xef\xbb\xbf\r\nSite Berlin')
    home('book','replace-source',doc,'manual')
    assert 'R manual_2 Site Berlin\n' in (root/'book/state').read_text()
print('UTF-8 BOM document import and atomic replacement OK')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    backup = root/'unordered.k8'
    backup.write_text("K8HOME1\n" + "".join(f"R guide_{i} Row {i}\n" for i in (12,2,7,5,11,3,10,1,6,9,8)) +
                      "R guide_1_1 Nested secret\nR guide_04 Legacy secret\nN guide_4 Private secret\nEND\n")
    home('book','import',backup)
    state=root/'book/state'
    saved=state.read_bytes()
    out=home('book',stdin=b'document guide 0\ndocument guide 8\ndocument guide 128\ndocument missing 0\n')
    assert [line for line in out.splitlines() if line.startswith('SOURCE ')] == [
        f'SOURCE [guide_{i}] Row {i}' for i in (1,2,3,5,6,7,8,9,10,11,12)]
    assert 'DOCUMENT PAGE [guide] offset=0 shown=8 total=11 next=8' in out
    assert 'DOCUMENT PAGE [guide] offset=8 shown=3 total=11 next=end' in out
    assert 'DOCUMENT PAGE [guide] offset=128 shown=0 total=11 next=end' in out
    assert 'DOCUMENT PAGE [missing] offset=0 shown=0 total=0 next=end' in out
    assert 'secret' not in out
    out=home('book',stdin=b'document guide\ndocument guide -1\ndocument guide 129\ndocument guide 0 extra\ndocument ../bad 0\n')
    assert out.count('ERR document PREFIX OFFSET')==5 and state.read_bytes()==saved
print('Bounded exact document reading in numeric source-row order OK')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    backup = root/'search.k8'
    # Deliberately unordered records, rank ties, more than two pages, exact scope.
    rows = [(f'guide_{i}', f'Site nearby PC17 row {i}' if i % 2 else f'Site PC17 row {i}')
            for i in range(19, 0, -1)]
    other = [('guide_1_1', 'Site PC17 nested'), ('manual_1', 'Site PC17 manual'),
             ('guide_04', 'Site PC17 legacy')]
    backup.write_text("K8HOME1\n" + "".join(f'R {key} {value}\n' for key,value in rows+other) +
                      "N guide_20 Site PC17 private\nEND\n")
    home('book','import',backup)
    state=root/'book/state'
    saved=state.read_bytes()
    expected = sorted(rows, key=lambda x: (3 if 'nearby' in x[1] else 2, x[0]))
    out=home('book',stdin=b'recall-source-page guide 0 SITE pc17\nrecall-source-page guide 8 SITE pc17\n'
                           b'recall-source-page guide 16 SITE pc17\nrecall-source-page guide 19 SITE pc17\n'
                           b'recall-source-page guide 128 SITE pc17\nrecall-source-page missing 0 SITE pc17\n')
    assert [line for line in out.splitlines() if line.startswith('MATCH ' ) and not line.startswith('MATCH PAGE ')] == [
        f'MATCH [{key}] {value}' for key,value in expected], out
    assert [line for line in out.splitlines() if line.startswith('MATCH PAGE ')] == [
        'MATCH PAGE offset=0 shown=8 total=19 next=8',
        'MATCH PAGE offset=8 shown=8 total=19 next=16',
        'MATCH PAGE offset=16 shown=3 total=19 next=end',
        'MATCH PAGE offset=19 shown=0 total=19 next=end',
        'MATCH PAGE offset=128 shown=0 total=19 next=end',
        'MATCH PAGE offset=0 shown=0 total=0 next=end'], out
    assert not any(word in out for word in ('nested','manual','legacy','private'))
    out=home('book',stdin=b'recall-page 0 site pc17\nrecall-page 8 site pc17\nrecall-page 16 site pc17\n')
    all_expected=sorted(rows+other, key=lambda x:(3 if 'nearby' in x[1] else 2,x[0]))
    assert [line for line in out.splitlines() if line.startswith('MATCH [')] == [
        f'MATCH [{key}] {value}' for key,value in all_expected],out
    assert 'MATCH PAGE offset=16 shown=6 total=22 next=end' in out and 'private' not in out
    out=home('book',stdin=b'recall-source guide site pc17\nresearch-source guide site pc17 | Where?\n')
    assert [line for line in out.splitlines() if line.startswith('MATCH [')]==[
        f'MATCH [{key}] {value}' for key,value in expected[:8]]
    assert 'MATCHES shown=8 total=19' in out and 'ERR 19 matching sources' in out
    out=home('book',stdin=b'recall-page\nrecall-page -1 site\nrecall-page 129 site\nrecall-page 0x site\n'
                          b'recall-page 0\nrecall-page 0 !\nrecall-source-page ../bad 0 site\n'
                          b'recall-source-page guide 9999999999999999999999999 site\n')
    assert out.count('ERR ')==8 and 'MATCH [' not in out and state.read_bytes()==saved
    # Maximum 128 matches: the final insertion must not overrun bounded arrays.
    full=root/'full.k8'
    full.write_text("K8HOME1\n"+"".join(f'R source_{i:03d} Site PC17\n' for i in range(127,-1,-1))+"END\n")
    home('full','import',full)
    out=home('full',stdin=b'recall-page 120 site pc17\nrecall-page 128 site pc17\n')
    assert 'MATCH PAGE offset=120 shown=8 total=128 next=end' in out
    assert [line for line in out.splitlines() if line.startswith('MATCH [')]==[
        f'MATCH [source_{i:03d}] Site PC17' for i in range(120,128)]
print('Bounded global and scoped search pagination, stable ranking, full capacity and no mutations OK')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    backup = root/'neighbors.k8'
    backup.write_text("K8HOME1\nR guide_5 Five\nR guide_1 One\nR guide_3 Match\n"
                      "R guide_2_1 Nested secret\nR guide_04 Legacy secret\n"
                      "N guide_2 Private secret\nR guide_10 Far\n"
                      "R end_65536 End\nR end_65534 Near\nEND\n")
    home('book','import',backup)
    state=root/'book/state'
    saved=state.read_bytes()
    out=home('book',stdin=b'document-around guide_3 2\ndocument-around guide_1 0\n'
                          b'document-around end_65536 3\n')
    assert [line for line in out.splitlines() if line.startswith('SOURCE ')] == [
        'SOURCE [guide_1] One','SOURCE [guide_3] Match','SOURCE [guide_5] Five',
        'SOURCE [guide_1] One','SOURCE [end_65534] Near','SOURCE [end_65536] End'],out
    assert 'DOCUMENT AROUND [guide_3] first=1 last=5 shown=3' in out
    assert 'DOCUMENT AROUND [guide_1] first=1 last=1 shown=1' in out
    assert 'DOCUMENT AROUND [end_65536] first=65533 last=65536 shown=2' in out
    assert 'secret' not in out and 'Far' not in out
    out=home('book',stdin=b'document-around guide_3 -1\ndocument-around guide_3 4\n'
                          b'document-around guide_3 1 extra\ndocument-around guide_3\n'
                          b'document-around guide_4 1\ndocument-around guide_2 1\n'
                          b'document-around guide_04 1\ndocument-around guide_3 999999999999999999999999\n'
                          b'document-around ../bad 1\n')
    assert out.count('ERR document-around')==9 and 'SOURCE [' not in out
    assert state.read_bytes()==saved
print('Bounded source-line neighborhoods, sparse and edge rows, exact group isolation OK')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    assert 'PROGRESS total=0 open=0 done=0 percent=n/a' in home('book',stdin=b'progress\n')
    backup=root/'tasks.k8'
    backup.write_text("K8HOME1\n"+"".join(
        f"{'D' if i%3==0 else 'T'} job_{i} PC17 row {i}\n" for i in range(125))+
        "N note PC17 private\nP pin PC17 private\nR guide_1 PC17 source\nEND\n")
    home('book','import',backup)
    state=root/'book/state'
    saved=state.read_bytes()
    out=home('book',stdin=b'progress\nprogress PC17\nprogress pc17\nprogress job_12\nbrowse tasks 120 PC17\nbrowse tasks 125 PC17\n')
    assert out.count('PROGRESS total=125 open=83 done=42 percent=33')==2,out
    assert 'PROGRESS total=0 open=0 done=0 percent=n/a' in out
    assert 'PROGRESS total=6 open=3 done=3 percent=50' in out
    assert 'PAGE offset=120 shown=5 total=125 next=end' in out
    assert 'PAGE offset=125 shown=0 total=125 next=end' in out
    assert 'private' not in out and 'source' not in out and state.read_bytes()==saved
    out=home('book',stdin=b'snapshot\ndone-many job_1,job_2\nprogress\nopen job_0\nprogress\nrestore\nprogress\n')
    assert 'PROGRESS total=125 open=81 done=44 percent=35' in out
    assert 'PROGRESS total=125 open=82 done=43 percent=34' in out
    assert out.endswith('PROGRESS total=125 open=83 done=42 percent=33\n') and state.read_bytes()==saved
print('Full capacity task progress, literal filtering, paging and restored lifecycle OK')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    assert 'CAPACITY used=0 limit=128 free=128 notes=0 pins=0 open=0 done=0 source_lines=0' in home('book',stdin=b'capacity\n')
    doc=root/'guide.txt'
    doc.write_text('Source one\n\nSource three\n')
    home('book','ingest',doc,'src')
    home('book',stdin=b'note private confidential\npin pinned confidential\ntask todo confidential\ntask completed confidential\ndone completed\nsnapshot\n')
    state=root/'book/state'
    saved=state.read_bytes()
    full='CAPACITY used=6 limit=128 free=122 notes=1 pins=1 open=1 done=1 source_lines=2'
    out=home('book',stdin=b'capacity\ncapacity unexpected\n')
    assert full in out and 'ERR command or storage' in out and 'confidential' not in out
    assert state.read_bytes()==saved
    out=home('book',stdin=b'promote private\nopen completed\nremove-source src\ncapacity\nrestore\ncapacity\n')
    assert 'CAPACITY used=4 limit=128 free=124 notes=0 pins=2 open=2 done=0 source_lines=0' in out
    assert out.endswith(full+'\n') and state.read_bytes()==saved
    backup=root/'full.k8'
    backup.write_text('K8HOME1\n'+''.join(f'R legacy{i} text\n' for i in range(128))+'END\n')
    home('full','import',backup)
    out=home('full',stdin=b'capacity\nnote overflow refused\ncapacity\n')
    assert out.count('CAPACITY used=128 limit=128 free=0 notes=0 pins=0 open=0 done=0 source_lines=128')==2
    assert 'ERR command or storage' in out
print('Shared capacity, source-line accounting, lifecycle, full limit and privacy OK')


with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    doc=root/'guide.txt'
    doc.write_bytes(b'\xef\xbb\xbfFirst\r\n\r\nThird')
    home('missing','plan-ingest',doc,'guide',status=2)
    assert not (root/'missing').exists()
    home('book',stdin=b'note private confidential\nsnapshot\n')
    state=root/'book/state'
    snapshot=root/'book/snapshot'
    before=(state.read_bytes(),snapshot.read_bytes(),sorted(state.parent.iterdir()))
    out=home('book','plan-ingest',doc,'guide')
    assert out=='INGEST PLAN mode=new remove=0 add=2 used=3 limit=128 free=125\n'
    assert before==(state.read_bytes(),snapshot.read_bytes(),sorted(state.parent.iterdir()))
    home('book','plan-replace-source',doc,'guide',status=2)
    home('book','ingest',doc,'guide')
    saved=state.read_bytes()
    home('book','plan-ingest',doc,'guide',status=2)
    doc.write_text('Replacement\n')
    assert home('book','plan-replace-source',doc,'guide')=='INGEST PLAN mode=replace remove=2 add=1 used=2 limit=128 free=126\n'
    assert saved==state.read_bytes() and snapshot.read_bytes()==before[1]
    home('book','replace-source',doc,'guide')
    assert 'used=2/' in home('book',stdin=b'status\n')
    home('book',stdin=b'note other_1 conflict\n')
    saved=state.read_bytes()
    home('book','plan-ingest',doc,'other',status=2)
    doc.write_bytes(b'bad\0line')
    home('book','plan-replace-source',doc,'guide',status=2)
    assert state.read_bytes()==saved
    doc.write_text('x\n'*128)
    home('book','plan-ingest',doc,'full',status=2)
    assert state.read_bytes()==saved
    doc.write_text('x\n'*125)
    assert home('book','plan-ingest',doc,'full')=='INGEST PLAN mode=new remove=0 add=125 used=128 limit=128 free=0\n'
    assert state.read_bytes()==saved
print('Read-only exact ingest and replacement planning, capacity and conflicts OK')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    backup = root/'backup.k8'
    original = b'K8HOME1\nN n confidential\nP p hidden\nT t open\nD d done\nR doc_1 secret\nEND\n'
    backup.write_bytes(original)
    out = home('audit',backup)
    assert out == 'BACKUP used=5 limit=128 free=123 notes=1 pins=1 open=1 done=1 source_lines=1\n'
    assert list(root.iterdir()) == [backup] and backup.read_bytes()==original
    for bad in (original[:-1],original+b'extra\n',b'K8HOME1\nEND\n',b'K8HOME1\nN n first\nN n second\nEND\n',b'K8HOME1\nX x bad\nEND\n'):
        backup.write_bytes(bad)
        assert not home('audit',backup,status=2)
        assert backup.read_bytes()==bad and list(root.iterdir())==[backup]
    backup.write_bytes(original)
    (root/'link').symlink_to(backup)
    assert not home('audit',root/'link',status=2)
    assert not home('audit','backup.k8',status=2)
print('Read-only backup audit, strict parser and private metadata OK')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    backup = root/'backup.k8'
    original = b'K8HOME1\nN unchanged exact\nR new_1 confidential\nP change same text\nN text revised\nEND\n'
    backup.write_bytes(original)
    assert not home('missing','compare',backup,status=2)
    assert not (root/'missing').exists()
    home('book',stdin=b'note unchanged exact\nnote change same text\nnote text old\ntask gone Delete\nsnapshot\n')
    state=root/'book/state'
    snapshot=root/'book/snapshot'
    before=(state.read_bytes(),snapshot.read_bytes(),sorted(state.parent.iterdir()))
    assert home('book','compare',backup)=='BACKUP COMPARE current=4 backup=4 added=1 removed=1 changed=2 identical=1\n'
    assert before==(state.read_bytes(),snapshot.read_bytes(),sorted(state.parent.iterdir()))
    assert backup.read_bytes()==original
    home('copy','import',backup)
    assert home('copy','compare',backup)=='BACKUP COMPARE current=4 backup=4 added=0 removed=0 changed=0 identical=4\n'
    backup.write_bytes(original[:-1])
    assert not home('book','compare',backup,status=2)
    assert before==(state.read_bytes(),snapshot.read_bytes(),sorted(state.parent.iterdir()))
    backup.write_bytes(original)
    fd=os.open(state.parent,os.O_RDONLY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert not home('book','compare',backup,status=2)
    finally:
        os.close(fd)
print('Read-only backup comparison, type and text changes, privacy and no writes OK')

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    tasks=root/'tasks.txt'
    tasks.write_bytes(b'\xef\xbb\xbfverify Inspect logs\r\n\r\nreview Check patch')
    home('missing','plan-tasks',tasks,status=2)
    home('missing','ingest-tasks',tasks,status=2)
    assert not (root/'missing').exists()
    home('project',stdin=b'note private Keep me\nsnapshot\n')
    state=root/'project/state'
    snapshot=root/'project/snapshot'
    before=(state.read_bytes(),snapshot.read_bytes(),sorted(state.parent.iterdir()))
    assert home('project','plan-tasks',tasks)=='TASK PLAN add=2 used=3 limit=128 free=125\n'
    assert before==(state.read_bytes(),snapshot.read_bytes(),sorted(state.parent.iterdir()))
    assert home('project','ingest-tasks',tasks)=='Imported 2 open tasks\n'
    assert 'T verify Inspect logs | T review Check patch' in home('project',stdin=b'tasks\n')
    assert snapshot.read_bytes()==before[1]
    saved=state.read_bytes()
    for bad in (b'fresh First\nverify Duplicate\n',b'fresh First\nfresh Twice\n',
                b'fresh First\nmalformed',b'fresh First\nnext Bad\0text',b'fresh First\nprivate Existing note',
                b'fresh '+b'x'*513, b'fresh value\r', b'\n', b'x'*65537):
        tasks.write_bytes(bad)
        home('project','plan-tasks',tasks,status=2)
        home('project','ingest-tasks',tasks,status=2)
        assert state.read_bytes()==saved and snapshot.read_bytes()==before[1]
    tasks.write_text(''.join(f'x{i} task\n' for i in range(126)))
    home('project','ingest-tasks',tasks,status=2)
    assert state.read_bytes()==saved
    tasks.write_text(''.join(f'x{i} task\n' for i in range(125)))
    assert home('project','plan-tasks',tasks)=='TASK PLAN add=125 used=128 limit=128 free=0\n'
    home('project','ingest-tasks',tasks)
    assert 'used=128/128' in home('project',stdin=b'status\n')
print('Atomic task-list import and planning, capacity and conflicts OK')

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    target=root/'open.txt'
    home('missing','export-tasks',target,status=2)
    assert not target.exists() and not (root/'missing').exists()
    home('work',stdin='note private Nicht teilen\ntask check Größe prüfen\ntask done Already finished\ndone done\npin site Secret\ntask review Check patch\nsnapshot\n'.encode())
    state=root/'work/state'
    snapshot=root/'work/snapshot'
    before=(state.read_bytes(),snapshot.read_bytes())
    home('work','export-tasks',target)
    expected='check Größe prüfen\nreview Check patch\n'.encode()
    assert target.read_bytes()==expected and (target.stat().st_mode & 0o777)==0o600
    home('work','export-tasks',target,status=2)
    assert target.read_bytes()==expected
    link=root/'link'
    link.symlink_to(target)
    home('work','export-tasks',link,status=2)
    assert target.read_bytes()==expected and link.is_symlink()
    assert before==(state.read_bytes(),snapshot.read_bytes())
    home('copy')
    home('copy','ingest-tasks',target)
    assert 'T check Größe prüfen | T review Check patch' in home('copy',stdin=b'tasks\n')
    home('work',stdin=b'done-many check,review\n')
    empty=root/'empty.txt'
    home('work','export-tasks',empty,status=2)
    assert not empty.exists()
    home('full',stdin=''.join(f'task {i:032d} '+('x'*512)+'\n' for i in range(128)).encode())
    home('full','export-tasks',empty,status=2)
    assert not empty.exists()
print('Open-task export, privacy, import round trip and bounded no-overwrite OK')
