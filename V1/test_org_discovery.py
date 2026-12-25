"""Use temporary, synthetic operational records. Never call a model or touch the live board."""
import datetime as dt
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch

import brain_memory as memory
from dispatch import write
import org_discovery as d
import organization as org


class Discovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))/'V1'
        self.root.mkdir()
        (self.root.parent/'StockTicker.txt').write_text('SH600006\nSZ002045\n')
        self.api = SimpleNamespace(HERE=self.root,MODEL='unit-test',ask=Mock(side_effect=self.reply))
        self.now = dt.datetime(2026,12,1,18,tzinfo=memory.ZONE)
        self.home = d.home(self.root)
        self.metrics = dict(close_plan_roles=10,close_distinct_registrations_reviewed=3,close_completed_handoffs=0)
        self.enterContext(patch('org_signals.observe',side_effect=lambda *args:dict(self.metrics)))
        self.idea = dict(title='Detect repeated work',kind='handoff',owner='quant',partner='ten_quant',
                         change='Share recent tasks',hypothesis='Avoid redundant tests',
                         evidence='Three tests',metric='close_distinct_registrations_reviewed',direction='increase',
                         min_delta=1,stop='Stop unless distinct tests increase by one.')
        self.review = dict(approve=True,reason='A reversible and measurable operational change.')
        self.day(0)

    def day(self,n):
        self.now += dt.timedelta(days=n)
        self.close = self.now.date().isoformat()
        for h,s in [(5,''),(10,'10d15')]:
            write(self.root/'out'/s/'summary.json',
                  dict(asof=self.close,total=2,coverage=2,horizon=h,threshold_pct=h+5))
        write(self.root/'out/context/summary.json',dict(asof=self.close))

    def reply(self,role,task,context):
        if role==d.CHIEF:
            return json.dumps(self.idea)
        self.assertEqual(role,d.REVIEWER)
        self.assertEqual(json.loads(context)['proposal']['status'],'proposed')
        return json.dumps(self.review)

    def run_tick(self):
        return d.tick(self.api,self.now)

    def test_once_per_close_reviewer_and_duplicate(self):
        self.assertEqual(self.run_tick()['proposals'][0]['status'],'queued')
        self.assertEqual(self.run_tick()['observations'],1)
        self.assertEqual(self.api.ask.call_count,2)
        self.day(1)
        self.idea['title'] = 'New title'
        self.idea['change'] = 'Different words, same intervention'
        data = self.run_tick()
        self.assertEqual(data['proposals'][1]['status'],'duplicate')
        self.assertEqual(data['deployment']['arm'],'control')
        self.assertEqual(self.api.ask.call_count,3)
        self.assertEqual(json.loads(self.api.ask.call_args.args[2])['prior'][0]['status'],'testing')
        with d._db(self.root) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM posts').fetchone()[0],1)

    def test_veto_and_abstention(self):
        self.review['approve'] = False
        self.assertEqual(self.run_tick()['proposals'][0]['status'],'declined')
        self.day(1)
        self.idea = dict(abstain='Not enough evidence')
        data = self.run_tick()
        self.assertIsNone(data['active'])
        self.assertIn('Not enough evidence',data['next_action'])
        self.assertEqual(len(data['proposals']),1)
        with d._db(self.root) as db:
            self.assertFalse(db.execute('SELECT 1 FROM posts').fetchone())

    def test_engineering_stays_manual(self):
        self.idea.update(kind='engineering',partner='',owner=d.CHIEF,change='Measure abandoned requests')
        p = self.run_tick()['proposals'][0]
        self.assertEqual(p['status'],'engineering')
        with d._db(self.root) as db:
            value = db.execute("SELECT value FROM steps WHERE token LIKE 'improve/engineering/%'").fetchone()
            self.assertEqual(json.loads(value[0])['post'],p['post'])
        self.day(1)
        self.assertIsNone(self.run_tick()['active'])

    def test_rejects_invalid_proposals(self):
        ev = dict(day=self.close,eligible=d._available(self.root),metrics=self.metrics)
        for error in (dict(owner='failure_analyst'),dict(owner='chief_supervisor'),dict(kind='shell'),
                      dict(partner='engineer'),dict(metric='accuracy'),dict(direction='decrease'),
                      dict(min_delta=True),dict(min_delta=float('nan')),dict(min_delta=-1),
                      dict(partner='reviewer'),dict(partner='market'),dict(kind='priority')):
            with self.subTest(error=error),self.assertRaises(ValueError):
                d.proposal(dict(self.idea,**error),ev)

    def test_retry_strict_vote_and_interrupted_checkpoint(self):
        self.review['approve'] = 'true'
        self.assertEqual(self.run_tick()['proposals'][0]['status'],'proposed')
        self.run_tick()
        self.assertEqual(self.api.ask.call_count,2)
        self.now += dt.timedelta(minutes=31)
        self.review['approve'] = True
        self.assertEqual(self.run_tick()['proposals'][0]['status'],'queued')
        self.assertEqual(self.api.ask.call_count,3)
        self.day(1)
        self.api.ask.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_tick()
        self.run_tick()
        self.assertEqual(self.api.ask.call_count,4)
        self.now += dt.timedelta(minutes=31)
        self.api.ask.side_effect = RuntimeError('no response')
        self.run_tick()
        self.now += dt.timedelta(minutes=31)
        self.assertIn('exhausted',self.run_tick()['next_action'])
        self.assertEqual(self.api.ask.call_count,5)

    def test_hold_coverage_and_time(self):
        self.home.mkdir(parents=True)
        hold = self.home/'PAUSE'
        hold.touch()
        self.assertEqual(self.run_tick()['state'],'paused')
        hold.unlink()
        write(self.home.parent/'quota.json',dict(retry_after=self.now.timestamp()+15))
        self.assertEqual(self.run_tick()['state'],'paused')
        self.now += dt.timedelta(minutes=1)
        write(self.home.parent/'quota.json',dict(retry_after=0))
        write(self.root/'out/context/summary.json',dict(asof='2026-11-30'))
        self.assertEqual(self.run_tick()['state'],'waiting')
        self.day(0)
        write(self.root/'out/summary.json',dict(asof=self.close,total=10,coverage=2))
        self.assertEqual(self.run_tick()['state'],'waiting')
        self.day(0)
        for delay in [-1,6]:
            self.assertEqual(d.tick(self.api,self.now+dt.timedelta(days=delay))['state'],'waiting')
        self.assertEqual(d.tick(self.api,self.now.replace(hour=14))['state'],'waiting')
        self.api.ask.assert_not_called()

    def test_exclusive_writer(self):
        self.home.mkdir(parents=True)
        conn = sqlite3.connect(self.home/'lock.db')
        self.addCleanup(conn.close)
        conn.execute('BEGIN IMMEDIATE')
        self.assertEqual(self.run_tick()['state'],'scanning')
        self.api.ask.assert_not_called()

    def test_partial_close_collects_first(self):
        self.metrics['close_plan_roles'] = 0
        self.run_tick()
        self.api.ask.assert_not_called()
        self.now += dt.timedelta(hours=1)
        self.assertEqual(self.run_tick()['observations'],1)
        self.assertEqual(self.api.ask.call_count,2)

    def simulate(self, scores, expose=True):
        self.run_tick()
        self.idea = dict(abstain='No additional action')
        for value in scores:
            self.day(1)
            self.metrics['close_distinct_registrations_reviewed'] = value
            summary = self.run_tick()
            self.assertEqual(summary['deployment']['day'],self.close)
            if expose:
                with patch('org_discovery.time.time',return_value=self.now.timestamp()+1):
                    d.record(self.root,summary['deployment'])
                self.now += dt.timedelta(minutes=15)
            self.assertEqual(self.run_tick()['deployment'],summary['deployment'])
        self.day(1)
        return self.run_tick()['proposals'][0]

    def test_pairs_probation_lease(self):
        p = self.simulate([2,3,4,3,4,5,4,4,4,4])
        self.assertEqual(p['status'],'expired')
        self.assertEqual(p['effect'],1)
        self.assertEqual(org.read(self.home/'summary.json')['track_record']['passed_probation'],1)
        self.assertEqual([x['arm'] for x in p['results']],list(d.ARMS)+['followup']*6)
        self.assertNotIn('deployment',p)

    def test_rollback_even_if_average_positive(self):
        self.assertEqual(self.simulate([2,8,2,3])['status'],'rolled_back')

    def test_rollback_after_retention(self):
        self.assertEqual(self.simulate([2,3,3,2,3,4,2])['status'],'rolled_back')

    def test_missing_execution_never_scores(self):
        p = self.simulate([12],False)
        self.assertEqual(p['status'],'inconclusive')
        self.assertFalse(p['results'][0]['exposed'])

    def test_missing_measurement_never_scores(self):
        p = self.simulate([None])
        self.assertEqual(p['status'],'inconclusive')
        self.assertIsNone(p['results'][0]['value'])

    def test_turn_after_the_last_sample_is_not_measured(self):
        self.run_tick()
        self.day(1)
        deploy = self.run_tick()['deployment']
        with patch('org_discovery.time.time',return_value=self.now.timestamp()+60):
            d.record(self.root,deploy)
        self.day(1)
        self.assertEqual(self.run_tick()['proposals'][0]['status'],'inconclusive')

    def test_approval_cannot_overrule_hold_mid_review(self):
        def ask(role,*args):
            if role==d.REVIEWER:
                (self.home/'PAUSE').touch()
            return self.reply(role,*args)
        self.api.ask.side_effect = ask
        data = self.run_tick()
        self.assertEqual(data['state'],'paused')
        self.assertNotIn('post',data['proposals'][0])
        (self.home/'PAUSE').unlink()
        self.assertEqual(self.run_tick()['proposals'][0]['status'],'queued')
        self.assertEqual(self.api.ask.call_count,2)

    def test_handoff_contains_no_plan_text(self):
        self.simulate([1])
        deploy = org.read(self.home/'summary.json')['deployment']
        self.assertEqual(deploy['arm'],'trial')
        job = dict(organization_trial=deploy)
        self.assertIsNone(d.attach(self.root,self.close,job,{}))
        with memory.connect(self.root) as db:
            for date in ['2026-12-01',self.close,'2026-12-08']:
                db.execute("INSERT INTO sessions(role,asof,plan,reflection) VALUES(?,?,?,?)",
                    ('ten_quant',date,json.dumps(dict(goal='SECRET',action=dict(tool='test'))),'SECRET'))
        context = {}
        self.assertEqual(d.attach(self.root,self.close,job,context),deploy)
        self.assertEqual(context,dict(peer_tool_history=dict(role='ten_quant',completed_tools={'test':1})))

    def test_automatic_turn_receives_peer_context_and_records_execution(self):
        import brains
        self.simulate([1])
        with memory.connect(self.root) as db:
            db.execute("INSERT INTO sessions(role,asof,plan,reflection) VALUES(?,?,?,?)",
                       ('ten_quant','2026-12-01',json.dumps(dict(action=dict(tool='test'))),'{}'))
        plan = dict(goal='Compare a different filter',expected='Higher precision',falsifier='No improvement',
                    action=dict(tool='test',spec=dict(horizon=5,stress='late',filters=['fundamental'])))
        self.api.ask.reset_mock()
        self.api.ask.side_effect = [json.dumps(plan),json.dumps(dict(decision='revise',recipient=None,
                                   lesson='Weak evidence in this sample',next='Change the test window'))]
        with (patch.object(memory,'ORDER',('quant','ten_quant')),
              patch('brain_memory.time.time',return_value=self.now.timestamp()+10),
              patch.object(brains,'planning_context',return_value={}),
              patch.object(brains.policy,'check',return_value=dict(allowed=True)),
              patch.object(brains,'observe',return_value=dict(summary={},result={}))):
            result = brains.turn(self.api)
        self.assertEqual(result['state'],'complete')
        role,task,context = self.api.ask.call_args_list[0].args
        self.assertEqual(role,'quant')
        self.assertIn('peer_tool_history',task)
        self.assertEqual(json.loads(context)['peer_tool_history']['completed_tools'],dict(test=1))
        event = org.read(self.home/'exposures'/(self.close+'.json'))
        self.assertEqual(event['arm'],'trial')
        self.assertGreater(event['recorded_at'],event['stamp'])

    def test_priority_never_passes_older_roles_or_manual_turns(self):
        self.idea.update(kind='priority',partner='',metric='plan_position.quant',direction='decrease')
        self.metrics['plan_position.quant'] = 8
        self.simulate([1])
        old = ['engineer','ten_quant','quant']
        prev = dict(engineer='2026-12-01',ten_quant='2026-12-02',quant='2026-12-02')
        now = self.now.timestamp()
        order,deployment = d.assign(self.root,self.close,old,prev,now)
        self.assertEqual(order,['engineer','quant','ten_quant'])
        self.assertEqual(deployment['arm'],'trial')
        self.assertEqual(d.assign(self.root,self.close,old,prev,now+5401),(old,None))
        write(self.home.parent/'oversight.json',dict(asof=self.close,priority=['ten_quant']))
        self.assertEqual(d.assign(self.root,self.close,old,prev,now),(old,None))
        write(self.home.parent/'oversight.json',dict(asof=self.close,priority=[]))
        with memory.connect(self.root) as db:
            db.execute("INSERT INTO calls VALUES(?,?,?,?,?)",(self.close,'quant',self.close,'plan',now-10))
            self.assertEqual(d.assign(self.root,self.close,old,prev,now,db),(old,None))
        with patch('brain_memory.time.time',return_value=now):
            job = memory.claim(self.root,self.close,'test','quant')
            self.assertIsNone(job['organization_trial'])
        (self.home/'PAUSE').touch()
        self.assertEqual(d.assign(self.root,self.close,old,prev,now),(old,None))
