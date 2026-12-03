import argparse
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from mala01.tasks import make_task,FAMILIES
from mala01.runner import local_url, trajectory, summarize, run_attempt, verify, verifier_argv, run_bounded


def fake_record():
    return {'schema':'trajectory/1','run':'r1','parent':'','meta':{'model':'tiny','provider':'ollama','status':'answered'},'messages':[{'role':'user','content':'task'}],'actions':[],'stats':{'messages':1,'toolCalls':0,'actions':0,'completed':0,'failed':0,'denied':0,'unresolved':0,'estimatedTokens':7}}

def proc(code=0, out=b'', timeout=False): return {'code':code,'stdout':out,'stderr':b'','seconds':0.1,'timeout':timeout}

class Tests(unittest.TestCase):
    def test_fixtures(self):
        for f in FAMILIES:
            t=make_task(f,1); self.assertEqual(t,make_task(f,1)); self.assertEqual(len(t.cases),24)
            self.assertNotEqual(t.cases,make_task(f,2).cases)
            self.assertIn('solution.py',t.files)
    def test_url(self):
        self.assertEqual(local_url('http://127.0.0.1:11434/v1'),'http://127.0.0.1:11434/v1')
        for u in ('https://example.com','http://localhost:80','http://127.0.0.1:80@evil.com','http://127.0.0.1:80/?x=1','http://127.0.0.1'):
            with self.assertRaises(ValueError): local_url(u)
    def test_trajectory(self):
        t=fake_record(); self.assertIsNone(trajectory(json.dumps(t).encode(),'tiny','ollama')[1]); self.assertIsNone(trajectory(b'{}','tiny','ollama')[0]); self.assertIsNone(trajectory((json.dumps(t)+'\n'+json.dumps(t)).encode(),'tiny','ollama')[0]); self.assertIsNone(trajectory(json.dumps(t).encode(),'other','ollama')[0])
    def test_actual_wire_states(self):
        t=fake_record(); t['actions']=[{'state':'COMPLETED'}, {'state':'DENIED'}]; t['stats'].update(actions=2, completed=1, denied=1)
        self.assertIsNone(trajectory(json.dumps(t).encode(),'tiny','ollama')[1])
        t['actions'][0]['state']='asCompleted'
        self.assertIsNone(trajectory(json.dumps(t).encode(),'tiny','ollama')[0])
    def test_summary(self):
        s=summarize([{'evaluable':True,'operational_pass':True,'functional_pass':True,'status':'pass'},{'evaluable':False,'operational_pass':False,'functional_pass':False,'status':'infrastructure_error'}]); self.assertEqual(s['all_attempt_rate'],.5); self.assertEqual(s['evaluable_rate'],1)
    def test_verifier_arguments(self):
        a=verifier_argv(pathlib.Path('/tmp/fixture'),'/usr/bin/bwrap'); self.assertIn('--unshare-all',a); self.assertIn('--clearenv',a); self.assertIn('--ro-bind',a); self.assertNotIn('--bind',a); self.assertIn('/workspace',a)
    def test_strict_output(self):
        t=make_task('clamp',1); expected=t.cases[0][1]; self.assertIsInstance(expected,int)
        with patch('mala01.runner.run_bounded',return_value=proc(out=b'true')):
            self.assertEqual(verify(t,pathlib.Path('/tmp'),'/usr/bin/bwrap',{})['passed'],0)
    def attempt(self, agent, export, verification, probe_error=False):
        cfg=argparse.Namespace(model='tiny',provider='ollama',base_url='http://127.0.0.1:11434',max_steps=16,timeout=600)
        with tempfile.TemporaryDirectory() as td, patch('mala01.runner.verify_probe',side_effect=RuntimeError('no sandbox') if probe_error else None), patch('mala01.runner.run_bounded',side_effect=[agent,export]) as run, patch('mala01.runner.verify',return_value=verification):
            r=run_attempt(make_task('clamp',1),0,cfg,'/bin/malyutka','/bin/bwrap',pathlib.Path(td)); self.assertTrue((pathlib.Path(td)/'clamp-1-r000/result.json').exists())
            if probe_error: run.assert_not_called()
            return r
    def test_pass(self):
        r=self.attempt(proc(),proc(out=json.dumps(fake_record()).encode()),{'functional_pass':True}); self.assertTrue(r['operational_pass']); self.assertTrue(r['evaluable'])
    def test_halt_correct_patch(self):
        r=self.attempt(proc(code=4),proc(out=json.dumps(fake_record()).encode()),{'functional_pass':True}); self.assertFalse(r['operational_pass']); self.assertTrue(r['functional_pass'])
    def test_unresolved(self):
        t=fake_record(); t['stats']['unresolved']=1; t['stats']['actions']=1; t['actions']=[{'state':'UNKNOWN_OUTCOME'}]
        r=self.attempt(proc(),proc(out=json.dumps(t).encode()),{'functional_pass':True}); self.assertFalse(r['operational_pass']); self.assertFalse(r['evaluable'])
    def test_probe_fail_closed(self):
        r=self.attempt(proc(),proc(),{},True); self.assertFalse(r['operational_pass']); self.assertEqual(r['status'],'infrastructure_error')
    def test_bounded_process_timeout(self):
        import sys,os
        r=run_bounded([sys.executable,'-c','import time; time.sleep(5)'],'/tmp',{'PATH':os.defpath},0.1); self.assertTrue(r['timeout'])

if __name__=='__main__': unittest.main()
