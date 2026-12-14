#!/usr/bin/env python3
"""Stand-in ONLY to verify harness lifecycle, output and scoring."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import sys,json
class Mock(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def send(self,obj):
        self.send_response(200);self.end_headers();self.wfile.write(json.dumps(obj).encode())
    def do_GET(self):
        self.send({'default_generation_settings':{'n_ctx':4096},'total_slots':1})
    def do_POST(self):
        d=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path=='/apply-template':self.send({'prompt':d['messages'][0]['content']})
        elif self.path=='/tokenize':self.send({'tokens':list(map(ord,d['content']))})
        else: self.send({'truncated':False,'stop_type':'eos','content':'FREI','tokens_predicted':2,'timings':{'prompt_n':len(d['prompt'])}})
HTTPServer(('127.0.0.1',int(sys.argv[sys.argv.index('--port')+1])),Mock).serve_forever()
