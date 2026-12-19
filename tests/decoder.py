"""Regression and measurement on the pinned stories260K GGUF."""
from pathlib import Path
import json
import statistics
import subprocess
import sys
import tempfile

lite = Path(sys.argv[1]).resolve()
model = Path('tiny.gguf')
prompt = 'Once upon a time'
expected = '432 383 286 261 376 298 315 421 395 317 426 338 401 396 267 337 410 408 419 292'
cases = [prompt, prompt, 'Once upon a train', prompt+' '+prompt, 'Hello']


def run(exe, args, prompts=cases, file=model, code=0):
    proc = subprocess.run([exe, file, '--ids', '--tokens', '20', *args, *prompts],
                          capture_output=True, timeout=60)
    if proc.returncode != code:
        raise AssertionError((proc.returncode, proc.stderr[-2000:]))
    if code:
        return
    stats = [json.loads(line) for line in proc.stderr.splitlines() if line.startswith(b'{"')]
    lines = [line.strip() for line in proc.stdout.decode().splitlines()]
    assert len(lines) == len(prompts)
    return lines, stats[0], stats[1:]


def verify(exe):
    baseline, info, stats = run(exe, [])
    assert baseline[0] == baseline[1] == expected
    assert stats[1]['reused'] == 4 and stats[2]['reused'] == 4
    cold, _, counts = run(exe, ['--cold'])
    assert cold == baseline and not any(s['reused'] for s in counts)
    draft, _, counts = run(exe, ['--draft', '4'])
    assert draft == baseline and counts[3]['proposed'] > counts[3]['accepted']
    assert run(exe, ['--tune'])[0] == baseline
    _, _, times = run(exe, ['--cold', '--threads', '1'], [prompt]*16)
    print(info, 'median_us', statistics.median(s['total_us'] for s in times[1:]))
    return baseline


base = verify(lite)
if len(sys.argv) > 2:
    assert base == verify(Path(sys.argv[2]).resolve())
for fmt, size in [('full', 163840), ('q8', 43520), ('q4', 82560), ('q4-raw', 23040)]:
    result, info, _ = run(lite, ['--kv', fmt])
    assert info['kv_bytes'] == size
    if fmt == 'q4':
        assert result == base
    if fmt != 'q4-raw':
        assert result[0] == expected
    print(fmt, size, 'identical sequences', sum(a == b for a,b in zip(base,result)), len(base))
# Exercise archive writes, ring wrap, invalidated prefix replay and draft rollback.
long = ' '.join([prompt]*18)
series = [long, long+' hello', ' '.join([prompt]*6), long, prompt]
cold, _, stats = run(lite, ['--kv', 'q4', '--cold'], series)
assert stats[0]['prompt'] > 64
for draft in ('0', '8'):
    warm, _, stats = run(lite, ['--kv', 'q4', '--draft', draft], series)
    assert warm == cold
    assert stats[2]['reused'] == 0
    if draft == '8':
        assert stats[0]['proposed'] > 0
run(lite, ['--ctx', '16'], code=3)
run(lite, ['--draft', '9'], code=1)
run(lite, ['--chat'], code=2)
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)/'test.gguf'
    raw = model.read_bytes()
    unicode_path = Path(tmp)/'größer 🌍.gguf'
    unicode_path.write_bytes(raw)
    text = 'Grüße aus Köln 🌍'
    direct = run(lite, [], [text], unicode_path)
    piped = subprocess.run([lite, unicode_path, '--ids', '--tokens', '20'],
                           input=(text+'\\n').encode(), capture_output=True, check=True, timeout=30)
    assert direct[0][0] == piped.stdout.decode().strip()
    assert direct[2][0]['prompt'] == json.loads(piped.stderr.splitlines()[-1])['prompt']
    for cut in (0, 20, 200, 4096, len(raw)//2):
        path.write_bytes(raw[:cut])
        run(lite, [], file=path, code=2)
    key = b'llama.context_length'
    start = raw.index(key) + len(key) + 4
    assert int.from_bytes(raw[start:start+4], 'little') == 128
    path.write_bytes(raw[:start]+(4096).to_bytes(4, 'little')+raw[start+4:])
    assert run(lite, ['--kv-mib', '1'], [prompt], path)[1]['kv'] == 3
    run(lite, ['--kv-mib', '1', '--kv', 'q8'], file=path, code=6)
    # Extend metadata only to stress the cache. No model quality inference here.
    if len(sys.argv)>2:
        stress = " ".join([prompt]*1010)
        _, memory, counts = run(lite, ["--kv-mib", "1"], [stress], path)
        assert counts[0]["prompt"]>4000 and memory["kv_bytes"]==1034880
        print("synthetic 4096-position cache", memory, counts[0])
    path.write_bytes(raw[:start]+(4608).to_bytes(4, 'little')+raw[start+4:])
    run(lite, ['--ctx', '4608', '--kv-mib', '1'], file=path, code=6)
    assert run(lite, ['--ctx', '4608', '--kv-mib', '1', '--kv', 'q4-raw'], [prompt], path)[1]['kv']==4
print('decoder regression passed', lite.stat().st_size, 'bytes')
