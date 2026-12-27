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
    # The five prompt tokens plus twenty output slots fit exactly. The
    # final prediction occupies history[context-1], not an extra KV row.
    for opts in ([], ['--draft', '8'], ['--tune']):
        exact, _, counts = run(exe, ['--ctx', '25', *opts], [prompt, prompt])
        assert exact == [expected, expected]
        assert counts[-1]['reused'] == 4
        run(exe, ['--ctx', '24', *opts], [prompt], code=3)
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
# Recover an exact boundary even when generation has advanced beyond the
# eight draft rows. Identical and extended inputs must still agree with cold.
anchor = ' '.join([prompt]*11)
branches = [anchor, anchor, anchor+' hello', prompt, anchor, anchor]
cold, _, _ = run(lite, ['--kv','q4','--cold'], branches)
for draft in ('0','8'):
    warm, info, stats = run(lite, ['--kv','q4','--draft',draft], branches)
    assert info['kv_bytes']==82560 and warm==cold
    assert stats[0]['prompt']==45 and stats[1]['reused']==44 and stats[5]['reused']==44, stats
    assert stats[2]['reused']>=44
    print('Q4 exact boundary reuse', draft, [x['reused'] for x in stats])
# Planning only emits one structured report and never waits on stdin.
def plan(args, code=0, file=model):
    proc = subprocess.run([lite, file, '--plan', *args], input=b'ignored prompt\n',
                          capture_output=True, timeout=30)
    assert proc.returncode == code, proc.stderr
    report = json.loads(proc.stdout)
    assert report['plan'] and report['admitted'] == (not code) and report['rc'] == code
    return report


for fmt, size in [('full', 163840), ('q8', 43520), ('q4', 82560), ('q4-raw', 23040)]:
    budget = plan(['--ctx', '4096', '--kv', fmt])
    assert budget['ctx'] == 128 and budget['kv_bytes'] == size
    assert budget['model_bytes'] == model.stat().st_size
    assert budget['host_required_bytes'] == (budget['model_bytes'] + budget['host_aux_bytes'] +
                                             size + budget['tokenizer_peak_bytes'])
    assert budget['gpu_status'] == 'not-requested' and budget['gpu_required_bytes'] == 0
denied = plan(['--ram-mib', '1'], code=6)
assert denied['host_required_bytes'] > 1048576
actual = subprocess.run([lite, model, '--ram-mib', '1', prompt],
                        capture_output=True, timeout=30)
assert actual.returncode == 6 and not actual.stdout
assert json.loads(actual.stderr.splitlines()[0]) == denied
# A small context no longer reserves the absolute 1-MiB input maximum.
allowed = plan(['--ram-mib', '2'])
assert allowed['tokenizer_peak_bytes'] < 1048576
oversize = subprocess.run([lite, model, '--ram-mib', '2', '--tokens', '1'],
                          input=b'a'*100000+b'\n', capture_output=True, timeout=30)
assert oversize.returncode == 3 and not oversize.stdout
actual = subprocess.run([lite, model, '--ram-mib', '2', '--tokens', '20', '--ids', prompt],
                        capture_output=True, timeout=30, check=True)
assert actual.stdout.decode().strip() == expected
assert json.loads(actual.stderr.splitlines()[0]) == allowed
# CPU-only build can budget the exact GPU upload but never admit it.
gpu_one = plan(['--gpu-layers', '1'], code=4)
gpu_all = plan(['--gpu-layers', '100'], code=4)
assert gpu_one['gpu_status'] == gpu_all['gpu_status'] == 'not-built'
assert gpu_one['gpu_layers'] == 1 and gpu_all['gpu_layers'] == 5
assert gpu_all['gpu_weight_bytes'] == 1037312 and gpu_all['gpu_scratch_bytes'] == 4096
assert gpu_all['gpu_required_bytes'] == gpu_all['gpu_weight_bytes'] + gpu_all['gpu_scratch_bytes']
assert gpu_all['gpu_weight_bytes'] > gpu_one['gpu_weight_bytes'] > 0
assert gpu_all['gpu_free_bytes'] == 0
auto = plan(['--gpu-layers', 'auto', '--vram-mib', '1'], code=4)
assert auto == gpu_all # Hypothetical fit only; CPU build still refuses.
unknown = plan(['--gpu-layers', 'auto'], code=4)
assert unknown['gpu_status'] == 'not-built' and not unknown['gpu_layers']
assert not unknown['gpu_required_bytes'] and not unknown['gpu_free_bytes']
actual = subprocess.run([lite, model, '--gpu-layers', 'auto', '--vram-mib', '1', prompt],
                        capture_output=True, timeout=30)
assert actual.returncode == 4 and not actual.stdout
assert json.loads(actual.stderr.splitlines()[0]) == auto
# Stdin is line-framed, not C-string-framed: do not infer a truncated
# prefix or treat a single oversized line as multiple requests.
args = [lite, model, '--ram-mib', '2', '--ids', '--tokens', '20']
for invalid in (b'Once upon a time\x00hidden\n',
                b'Once upon a time\rhidden\n', b'Once upon a time\r',
                b'a'*1048577+b'\n'):
    proc = subprocess.run(args, input=invalid, capture_output=True, timeout=30)
    assert proc.returncode == 1 and not proc.stdout, (proc.returncode, proc.stdout)
# Blank lines, CRLF and an unterminated final complete prompt remain valid.
proc = subprocess.run(args, input=b'\nOnce upon a time\r\n\r\nOnce upon a time',
                      capture_output=True, check=True, timeout=30)
assert proc.stdout.decode().split() == expected.split()*2
print('memory planning and explicit admission passed')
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
                           input=(text+'\n').encode(), capture_output=True, check=True, timeout=30)
    assert direct[0][0] == piped.stdout.decode().strip()
    bounded = subprocess.run([lite, unicode_path, '--ids', '--tokens', '20', '--ram-mib', '2'],
                             input=(text+'\n').encode(), capture_output=True, check=True, timeout=30)
    assert bounded.stdout == piped.stdout
    assert direct[2][0]['prompt'] == json.loads(piped.stderr.splitlines()[-1])['prompt']
    for cut in (0, 20, 200, 4096, len(raw)//2):
        path.write_bytes(raw[:cut])
        run(lite, [], file=path, code=2)
        plan([], file=path, code=2)
    key = b'llama.context_length'
    start = raw.index(key) + len(key) + 4
    assert int.from_bytes(raw[start:start+4], 'little') == 128
    path.write_bytes(raw[:start]+(4096).to_bytes(4, 'little')+raw[start+4:])
    assert run(lite, ['--kv-mib', '1'], [prompt], path)[1]['kv'] == 3
    run(lite, ['--kv-mib', '1', '--kv', 'q8'], file=path, code=6)
    # Extend metadata only to stress the cache. No model quality inference here.
    if len(sys.argv)>2:
        repeated = ' '.join([prompt]*930)
        ids, memory, counts = run(lite, ["--kv-mib", "1"], [repeated, repeated], path)
        assert ids[0]==ids[1] and counts[1]["reused"]==counts[0]["prompt"]-1
        assert counts[0]["prompt"]>3600 and memory["kv_bytes"]==1034880
        print("Q4 extended prefix", counts[0]["prompt"], counts[1]["reused"], memory["kv_bytes"])
        stress = " ".join([prompt]*1010)
        _, memory, counts = run(lite, ["--kv-mib", "1"], [stress], path)
        assert counts[0]["prompt"]>4000 and memory["kv_bytes"]==1034880
        print("synthetic 4096-position cache", memory, counts[0])
    path.write_bytes(raw[:start]+(4608).to_bytes(4, 'little')+raw[start+4:])
    run(lite, ['--ctx', '4608', '--kv-mib', '1'], file=path, code=6)
    assert run(lite, ['--ctx', '4608', '--kv-mib', '1', '--kv', 'q4-raw'], [prompt], path)[1]['kv']==4
print('decoder regression passed', lite.stat().st_size, 'bytes')
