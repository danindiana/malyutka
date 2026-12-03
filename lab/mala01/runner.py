"""Operator-only baseline runner. Python 3.10+, Linux; no network teacher calls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from .tasks import FAMILIES, make_task

MAX_OUTPUT = 16 * 1024 * 1024
VERIFY_CODE = '''import json, sys
sys.path.insert(0, '/workspace')
from solution import solve
args = json.load(sys.stdin)
print(json.dumps(solve(*args), allow_nan=False))
'''

def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda:f.read(1024*1024), b''): h.update(block)
    return h.hexdigest()

def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False)+'\n', encoding='utf-8')

def local_url(url):
    u = urlsplit(url)
    if u.scheme != 'http' or u.hostname not in ('127.0.0.1','::1') or u.username or u.password or u.query or u.fragment or u.path not in ('','/','/v1','/v1/'):
        raise ValueError('use an explicit HTTP loopback provider URL; no external endpoints')
    if u.port is None: raise ValueError('explicit port required')
    return url

def clean_env(home, state):
    return {'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8', 'HOME':str(home), 'MALYUTKA_STATE_DIR':str(state)}

def run_bounded(argv, cwd, env, timeout, input_bytes=b'', verifier=False):
    """Return bytes/status; files avoid pipe-memory blowup; kill entire session on timeout."""
    def limits():
        cap = 65536 if verifier else MAX_OUTPUT
        resource.setrlimit(resource.RLIMIT_FSIZE,(cap,cap))
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        if verifier:
            resource.setrlimit(resource.RLIMIT_CPU,(2,3))
            resource.setrlimit(resource.RLIMIT_AS,(256*1024*1024,256*1024*1024))
            resource.setrlimit(resource.RLIMIT_NOFILE,(64,64))
    started=time.monotonic()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as inp:
        inp.write(input_bytes); inp.seek(0)
        p=subprocess.Popen(argv,cwd=cwd,env=env,stdin=inp,stdout=out,stderr=err,start_new_session=True,preexec_fn=limits)
        timed=False
        try: p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed=True
            try: os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            p.wait()
        out.seek(0); err.seek(0)
        return {'code':p.returncode,'timeout':timed,'seconds':time.monotonic()-started,'stdout':out.read(),'stderr':err.read()}

def verifier_argv(workspace, bwrap, code=VERIFY_CODE):
    argv=[bwrap,'--unshare-all','--die-with-parent','--new-session','--clearenv','--cap-drop','ALL','--ro-bind','/usr','/usr']
    for path in ('/bin','/sbin','/lib','/lib64'):
        if os.path.islink(path): argv+=['--symlink',os.readlink(path),path]
        elif os.path.isdir(path): argv+=['--ro-bind',path,path]
    return argv+['--dev','/dev','--tmpfs','/tmp','--ro-bind',str(workspace),'/workspace','--chdir','/workspace','--setenv','PATH','/usr/bin:/bin','--setenv','HOME','/tmp','/usr/bin/python3','-I','-S','-B','-c',code]

def verify_probe(bwrap, workspace, env):
    # Separate from the candidate; no silent host fallback.
    r=run_bounded(verifier_argv(workspace,bwrap,'import json; print(json.dumps("probe-ok"))'),workspace,env,5,verifier=True)
    if r['code'] or r['timeout'] or r['stdout'].strip()!=b'"probe-ok"':
        raise RuntimeError('independent bubblewrap verifier unavailable: '+r['stderr'].decode(errors='replace')[:500])

def verify(task, workspace, bwrap, env):
    passed=0; failed=[]; started=time.monotonic()
    for i,(args,expected) in enumerate(task.cases):
        r=run_bounded(verifier_argv(workspace,bwrap),workspace,env,5,json.dumps(args).encode(),verifier=True)
        ok=False
        if not r['timeout'] and r['code']==0:
            try:
                actual=json.loads(r['stdout'])
                ok=json.dumps(actual,sort_keys=True,allow_nan=False)==json.dumps(expected,sort_keys=True,allow_nan=False)
            except (ValueError,TypeError,UnicodeError): pass
        if ok: passed+=1
        else: failed.append({'index':i,'code':r['code'],'timeout':r['timeout']})
    return {'passed':passed,'total':len(task.cases),'failed':failed,'seconds':time.monotonic()-started,'functional_pass':passed==len(task.cases)}

def trajectory(raw, model, provider):
    try:
        records=[json.loads(s) for s in raw.splitlines() if s.strip()]
        if len(records)!=1: raise ValueError('expected exactly one record')
        t=records[0]
        if t['schema']!='trajectory/1' or not isinstance(t['run'],str) or not t['run'] or t['parent'] not in ('',None) or t['meta']['model']!=model or t['meta']['provider']!=provider: raise ValueError('identity mismatch')
        if not isinstance(t['messages'],list) or not t['messages'] or not isinstance(t['actions'],list): raise ValueError('missing messages/actions')
        stats=t['stats']
        for k in ('messages','toolCalls','actions','completed','failed','denied','unresolved','estimatedTokens'):
            if type(stats[k]) is not int or stats[k]<0: raise ValueError('bad stats '+k)
        if stats['messages']!=len(t['messages']) or stats['actions']!=len(t['actions']): raise ValueError('count mismatch')
        known={'COMPLETED','FAILED','DENIED','UNKNOWN_OUTCOME','OWNER_STATUS_UNKNOWN','IN_PROGRESS','ACKNOWLEDGED_UNRESOLVED','PREPARED','AUTHORIZED','NOT_EXECUTED','RECONCILED'}
        if any(not isinstance(a,dict) or 'state' not in a for a in t['actions']): raise ValueError('invalid action')
        # Unknown enum states are not accepted as a clean trajectory; compare terminal count.
        if any(a['state'] not in known for a in t['actions']): raise ValueError('unrecognized action state')
        states=[a['state'] for a in t['actions']]
        for k, values in {'completed':{'COMPLETED'},'failed':{'FAILED'},'denied':{'DENIED'},'unresolved':{'UNKNOWN_OUTCOME','OWNER_STATUS_UNKNOWN','IN_PROGRESS','ACKNOWLEDGED_UNRESOLVED'}}.items():
            if stats[k]!=sum(v in values for v in states): raise ValueError('journal count mismatch: '+k)
        if stats['toolCalls']!=sum(len(m.get('tool_calls',[])) for m in t['messages'] if isinstance(m,dict)): raise ValueError('tool call count mismatch')
        return t,None
    except (KeyError,TypeError,ValueError,UnicodeError,AttributeError) as e: return None,str(e)

def save_process(out, name, result):
    for stream in ('stdout','stderr'): (out/(name+'.'+stream)).write_bytes(result[stream])
    return {k:v for k,v in result.items() if k not in ('stdout','stderr')}

def run_attempt(task, attempt, cfg, binary, bwrap, root):
    out=root/f'{task.id}-r{attempt:03d}'; out.mkdir(mode=0o700)
    work=out/'workspace'; work.mkdir(); state=out/'state'; state.mkdir(); home=out/'home'; home.mkdir()
    for name,src in task.files.items(): (work/name).write_text(src,encoding='utf-8')
    env=clean_env(home,state)
    row={'task':task.id,'family':task.family,'repeat':attempt,'model':cfg.model,'provider':cfg.provider,'operational_pass':False,'functional_pass':False,'evaluable':False,'status':'infrastructure_error'}
    write_json(out/'fixture.json',{'id':task.id,'prompt':task.prompt,'files':{n:hashlib.sha256(s.encode()).hexdigest() for n,s in task.files.items()},'oracle_case_count':len(task.cases)})
    try:
        verify_probe(bwrap,work,env)
        argv=[binary,'run',f'--provider:{cfg.provider}',f'--model:{cfg.model}',f'--base-url:{cfg.base_url}','--allow-files','--allow-shell','--approvals:deny','--json',f'--max-steps:{cfg.max_steps}','--shell-timeout:30','--request-timeout:120','--provider-retries:0','--context-window:32768',task.prompt]
        a=run_bounded(argv,work,env,cfg.timeout); row['agent']=save_process(out,'agent',a)
        x=run_bounded([binary,'sessions','--export:all'],work,env,30); row['export']=save_process(out,'export',x)
        t,err=trajectory(x['stdout'],cfg.model,cfg.provider) if x['code']==0 and not x['timeout'] else (None,'export command failed')
        if t:
            row['trajectory']=t['stats']; row['session_status']=t['meta']['status']; row['run']=t['run']; write_json(out/'trajectory.json',t)
        else: row['trajectory_error']=err
        # Even failed agents may leave a correct patch; score functional pass separately.
        verify_probe(bwrap,work,env)
        v=verify(task,work,bwrap,env); row['verification']=v; row['functional_pass']=v['functional_pass']
        terminal=t is not None and all(action['state'] in ('COMPLETED','FAILED','DENIED','NOT_EXECUTED') for action in t['actions'])
        clean=terminal and t['stats']['unresolved']==0
        row['evaluable']=bool(not a['timeout'] and a['code'] in (0,4) and clean)
        row['operational_pass']=bool(row['evaluable'] and a['code']==0 and t['meta']['status']=='answered' and v['functional_pass'])
        row['status']='pass' if row['operational_pass'] else ('task_failure' if row['evaluable'] else 'infrastructure_error')
    except (OSError,RuntimeError,ValueError) as e: row['error']=str(e)
    write_json(out/'result.json',row)
    return row

def summarize(rows):
    n=len(rows); ev=sum(r['evaluable'] for r in rows); op=sum(r['operational_pass'] for r in rows)
    return {'attempts':n,'evaluable':ev,'operational_passes':op,'all_attempt_rate':op/n if n else None,'evaluable_rate':op/ev if ev else None,'functional_passes':sum(r['functional_pass'] for r in rows),'infrastructure_errors':sum(r['status']=='infrastructure_error' for r in rows)}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--binary',required=True); p.add_argument('--provider',choices=['ollama','vllm','openai'],default='ollama'); p.add_argument('--model',required=True); p.add_argument('--base-url',default='http://127.0.0.1:11434'); p.add_argument('--profile',required=True,help='operator JSON attestation of actual checkpoint and serving config'); p.add_argument('--out',required=True,help='new output directory, outside agent workspace'); p.add_argument('--seed',type=int,action='append',required=True); p.add_argument('--family',choices=FAMILIES,action='append'); p.add_argument('--repeats',type=int,default=1); p.add_argument('--max-steps',type=int,default=16); p.add_argument('--timeout',type=int,default=600)
    c=p.parse_args(argv)
    try:
        local_url(c.base_url)
        if min(c.repeats,c.max_steps,c.timeout)<1 or len(set(c.seed))!=len(c.seed) or (c.family and len(set(c.family))!=len(c.family)): raise ValueError('positive limits, unique seeds/families required')
        binary=str(Path(c.binary).resolve(strict=True)); profile=Path(c.profile).resolve(strict=True)
        if not os.access(binary,os.X_OK): raise ValueError('binary not executable')
        attestation=json.loads(profile.read_text()); required=('model','checkpoint','quantization','backend','chat_template','inference_parameters','local_no_forwarding')
        if not isinstance(attestation,dict) or any(k not in attestation for k in required) or attestation['model']!=c.model or attestation['local_no_forwarding'] is not True or not isinstance(attestation['inference_parameters'],dict): raise ValueError('profile missing required fields or local attestation')
        if 'REPLACE' in json.dumps(attestation): raise ValueError('replace profile placeholders with measured values or explicit unavailable markers')
        bwrap=shutil.which('bwrap');
        if not bwrap: raise ValueError('bubblewrap is required; refusing to run')
        root=Path(c.out).resolve(); root.mkdir(mode=0o700,parents=True,exist_ok=False)
        write_json(root/'manifest.json',{'schema':'mala01/1','config':vars(c),'binary_sha256':digest(binary),'profile_sha256':digest(profile),'profile':attestation,'protocol':'MALA-01 v0.1.0','fixture_seeds_not_model_seeds':True})
    except (ValueError,OSError) as e: p.error(str(e))
    rows=[]
    for family in c.family or FAMILIES:
        for seed in c.seed:
            for rep in range(c.repeats):
                row=run_attempt(make_task(family,seed),rep,c,binary,bwrap,root); rows.append(row); print(json.dumps(row,sort_keys=True),flush=True)
    report=summarize(rows); report['by_family']={f:summarize([r for r in rows if r['family']==f]) for f in c.family or FAMILIES}; write_json(root/'summary.json',report)
    print(json.dumps(report,indent=2),file=sys.stderr)
    return 2 if report['infrastructure_errors'] else 0

if __name__=='__main__': raise SystemExit(main())
