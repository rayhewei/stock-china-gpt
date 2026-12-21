import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import agents
import snapshots
import supervisor as s


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.slot = dt.datetime(2026,12,21,16,30,tzinfo=agents.SHANGHAI)

    def test_recovery(self):
        def tick(minutes,previous=None,running=False,pending=True):
            return s.recovery(self.slot+dt.timedelta(minutes=minutes),self.slot,
                              ['quant'] if pending else [],running,previous or {})
        for r in (tick(3),tick(12,running=True),tick(13,pending=False),tick(240)):
            self.assertFalse(r['restart'])
        first = tick(12)
        self.assertTrue(first['restart'])
        self.assertFalse(tick(20,first)['restart'])
        second = tick(27,first)
        self.assertTrue(second['restart'])
        self.assertFalse(tick(60,second)['restart'])

    def test_snapshot(self):
        p = self.home/'plan.json'
        out = self.home/'out'
        out.mkdir()
        state = dict(snapshot=dict(asof='2026-12-18'))
        agents.save(p,state)
        api = SimpleNamespace(HERE=self.home)
        agents.save(out/'summary.json',dict(asof='2026-12-21',total=100,coverage=94))
        with self.assertRaises(RuntimeError):
            snapshots.current(api,p,state)
        self.assertTrue(p.exists())
        agents.save(out/'summary.json',dict(asof='2026-12-21',total=100,coverage=100))
        self.assertEqual(snapshots.current(api,p,dict(state,complete=True))['complete'],True)
        self.assertEqual(snapshots.current(api,p,state),{})
        self.assertEqual(s.read(next((self.home/'superseded').glob('*.json'))),state)

    def test_controls(self):
        safe = dict(workers=2,gpu='gru120',parallel=1,brief='test')
        for bad in [dict(workers=5),dict(workers=True),dict(parallel=0),dict(gpu='unknown')]:
            with self.assertRaises(ValueError):
                s.validate('resource_manager',dict(safe,**bad))
        self.assertEqual(s.validate('resource_manager',dict(safe,approve=True,threshold=0)),safe)
        with self.assertRaises(ValueError):
            s.validate('organization_architect',dict(brief='duplicate',director='volume',gap_analyst='volume'))

    def test_reviews_and_rotation(self):
        answers = dict(performance_auditor={},chief_supervisor=dict(focus='volatility'),
            organization_architect=dict(director='breakout',gap_analyst='volume'),
            operations_manager=dict(priority='quant'),resource_manager=dict(workers=2,parallel=1,gpu='gru120'))
        def reply(role,*args):
            return json.dumps(dict(answers[role],brief='review'))
        with patch.multiple(s,HOME=self.home,PLAN=self.home/'plan.json'),patch.multiple(
                agents,HERE=self.home,MEM=self.home),patch.object(s,'resources',return_value={}),patch.object(
                agents,'ask',side_effect=reply) as ask:
            for _ in range(2):
                self.assertEqual(s.manage(self.slot,dict(pending=[])),{})
            self.assertEqual(ask.call_count,5)
            s.manage(self.slot+dt.timedelta(hours=1),dict(pending=[]))
            self.assertEqual(ask.call_count,6)
            answers['organization_architect']['director']='liquidity'
            s.manage(self.slot+dt.timedelta(days=7),dict(pending=[]))
            last = sorted((self.home/'organization').glob('*.json'))[-1]
            self.assertEqual(s.read(last)['retired'],{'director':'breakout'})
            self.assertEqual(s.read(s.PLAN)['director'],'liquidity')

    def test_pending_review(self):
        r = dict(complete=True,decision='deferred',**{k:1 for k in s.TRACKS['discovery'].split()})
        self.assertEqual(s.missing('discovery',r),[])
        r['sources']=['example']
        self.assertIn('reviewer',s.missing('discovery',r))
        self.assertIn('engineer',s.missing('quant',{}))

    def test_quota_backoff(self):
        with patch.multiple(s,HOME=self.home,PLAN=self.home/'plan.json'),patch.multiple(
                agents,HERE=self.home,MEM=self.home),patch.object(s,'resources',return_value={}),patch.object(
                agents,'ask',side_effect=RuntimeError('usage limit')) as ask:
            for delta in [0,15]:
                self.assertEqual(len(s.manage(self.slot+dt.timedelta(minutes=delta),dict(pending=[]))),5)
            self.assertEqual(ask.call_count,1)
            self.assertEqual(len(s.read(s.PLAN)['degraded']),5)
