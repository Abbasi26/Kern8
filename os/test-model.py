"""Run real pinned TinyLlama in the resident Q4 process. Report tool use separately."""
from pathlib import Path
import os
import re
import subprocess as sp
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()
model = Path(sys.argv[2]).resolve()
with tempfile.TemporaryDirectory() as tmp:
    doc = Path(tmp)/"guide.txt"
    doc.write_text("Site PC17 is Bonn.", encoding="utf-8-sig")
    sp.run([exe,"desk","ingest",doc,"guide"],cwd=tmp,check=True)
    env = dict(os.environ,K8_HOME_KV="q4")
    cmd = [exe,"desk",model,"1024"]
    refused = sp.run(cmd[:-1]+["32"],env=env,cwd=tmp,capture_output=True,timeout=60)
    assert refused.returncode==6, refused
    run = sp.run(cmd,env=env,cwd=tmp,text=True,capture_output=True,timeout=300,check=True,
                 input="status\nraw Once upon a time\nraw Once upon a time\n"
                       "based guide_1 Where is PC17?\nresearch site pc17 | Where is PC17?\nresearch-source guide site pc17 | Where is PC17?\n"
                       "research PC170 | Where is PC170?\nreset\n"
                       "agent 17 * 23\nagent What is 29 * 37?\nreject\nreset\n"
                       "raw Once upon a time\ndocument guide 0\ndocument-around guide_1 2\ncapacity\nprogress\nbrowse tasks 0\nrecall-page 0 site pc17\nrecall-source-page guide 0 site pc17\nraw Once upon a time\nrename-source guide manual\n"
                       "raw Once upon a time\nraw Once upon a time\nrename-source manual manual\n"
                       "raw Once upon a time\nrecall-source guide site\nrecall-source manual site\nremove-source manual\nraw Once upon a time\nraw Once upon a time\nremove-source manual\nraw Once upon a time\nrecall-source manual site\nquit\n")
    print(run.stdout)
    assert "model=loaded ctx=2048 kv=3 kv_bytes=19126272" in run.stdout
    assert "reused=4 generated=8" in run.stdout
    assert run.stdout.count("EXTRACT [guide_1] Bonn\n")==3 and "\nUNKNOWN\n" in run.stdout
    assert "SOURCE [guide_1] Site PC17 is Bonn." in run.stdout
    assert run.stdout.count("USAGE prompt=")>=4 and "ERR inference" not in run.stdout
    assert (Path(tmp)/"desk/state").read_text()=="K8HOME1\nEND\n"
    assert "DIRECT CALC 391" in run.stdout and "guide_2" not in run.stdout
    assert "INPUT 29 * 37\nTOOL 1073\n" in run.stdout
    assert list(map(int,re.findall(r"reused=(\d+) generated=8",run.stdout)))[-8:] == [0,4,0,4,4,0,4,4]
    assert "CAPACITY used=1 limit=128 free=127 notes=0 pins=0 open=0 done=0 source_lines=1" in run.stdout
    assert "PROGRESS total=0 open=0 done=0 percent=n/a" in run.stdout
    assert "DOCUMENT AROUND [guide_1] first=1 last=3 shown=1" in run.stdout
    assert "DOCUMENT PAGE [guide] offset=0 shown=1 total=1 next=end" in run.stdout
    assert run.stdout.count("MATCH PAGE offset=0 shown=1 total=1 next=end")==2
    assert "UNKNOWN\nMATCH [manual_1] Site PC17 is Bonn." in run.stdout
    assert run.stdout.endswith("UNKNOWN\n")
    # The same pinned model must use fewer KV bytes under a smaller context.
    small = sp.run(cmd,env=dict(env,K8_HOME_CTX="256"),cwd=tmp,text=True,capture_output=True,
                   timeout=120,check=True,input="status\nraw Once upon a time\nbudget A different prompt\nbudget Once upon a time\n"
                         "complete 252 Once upon a time\ncomplete 016 Once upon a time\ncomplete +16 Once upon a time\n"
                         "complete 0 Once upon a time\ncomplete 257 Once upon a time\ncomplete 16\n"
                         "complete 999999999999999999999 Once upon a time\nbudget\n"
                         "complete 16 Once upon a time\nraw Once upon a time\nquit\n")
    print(small.stdout)
    assert "model=loaded ctx=256 kv=3 " in small.stdout
    kv_bytes = int(re.search(r"kv_bytes=(\d+)",small.stdout)[1])
    assert 0 < kv_bytes < 19126272
    assert "BUDGET prompt=4 context=256 remaining=252 completion_max=252" in small.stdout
    assert "BUDGET prompt=5 context=256 remaining=251 completion_max=251" in small.stdout
    assert small.stdout.count("ERR inference 3\n")==1
    assert small.stdout.count("ERR complete LIMIT TEXT (1-256)\n")==6
    assert "ERR budget TEXT\n" in small.stdout
    assert re.findall(r"USAGE prompt=(\d+) reused=(\d+) generated=(\d+)",small.stdout)==[
        ("5","0","8"),("5","4","16"),("5","4","8")]
    assert "MODEL , there was a young woman named Lily. Lily was a kind and" in small.stdout
    # Unlike raw budget, ask-budget includes pins and prior conversation.
    chat = sp.run(cmd,env=dict(env,K8_HOME_CTX="128"),cwd=tmp,text=True,capture_output=True,
                  timeout=120,check=True,input="pin plan The local workspace has notes about the city of Bonn and its nearby railway station.\n"
                        "ask-budget Where is the city?\nask Where is the city?\nask-limit 8 Where is the city?\n"
                        "ask-budget What about the station?\nask-limit 96 What about the station?\n"
                        "ask-budget What about the station?\nask-limit 8 What about the station?\n"
                        "ask-limit 0 invalid\nask-limit 097 invalid\nask-limit 97 invalid\nask-limit 8\nask-budget\nquit\n")
    print(chat.stdout)
    assert re.findall(r"ASK BUDGET prompt=(\d+) context=128 remaining=(\d+) answer_max=(\d+)",chat.stdout)==[
        ("34","94","94"),("54","74","74"),("54","74","74")]
    assert re.findall(r"USAGE prompt=(\d+) reused=(\d+) generated=(\d+)",chat.stdout)==[
        ("34","0","8"),("54","41","8")]
    assert chat.stdout.count("ERR inference 3\n")==2
    assert chat.stdout.count("ERR ask-limit LIMIT QUESTION (1-96)\n")==4
    assert "ERR ask-budget QUESTION\n" in chat.stdout
    print("Explicit conversational budget, refusal and preserved history verified")
    fit = sp.run(cmd,env=dict(env,K8_HOME_CTX="160"),cwd=tmp,text=True,capture_output=True,
                 timeout=120,check=True,input="delete plan\nreset\nagent What is 29 * 37?\nagent-fit What is 29 * 37?\nquit\n")
    print(fit.stdout)
    assert fit.stdout.count("ERR inference 3\n")==1
    assert "AGENT BUDGET prompt=104 context=160 limit=56" in fit.stdout
    assert "INPUT 29 * 37\nTOOL 1073\n" in fit.stdout
    assert "PROPOSAL" not in fit.stdout
    for invalid in ("", "0", "0128", "+128", "127", "2049", "128 ", "1e3", "999999999999999999999"):
        refused = sp.run(cmd,env=dict(env,K8_HOME_CTX=invalid),cwd=tmp,capture_output=True,timeout=10)
        assert refused.returncode==2 and b"Home context" in refused.stderr, refused
    print("Explicit reduced context and actual KV reduction verified")
    print("Model selected arithmetic; native operands and result verified")
