"""Reproducible CPU comparison for the pinned TinyLlama GGUF in scale.yml."""
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path

prompts = ["Once upon a time", "The capital of France is"]
gold = [[29892, 727, 471, 263, 4123, 6114, 4257, 365],
        [3681, 29889, 13, 13, 29906, 29889, 350, 29889]]
results = {}


def run(name, threads, repeat, count):
    exe = Path(name + (".exe" if os.name == "nt" else "")).resolve()
    cmd = [exe, sys.argv[1], "--threads", str(threads), "--ctx", "2048",
           "--kv", "full", "--ids", "--cold", "--tokens", str(count)]
    p = subprocess.run(cmd + prompts * repeat, capture_output=True, check=True, text=True)
    records = [json.loads(s) for s in p.stderr.splitlines() if s.startswith('{"')]
    meta, stats = records[0], records[1:]
    ids = [list(map(int, line.split())) for line in p.stdout.splitlines()]
    assert len(stats) == len(ids) == repeat * len(prompts)
    assert meta["threads"] == threads and meta["ctx"] == 2048
    for i, (row, s) in enumerate(zip(ids, stats)):
        assert row[:8] == gold[i % 2] and len(row) == count, row
        assert row == ids[i % 2] and s["generated"] == count and not s["reused"]
    label = f"{name}-{threads}"
    measured = stats[2:] if repeat > 1 else stats
    summary = {k: statistics.median(s[k] for s in measured) for k in ("first_us", "total_us")}
    results[label] = dict(meta=meta, stats=stats, ids=ids, median=summary)
    print(label, meta, summary, ids[:2], flush=True)
    return ids[:2]


if os.name == "nt":
    run("k8lite", 4, 1, 8)
else:
    reference = run("k8native", 4, 4, 16)
    single = run("k8lite", 1, 4, 16)
    multi = run("k8lite", 4, 4, 16)
    assert multi == single == reference
Path("timings.json").write_text(json.dumps(results, indent=2))
