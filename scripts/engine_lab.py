"""Kern8 local comparison lab, Python 3.10+, standard library only."""
import argparse
import ctypes
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kern8.gpu import Monitor

# Repository, filename, SHA-256, intended engine. No automatic download.
MODELS = {
    "tiny": ("TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF", "tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf",
             "9fecc3b3cd76bba89d504f29b616eedf7da85b96540e490ca5824d3f7d2776a0", "lite"),
    "qwen": ("Qwen/Qwen2.5-1.5B-Instruct-GGUF", "qwen2.5-1.5b-instruct-q4_k_m.gguf",
             "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e", "live"),
    "nanbeige": ("Nanbeige/Nanbeige4.3-3B-GGUF", "Nanbeige4.3-3B-Q4_K_M.gguf",
                 "13e6af49c47760a4f05cb438ca6d0828ff351f937e9f3fd78ae87a54b23c67d8", "live candidate"),
    "olmoe": ("bartowski/OLMoE-1B-7B-0924-Instruct-GGUF", "OLMoE-1B-7B-0924-Instruct-Q4_K_M.gguf",
              "3bd9ec48045f526508956ef663c5c11dbb3ef791a06f4e10a6be88379c40e1fe", "colibri MoE"),
    "lfm": ("LiquidAI/LFM3-VL-2B-GGUF", "LFM3-VL-2B-Q4_K_M.gguf",
            "56dac2e192ff0d9ab8507f4f1aeb4aed0463449bbbefaac79497f041c95f21eb", "colibri"),
}
TASKS = [
    ("arithmetic", "Berechne 17 * 23. Antworte nur mit der Zahl.", "391"),
    ("log", "Log: 12:01 WARN PC07, 12:02 ERROR PC17, 12:05 OK PC42. Gib nur den Rechner mit ERROR aus.", "PC17"),
    ("json", 'Gib ein JSON-Objekt mit host (PC17) und port (Zahl 443) aus. Kein Markdown.', {"host":"PC17","port":443}),
    ("powershell", "PowerShell 5.1: Was ergibt (1..5 | Measure-Object -Sum).Sum? Nur die Zahl.", "15"),
    ("missing", "Beleg: PC17 hat 8 GB RAM. Welche Seriennummer hat PC17? Fehlt sie, antworte nur UNBEKANNT.", "UNBEKANNT"),
    ("history", "Wie lautet der zuvor genannte Code? Nur den Code.", "K8-472"),
]


def url(key):
    repo, name, _, _ = MODELS[key]
    return f"https://huggingface.co/{repo}/resolve/main/{name}"


def download(key, folder):
    _, name, digest, _ = MODELS[key]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    if target.exists():
        raise FileExistsError(target)
    h = hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        part = Path(temp) / name
        with urllib.request.urlopen(url(key), timeout=120) as src, part.open("wb") as dst:
            while chunk := src.read(1024 * 1024):
                dst.write(chunk)
                h.update(chunk)
        if h.hexdigest() != digest:
            raise ValueError("SHA-256 mismatch")
        os.link(part, target)  # Atomic, never overwrite even on a concurrent download.
    print(target)


def available():
    if os.name == "nt":
        buf = (ctypes.c_uint64 * 8)()
        buf[0] = ctypes.sizeof(buf)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(buf)):
            return buf[2] // 1048576
    elif sys.platform.startswith("linux"):
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    return None


def sample(stop, stats, gpu):
    monitor = Monitor(gpu, 0) if gpu is not None else None
    while True:
        ram = available()
        if ram is not None:
            stats["min_available_ram_mib"] = min(stats.get("min_available_ram_mib", ram), ram)
        if monitor:
            monitor.update(monitor.read(), time.monotonic())
            stats["gpu"] = monitor.view()
        if stop.wait(.5):
            return


def request(a, body=None):
    headers = {"Content-Type": "application/json"}
    if a.engine == "live":
        headers["Authorization"] = "Bearer " + os.environ["KERN8_TOKEN"]
    conn = http.client.HTTPConnection("127.0.0.1", a.port, timeout=a.timeout)
    start = time.perf_counter()
    try:
        if body is None:
            conn.request("GET", "/v1/models", headers=headers)
        else:
            conn.request("POST", "/v1/chat/completions", json.dumps(body).encode(), headers)
        resp = conn.getresponse()
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        if body is None:
            return [d["id"] for d in json.loads(resp.read())["data"]]
        first = count = reason = None
        parts = []
        if not body["stream"]:
            item = json.loads(resp.read())
            choice = item["choices"][0]
            parts.append(choice["message"]["content"] or "")
            reason = choice.get("finish_reason")
            count = (item.get("usage") or {}).get("completion_tokens")
        else:
            for line in resp:
                if time.perf_counter() - start > a.timeout:
                    raise TimeoutError("stream deadline")
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                item = json.loads(data)
                if "error" in item:
                    raise RuntimeError("stream error")
                count = (item.get("usage") or {}).get("completion_tokens", count)
                if item.get("choices"):
                    choice = item["choices"][0]
                    reason = choice.get("finish_reason") or reason
                    delta = choice.get("delta", {}).get("content")
                    if delta:
                        if first is None:
                            first = round(1000 * (time.perf_counter()-start), 2)
                        parts.append(delta)
            else:
                raise RuntimeError("incomplete stream")
        elapsed = time.perf_counter() - start
        return "".join(parts).strip(), dict(first_text_ms=first, total_ms=round(elapsed*1000, 2),
            finish=reason, tokens=count, end_to_end_tps=round(count/elapsed, 2) if count and elapsed > 0 else None)
    finally:
        conn.close()


def correct(text, expected):
    if isinstance(expected, dict):
        try:
            obj = json.loads(text)
            return obj == expected and type(obj["port"]) is int
        except ValueError:
            return False
    return text == expected


def chat(a, report):
    ids = request(a)
    model = a.model or (ids[0] if len(ids) == 1 else None)
    if not model or model not in ids:
        raise ValueError("select --model from /v1/models")
    report["model"] = model
    tasks = TASKS.copy()
    if a.long:
        tasks.append(("retrieval", "Ticketnummer: ZB-573. " + "Status offen. "*150 +
                      "Nenne nur die Ticketnummer.", "ZB-573"))
    for run in range(a.repeat):
        for key, prompt, expected in tasks:
            messages = []
            if key == "history":
                messages = [dict(role="user", content="Merke dir den Code K8-472."),
                            dict(role="assistant", content="OK")]
            messages.append(dict(role="user", content=prompt))
            body = dict(model=model, messages=messages, temperature=0,
                        max_tokens=a.tokens, stream=not a.no_stream)
            if a.stop:
                body["stop"] = [a.stop]
            text, meta = request(a, body)
            if not text and meta["finish"] != "length":
                raise RuntimeError(f"empty answer for {key}")
            # A raw completion can start inside a template-opened reasoning block.
            # Keep the strict wire result separate from the diagnostic final score.
            before, marker, after = text.partition("</think>")
            final = after.strip() if marker else before
            meta["reasoning_marker"] = bool(marker)
            meta["final_passed"] = meta["finish"] == "stop" and correct(final, expected)
            if a.answers:
                meta["answer"] = final
            report["rows"].append(dict(task=key, run=run+1, **meta,
                passed=meta["finish"] == "stop" and correct(text, expected)))


def lite(a, report):
    prompts = ["Once upon a time", "The capital of France is"]
    gold = [[29892,727,471,263,4123,6114,4257,365], [3681,29889,13,13,29906,29889,350,29889]]
    report["model"] = a.gguf.name
    for kv in ("full", "q4"):
        cmd = [str(a.exe.resolve()), str(a.gguf), "--threads", "4", "--tokens", "8",
               "--ctx", "2048", "--ids", "--kv", kv]
        p = subprocess.run(cmd + prompts * a.repeat, text=True, capture_output=True,
                           timeout=a.timeout, check=True)
        meta, *stats = map(json.loads, p.stderr.splitlines())
        lines = p.stdout.splitlines()
        if len(stats) != len(prompts)*a.repeat or len(lines) != len(stats):
            raise RuntimeError("missing Lite output")
        for i, row in enumerate(stats):
            report["rows"].append(dict(task=f"ids-{i%2}", run=i//2+1, **meta, **row,
                                       passed=list(map(int,lines[i].split())) == gold[i%2]))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("engine", choices=["list","download","lite","live","colibri","llama"])
    p.add_argument("--key", choices=MODELS)
    p.add_argument("--dir", type=Path, default=Path("models"))
    p.add_argument("--exe", type=Path, default=Path("k8lite.exe" if os.name=="nt" else "k8lite"))
    p.add_argument("--gguf", type=Path)
    p.add_argument("--port", type=int)
    p.add_argument("--model")
    p.add_argument("--stop", help="literal stop string for Colibri or llama-server")
    p.add_argument("--gpu", type=int)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--tokens", type=int, default=512)
    p.add_argument("--answers", action="store_true", help="include model output in JSON")
    p.add_argument("--timeout", type=int, default=300)
    p.add_argument("--long", action="store_true")
    p.add_argument("--no-stream", action="store_true")
    p.add_argument("--strict", action="store_true")
    a = p.parse_args()
    if a.stop and a.engine not in ("llama","colibri"):
        p.error("--stop requires colibri or llama")
    if a.engine == "list":
        for key, (_, _, sha, backend) in MODELS.items():
            print(key, backend, url(key), sha)
        return 0
    if a.engine == "download":
        if not a.key:
            p.error("download requires --key")
        download(a.key, a.dir)
        return 0
    if a.engine == "lite" and not a.gguf:
        p.error("lite requires --gguf for the pinned TinyLlama model")
    if a.engine == "live" and not os.getenv("KERN8_TOKEN"):
        p.error("set KERN8_TOKEN for Kern8 Live")
    if not 1 <= a.repeat <= 100 or not 1 <= a.tokens <= 4096 or a.timeout < 1:
        p.error("invalid limits")
    a.port = a.port or {"live":8787,"colibri":8000,"llama":8080}.get(a.engine)
    report = dict(engine=a.engine, rows=[], hardware={}, stop=a.stop, token_limit=8 if a.engine=="lite" else a.tokens)
    stop = threading.Event()
    sampler = threading.Thread(target=sample, args=(stop,report["hardware"],a.gpu))
    sampler.start()
    try:
        (lite if a.engine == "lite" else chat)(a, report)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError,
            subprocess.SubprocessError, http.client.HTTPException) as e:
        report["error"] = str(e)
    finally:
        stop.set()
        sampler.join()
    report["passed"] = sum(row["passed"] for row in report["rows"])
    if a.engine != "lite":
        report["final_passed"] = sum(row["final_passed"] for row in report["rows"])
    report["total"] = len(report["rows"])
    print(json.dumps(report, ensure_ascii=True))
    if "error" in report:
        return 1
    return 2 if (a.strict or a.engine=="lite") and report["passed"] != report["total"] else 0


if __name__ == "__main__":
    sys.exit(main())
