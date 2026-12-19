"""Optional end-to-end harness for a local llama-server. No network downloads."""
import argparse, csv, json, os, re, socket, subprocess, time, sys
from pathlib import Path
from http.client import HTTPConnection

def health(port):
    c=HTTPConnection('127.0.0.1',port,timeout=1)
    try:
        c.request('GET','/health')
        return c.getresponse().status==200
    except OSError:
        return False
    finally:
        c.close()

def normalize(text):
    return re.sub(r'^\s*<think>\s*</think>','',text).strip()

def measure(a,policy,jobs):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    command=[str(a.server.resolve()),'-m',str(a.model.resolve()),'-np','1','-c',str(a.context),
             '-ngl',str(a.layers),'--host','127.0.0.1','--port',str(port),'--cache-ram','0']
    proc=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=None)
    try:
        until=time.monotonic()+180
        while not health(port):
            if proc.poll() is not None or time.monotonic()>until:
                raise RuntimeError('llama-server startup failed, see its stderr')
            time.sleep(.2)
        if proc.poll() is not None: raise RuntimeError('server exited')
        start=time.monotonic()
        result=subprocess.run([str(a.client.resolve()),policy,str(port),str(a.batch.resolve())],
                              stdout=subprocess.PIPE,timeout=1200,check=True)
        end_ms=round(1000*(time.monotonic()-start))
        rows=[json.loads(line) for line in result.stdout.splitlines()]
        answers=[r for r in rows if r['event']=='answer']
        if sorted(r['job'] for r in answers)!=list(range(1,len(jobs)+1)) or rows[-1]['event']!='measured':
            raise RuntimeError('incomplete batch')
        correct=[r for r in answers if r['complete'] and normalize(r['content'])==jobs[r['job']-1]['expected']]
        return [policy,rows[-1]['prompt_n_sum'],sum(r['generated'] for r in answers),rows[-1]['finish_ms'],end_ms,
                len(correct),sum(r['on_time'] for r in correct),sum(jobs[r['job']-1]['weight'] for r in correct if r['on_time']),
                '-'.join(str(r['job']) for r in answers)]
    finally:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: proc.kill();proc.wait()

def main():
    p=argparse.ArgumentParser()
    p.add_argument('server',type=Path);p.add_argument('model',type=Path)
    p.add_argument('--client',type=Path,default=Path('k8local.exe' if os.name=='nt' else 'k8local'))
    p.add_argument('--batch',type=Path,default=Path('examples/office.json'))
    p.add_argument('--context',type=int,default=4096)
    p.add_argument('--layers',default='99')
    p.add_argument('--rounds',type=int,default=5)
    a=p.parse_args()
    if not 1<=a.rounds<=100 or not 1<=a.context<=32768: p.error('invalid context or rounds')
    for f in [a.client,a.model,a.server,a.batch]:
        if not f.is_file():p.error('missing file: '+str(f))
    jobs=json.loads(a.batch.read_text(encoding='utf-8-sig'))['jobs']
    if not all(isinstance(j.get('expected'),str) and j['expected'] for j in jobs):
        p.error('each job needs an expected string')
    csvout=csv.writer(sys.stdout,lineterminator='\n')
    csvout.writerow(['round','policy','prompt_n','generated','service_ms','client_wall_ms','correct','correct_on_time','correct_points','order'])
    policies=['fifo','prefix','optimal','robust','edf_prefix']
    for i in range(a.rounds):
        for name in policies:
            csvout.writerow([i+1]+measure(a,name,jobs))
            sys.stdout.flush()
        policies=policies[1:]+policies[:1]
if __name__=='__main__':main()
