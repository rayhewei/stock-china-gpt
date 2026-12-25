"""End-to-end accounting with temporary, deliberately sparse forward records."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agents
import brain_memory as memory
from collaboration import board
import dispatch
import organization
import portfolio
import supervisor


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = dt.datetime.now(memory.ZONE)
        self.day = self.now.date().isoformat()
        self.home = self.root/'state'/'supervisor'
        self.forward = self.root/'out'/'forward'/'summary.json'
        dispatch.write(self.root/'out'/'summary.json',dict(asof=self.day))
        self.data = dict(asof=self.day,capture={h:dict(base=self.now.isoformat()) for h in ('5','10')})
        self.data.update({h:dict(breakout=dict(n=None,pending=50)) for h in ('5','10')})
        dispatch.write(self.forward,self.data)

    def build(self):
        with patch.object(portfolio.policy,'readiness', return_value={}):
            return portfolio.build(self.root,dt.datetime.now(memory.ZONE))

    def test_ml_requests_do_not_count_as_measured_or_reproduced(self):
        role = 'catboost_researcher'
        job = memory.claim(self.root,self.day,'fixture',role=role)
        trial = dict(tool='ml_trial',horizon=5,code='SZ300829',family='catboost',variant=0)
        memory.save(self.root,job,'plan',dict(action=trial))
        memory.save(self.root,job,'observation',dict(summary=dict(available=True,state='pending')))
        memory.save(self.root,job,'reflection',dict(decision='abstain'))
        data = self.build()
        row = next(r for r in data['roster'] if r['role']==role)
        self.assertEqual((row['ml_requests'],row['closed'],row['measured'],row['reproduced']),(1,1,0,0))
        self.assertEqual(data['duties'][role],organization.ML_TASKS[role])

    def test_scorecard_receipts_private_reviews_and_accounting(self):
        dispatch.write(self.root/'memory'/'validation'/(self.day+'.json'),dict(complete=True,
            **{role:dict(approve=False,reason='confidential') for role in organization.AUDITS}))
        job = memory.claim(self.root,self.day,'fake',role='director')
        memory.charge(self.root,job,'plan')
        with dispatch.measure(self.root,'director','autonomous'):
            pass
        with dispatch.measure(self.root,'vision','gpu_job'):
            pass
        with self.assertRaises(RuntimeError),dispatch.measure(self.root,'director','llm'):
            raise RuntimeError('usage limit')
        data = self.build()
        self.assertTrue(data['forward']['ready'])
        self.assertEqual(data['forward']['settled'],{'5':0,'10':0})
        self.assertEqual(len(data['roster']),48)
        self.assertEqual(set(data['allocation']),set(board.ROLES))
        rows = {r['role']:r for r in data['roster']}
        self.assertEqual((rows['director']['calls'],rows['director']['quota']),(2,1))
        self.assertIn('vision',data['gpu_job_seconds'])
        self.assertEqual((rows['reviewer']['audit_checks'],rows['reviewer']['audit_errors']),(1,0))
        self.assertNotIn('confidential',json.dumps(data))
        self.assertTrue((self.home/'weekly'/self.now.strftime('%G-W%V.json')).exists())
        self.assertEqual(organization.read(self.home/'portfolio.json'),data)
        dispatch.write(self.forward,dict(self.data,asof='2020-01-01'))
        stale = self.build()
        self.assertFalse(stale['forward']['ready'])
        self.assertIsNone(stale['forward']['settled']['5'])

    def test_board_credit_and_unmatched_controls(self):
        location = self.root/'state'/'collaboration'/'messages.db'
        with board.connect(location) as db:
            pid = board.post(db,'quant',self.day,'experiment-requests','Plan','ref')
            db.execute("INSERT INTO tasks(token,asof,request,status) VALUES(?,?,?,'done')",('abc',self.day,pid))
        sample = dict(closes=30,last_close=self.day,n=150,wins=30)
        self.data['5'].update(board_abc=sample,board_abc_control=dict(sample,n=400))
        self.data['board'] = {'5':{'board_abc':dict(status='measured',delta=.02,change95=[.01,.03],coverage=.375)}}
        dispatch.write(self.forward,self.data)
        report = self.build()
        self.assertEqual(report['allocation'][0],'quant')
        self.assertEqual(report['candidates'][0]['n'],150)
        self.assertEqual(report['candidates'][1]['state'],'waiting')
        self.data['5']['board_abc_control']['last_close'] = '2020-10-10'
        dispatch.write(self.forward,self.data)
        stale = self.build()
        self.assertEqual(stale['candidates'][0]['state'],'mismatch')
        self.assertNotEqual(stale['allocation'][0],'quant')

    def test_chief_priorities_and_fair_rotation(self):
        base = dict(brief='test',focus='regime')
        for bad in (['reviewer'],['director']*2,['unknown'],['chief_supervisor'],['experiment']):
            self.assertNotIn('leads',supervisor.validate('chief_supervisor',dict(base,leads=bad)))
        plan = supervisor.validate('chief_supervisor',dict(base,leads=['quant']))
        dispatch.write(self.home/'plan.json',dict(plan,time=self.now.isoformat()))
        self.assertEqual(self.build()['allocation'][0],'quant')
        self.assertEqual(memory.claim(self.root,self.day,'fake')['role'],'quant')
        with memory.connect(self.root) as db:
            db.execute("UPDATE sessions SET owner=NULL,expires=0,reflection='{}'")
        next_day = (self.now.date()+dt.timedelta(days=1)).isoformat()
        self.assertNotEqual(memory.claim(self.root,next_day,'fake')['role'],'quant')

    def test_preregistration_cannot_be_changed_by_retry(self):
        role = memory.claim(self.root,self.day,'fake','director')
        row = memory.preregister(self.root,role,dict(goal='first'),dict(allowed=False))
        again = memory.preregister(self.root,role,dict(goal='first'),dict(allowed=True))
        self.assertEqual(row,again)
        self.assertFalse(again['gate']['allowed'])
        with self.assertRaises(ValueError):
            memory.preregister(self.root,role,dict(goal='second'),dict(allowed=True))

    def test_surviving_worker_blocks_duplicate_and_releases_on_failure(self):
        self.assertFalse(dispatch.busy(self.root))
        with self.assertRaisesRegex(RuntimeError,'interrupted'):
            with dispatch.worker(self.root) as first:
                self.assertTrue(first)
                self.assertTrue(dispatch.busy(self.root))
                with dispatch.worker(self.root) as second:
                    self.assertFalse(second)
                raise RuntimeError('interrupted')
        self.assertFalse(dispatch.busy(self.root))

    def test_supervisor_wires_weekly_feedback_before_review(self):
        menu = dict(performance_auditor={},chief_supervisor=dict(focus='regime'),
                    organization_architect=dict(director='regime',gap_analyst='volume'),
                    resource_manager=dict(workers=1,parallel=1,gpu='gru120'),operations_manager=dict(priority='quant'))
        def reply(role,task,context):
            self.assertIn('portfolio',json.loads(context))
            return json.dumps(dict(menu[role],brief='test'))
        health = {'pending':[]}
        with patch.multiple(supervisor,HOME=self.home,PLAN=self.home/'plan.json'),patch.multiple(
                agents,HERE=self.root,MEM=self.root/'memory'),patch.object(supervisor,'resources',return_value={}),patch.object(
                agents,'ask',side_effect=reply),patch.object(supervisor,'board_status',return_value={}):
            self.assertEqual(supervisor.manage(self.now,health),{})
        self.assertTrue(health['portfolio']['forward_ready'])
        self.assertEqual(organization.read(self.home/'plan.json')['priority'],'quant')
