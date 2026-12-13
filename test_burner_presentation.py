import unittest, tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
from command_safety import BurnerCommandGuard
from burner_presentation import classify

class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc)
        self.snapshot={'connected':True,'timestamp':self.now.isoformat(),'values':{'mode':'Stopped','alarm':'ok','boiler_temp':'70','boiler_temp_set':'75','boiler_temp_diff_down':'8'},'errors':{}}
        self.snapshot['values'].update(timer_heating_period='00;00',timer_hotwater_period='00;00')
        self.pending={'action':'start','stage':'accepted','detail':'OK','before_mode':'Shut off','created_at':(self.now-timedelta(seconds=40)).isoformat(),'observe_after':(self.now-timedelta(seconds=20)).isoformat()}
        self.command={'blocked':True,'pending':self.pending}
        self.control={'verified':True,'allows_heat':True,'timestamp':self.now.isoformat()}
    def result(self): return classify(self.snapshot,self.command,self.control,self.now)
    def test_high_temperature_verified_wait(self):
        result=self.result(); self.assertEqual(result['state'],'waiting_heat');self.assertEqual(result['start_threshold'],67);self.assertTrue(result['blocked'])
    def test_temperature_fall_never_implies_ignition(self):
        self.snapshot['values']['boiler_temp']='67';self.assertEqual(self.result()['state'],'accepted')
    def test_delayed_start_and_real_running(self):
        self.snapshot['values']['mode']='Starting 1';self.assertEqual(self.result()['state'],'starting')
        self.snapshot['values']['mode']='Running';self.assertEqual(self.result()['state'],'active')
    def test_active_stop_or_unknown_control_prevents_wait(self):
        self.control['allows_heat']=False;self.assertNotEqual(self.result()['state'],'waiting_heat')
        self.control={};self.assertNotEqual(self.result()['state'],'waiting_heat')
    def test_invalid_sensor_data(self):
        for value in ('nan','inf','','-99'):
            self.snapshot['values']['boiler_temp']=value;self.assertNotEqual(self.result()['state'],'waiting_heat')
    def test_timeout_and_stale_state(self):
        self.snapshot['connected']=False;self.assertEqual(self.result()['state'],'unknown')
        self.snapshot['connected']=True;self.snapshot['timestamp']=(self.now-timedelta(seconds=121)).isoformat();self.assertEqual(self.result()['state'],'unknown')
    def test_ack_without_effect_evidence_is_insufficient(self):
        del self.pending['before_mode'];self.assertNotEqual(self.result()['state'],'waiting_heat')
    def test_controller_timer_prevents_wait(self):
        self.snapshot['values']['timer_heating_period']='01;00';self.assertNotEqual(self.result()['state'],'waiting_heat')
    def test_alarm_prevents_wait(self):
        self.snapshot['values']['alarm']='Ignition failed';self.assertNotEqual(self.result()['state'],'waiting_heat')
    def test_restart_preserves_pending_even_when_wait_verified(self):
        with tempfile.TemporaryDirectory() as d:
            guard=BurnerCommandGuard(Path(d)/'guard.json');guard._save(self.pending)
            restarted=BurnerCommandGuard(guard.path)
            command=restarted.status(self.snapshot,self.now,reconcile=True)
            self.assertEqual(classify(self.snapshot,command,self.control,self.now)['state'],'waiting_heat')
            self.assertIsNotNone(BurnerCommandGuard(guard.path).pending)

class LiveEndpointTests(unittest.TestCase):
    def test_live_returns_presentation_with_same_snapshot(self):
        import ast, copy, threading, types
        from unittest.mock import Mock
        root=Path(__file__).resolve().parent
        tree=ast.parse((root/'woody_monitor.py').read_text())
        function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='live')
        function.decorator_list=[]
        now=datetime.now(timezone.utc)
        snapshot={'connected':True,'timestamp':now.isoformat(),'values':{'mode':'Running'},'errors':{}}
        scope=dict(copy=copy,state_lock=threading.RLock(),controller_state_snapshot=lambda:snapshot,
                   burner_command_guard=types.SimpleNamespace(status=lambda s:{'pending':None,'blocked':False}),
                   heating_runtime=types.SimpleNamespace(lock=threading.RLock(),last_decision=None),
                   get_low_pellet_alarm_state=lambda:{},live_data=snapshot)
        exec(compile(ast.Module(body=[function],type_ignores=[]),'<live endpoint>','exec'),scope)
        result=scope['live']()
        self.assertEqual(result['burner_presentation']['state'],'active')
        self.assertEqual(result['timestamp'],snapshot['timestamp'])
        self.assertEqual(result['values'],snapshot['values'])
        status=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='status')
        self.assertFalse(any(isinstance(n,ast.Name) and n.id in ('presentation','snapshot') for n in ast.walk(status)))

if __name__=='__main__': unittest.main()
