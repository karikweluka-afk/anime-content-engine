#!/usr/bin/env python3
import argparse
import json
import os
import urllib.request

p=argparse.ArgumentParser()
p.add_argument('--controller', default=os.getenv('ACE_CONTROLLER_URL'))
p.add_argument('--api-key', default=os.getenv('ACE_API_KEY'))
p.add_argument('--node-id', required=True)
p.add_argument('--cpu', type=float, required=True)
p.add_argument('--memory-gb', type=float, required=True)
p.add_argument('--classes', default='light')
p.add_argument('--persistent', action='store_true')
p.add_argument('--burst', action='store_true')
p.add_argument('--max-heavy-jobs', type=int, default=1)
a=p.parse_args()
if not a.controller or not a.api_key:
    p.error('set --controller/--api-key or ACE_CONTROLLER_URL/ACE_API_KEY')
payload=json.dumps({'node_id':a.node_id,'cpu':a.cpu,'memory_gb':a.memory_gb,'classes':[x for x in a.classes.split(',') if x], 'persistent':a.persistent,'burst':a.burst,'max_heavy_jobs':a.max_heavy_jobs,'metadata':{}}).encode()
req=urllib.request.Request(a.controller.rstrip('/')+'/workers/register',data=payload,headers={'Content-Type':'application/json','X-API-Key':a.api_key},method='POST')
with urllib.request.urlopen(req,timeout=30) as r:
    print(r.read().decode())
