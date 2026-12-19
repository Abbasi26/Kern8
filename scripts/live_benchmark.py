"""Replay a timed workload against a running Kern8 instance. Output is prompt-free JSONL."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kern8.client import Client


def replay(client, jobs, timeout):
    start_state = client.request("GET", "status")
    if len(jobs)>start_state["capacity"] or start_state["states"]:
        raise RuntimeError("idle service and capacity for the entire workload required")
    if any(not isinstance(j.get("expected"),str) or not j["expected"] for j in jobs):
        raise ValueError("each job needs a nonempty expected value")
    pending = {}
    start = time.monotonic()
    results = []
    try:
        for i,j in sorted(enumerate(jobs),key=lambda pair:pair[1].get("at_ms",0)):
            offset = j.get("at_ms",0)
            if type(offset) is not int or not 0<=offset<=60000:
                raise ValueError("invalid arrival time")
            time.sleep(max(0,start+offset/1000-time.monotonic()))
            sent = round((time.monotonic()-start)*1000)
            task = client.request("POST","jobs",dict(prompt=j["prompt"],max_tokens=j["output"],
                                                     due_ms=j["due_ms"],weight=j["weight"]))
            pending[task["id"]] = (i,j,sent)
        while pending:
            if time.monotonic()-start>timeout:
                raise TimeoutError("workload timeout")
            for key in list(pending):
                row = client.request("GET","jobs/"+key)
                if row["state"] not in ("done","failed","cancelled"):
                    continue
                i,j,sent = pending.pop(key)
                content = re.sub(r"^\s*<think>\s*</think>","",row.pop("content")).strip()
                row.pop("id")
                correct = bool(row.get("complete") and content==j["expected"])
                results.append(dict(job=i+1,sent_ms=sent,correct=correct,
                                    correct_points=j["weight"] if correct and row["on_time"] else 0,**row))
            if pending:
                time.sleep(.025)
    finally:
        for key in pending:
            try:
                client.request("DELETE","jobs/"+key)
            except (OSError,ValueError,RuntimeError):
                pass
    end = client.request("GET","status")
    return dict(policy=end["policy"],context=end["context"],workers=len(end["slots"]),
                wall_ms=round((time.monotonic()-start)*1000),
                correct=sum(j["correct"] for j in results),correct_points=sum(j["correct_points"] for j in results),
                gpu_start=start_state["gpu"],gpu_end=end["gpu"],results=sorted(results,key=lambda j:j["job"]))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--batch",type=Path,default=Path("examples/office.json"))
    p.add_argument("--port",type=int,default=8787)
    p.add_argument("--rounds",type=int,default=1)
    args=p.parse_args()
    if not 1<=args.rounds<=100 or not os.environ.get("KERN8_TOKEN"):
        p.error("set KERN8_TOKEN and select 1..100 rounds")
    jobs=json.loads(args.batch.read_text(encoding="utf-8-sig"))["jobs"]
    if not 1<=len(jobs)<=64:
        p.error("1..64 jobs required")
    client=Client(os.environ["KERN8_TOKEN"],args.port)
    for i in range(args.rounds):
        print(json.dumps(dict(round=i+1,**replay(client,jobs,1200))),flush=True)
