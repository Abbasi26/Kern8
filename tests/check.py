"""Cross-check against an independent ranking oracle, then a loopback fixture."""
import ctypes as c
import json, random, subprocess, threading, tempfile, itertools, sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
u=c.c_uint32
class Job(c.Structure):
    _fields_=[('tokens',c.POINTER(c.c_int)),('length',u),('out',u),('due',u),('weight',u)]
class Batch(c.Structure):
    _fields_=[(x,u) for x in ('count','context','pre','dec','over','pct')]+[('jobs',Job*9)]
class Result(c.Structure):
    _fields_=[('order',u*9)]+[(x,u) for x in ('count','on','points','fresh','cached')]+[(x,c.c_uint64) for x in ('finish','weighted','trials','cold_ms')]+[('cold_points',u),('cold_on_time',u)]
windows=sys.platform=='win32'
lib=c.CDLL(str(Path('kern8.dll' if windows else 'libkern8.so').resolve()))
lib.k8_schedule.argtypes=[c.POINTER(Batch),u,u,c.c_uint64,c.c_int,c.POINTER(Result)]
rng=random.Random(2070)
for _ in range(180):
    n=rng.randint(1,6)
    b=Batch(n,4096,rng.randint(1,900),rng.randint(2,50),rng.randint(0,200),rng.choice([0,30,75,100]))
    tok=[]
    for i in range(n):
        seq=[1]*rng.randint(1,50)+[rng.randrange(4)]*rng.randint(0,4)
        tok.append(seq)
        b.jobs[i]=Job((c.c_int*len(seq))(*seq),len(seq),rng.randint(1,32),rng.choice([0,rng.randint(20,7000)]),rng.randint(1,20))
    done=rng.randrange(1<<n)
    last=9 if not done else rng.choice([i for i in range(n) if done>>i&1])
    elapsed=rng.randrange(800)
    def score(order,pct):
        prev=[] if last==9 else tok[last]
        t=elapsed
        weight=on=wait=0
        for i in order:
            j=b.jobs[i]
            same=len(list(itertools.takewhile(lambda pair:pair[0]==pair[1],zip(prev,tok[i][:-1]))))
            t+=-(-(len(tok[i])-same*pct//100)*1000//b.pre) + -(-j.out*1000//b.dec)+b.over
            wait+=j.weight*t
            if t<=j.due: weight+=j.weight;on+=1
            prev=tok[i]
        return (-weight,-on,t,wait,order)
    ranks=[]
    for order in itertools.permutations([i for i in range(n) if not done>>i&1]):
        ranks.append(score(order,0)[:2]+score(order,b.pct))
    best=min(x[2:] for x in ranks)
    r=Result()
    assert lib.k8_schedule(c.byref(b),done,last,elapsed,2,c.byref(r))==0
    assert (-r.points,-r.on,r.finish,r.weighted,tuple(r.order[:r.count]))==best
    assert lib.k8_schedule(c.byref(b),done,last,elapsed,3,c.byref(r))==0
    assert (-r.cold_points,-r.cold_on_time,-r.points,-r.on,r.finish,r.weighted,tuple(r.order[:r.count]))==min(ranks)
print("360 independent exhaustive oracle checks OK")
mode='ok'
calls=[]
requests=[]
class Test(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def send(self,data,rc=200):
        self.send_response(rc);self.end_headers()
        self.wfile.write(json.dumps(data).encode())
    def do_GET(self):
        requests.append(self.path)
        assert self.path=='/props'
        self.send({'total_slots':2 if mode=='multislot' else 1,'default_generation_settings':{'n_ctx':256}})
    def do_POST(self):
        requests.append(self.path)
        d=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path=='/apply-template':
            self.send({'prompt':'*'+d['messages'][0]['content']+'$'})
        elif self.path=='/tokenize':
            assert not d['add_special'] and d['parse_special']
            self.send({'tokens':list(map(ord,d['content']))})
        else:
            assert self.path=='/completion' and d['cache_prompt'] and d['id_slot']==0
            txt=''.join(map(chr,d['prompt']))
            assert txt[0]=='*' and txt[-1]=='$'
            calls.append(txt[1:-1])
            if mode=='error': self.send({},503);return
            self.send({'content':'ä"\n','tokens_predicted':2,'stop_type':'limit' if mode=='limit' else 'eos',
                       'timings':{'prompt_n':len(txt)},'truncated': mode=='cut'})
with HTTPServer(('127.0.0.1',0),Test) as server,tempfile.TemporaryDirectory() as td:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    cfg=Path(td)/'batch.json'
    for mode in ['check','ok','overflow','multislot','error','cut','limit','invalid','lateinvalid','fifo','prefix','robust','edf_prefix']:
        calls.clear()
        requests.clear()
        texts=['A'*70+'ü','B'*50,'A'*70+'ß','x' if mode!='overflow' else 'X'*250]
        if mode=='fifo': texts[-1]=r'JSON escape \u0000'
        jobs=[dict(prompt=x,output=8,due_ms=600 if x=='x' else 0,weight=5) for x in texts]
        if mode=='lateinvalid': jobs[-1]['weight']=0
        cfg.write_text(json.dumps(dict(jobs=jobs,prefill_tps=100,decode_tps=20,overhead_ms=10,reuse_pct=101 if mode=='invalid' else 100)),encoding='utf-8-sig')
        p=subprocess.run([str(Path('k8local.exe' if windows else 'k8local').resolve()),mode if mode in ('check','fifo','prefix','robust','edf_prefix') else 'optimal',str(server.server_port),str(cfg)],capture_output=True,timeout=10)
        rows=[json.loads(line) for line in p.stdout.splitlines()]
        if mode in ('invalid','overflow','multislot'):
            assert p.returncode==2 and not calls
        elif mode=='lateinvalid':
            assert p.returncode==2 and not calls and not requests
        elif mode in ('error','cut'):
            assert p.returncode==2 and len(calls)==1
        elif mode=='check':
            assert not p.returncode and not calls and len(rows)==6
        else:
            assert not p.returncode and sorted(calls)==sorted(texts),p.stderr
            if mode in ('ok','edf_prefix'): assert calls[0]=='x'
            if mode=='fifo': assert calls==texts
            if mode=='prefix': assert calls[:2]==[texts[0],texts[2]]
            assert all(x['content']=='ä"\n' and x['complete']==(mode!='limit') for x in rows[6:-1])
            assert rows[-1]['event']=='measured'
            if mode in ('ok','prefix'): assert rows[-2]['next_reuse_pct']==0
    server.shutdown()
print("13 batch and HTTP mock scenarios OK (no model)")
