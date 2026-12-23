"""Offline scheduling, workload accounting and equal-productivity routing checks."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import agents
import dispatch
from collaboration import discussion, improvement


class DispatchTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.receipts = self.root/'state'/'supervisor'/'dispatch'
        self.calls = []
        self.stub(patch.multiple(agents,HERE=self.root,MEM=self.root/'memory',ROOT=self.root))
        self.stub(patch.object(dispatch.traceback,'print_exc'))

    def stub(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def read(self):
        return json.loads((self.receipts/'latest.json').read_text(encoding='utf8'))

    def wire(self):
        self.stub(patch('organization.snapshot',return_value='2026-12-23'))
        self.departments = self.stub(patch('organization.daily',
            side_effect=lambda api,only: self.calls.append(only)))
        for target,name in [('promotion.review','promotion'),('vision.daily','vision'),
                            ('agents.cycle','quant'),('agents.candle_cycle','candles'),
                            ('discovery.daily','discovery'),('synthesis.daily','synthesis')]:
            self.stub(patch(target,side_effect=lambda *args,track=name: self.calls.append(track)))
        self.sync = self.stub(patch.object(discussion,'sync'))
        self.board = self.stub(patch.object(discussion,'cycle'))

    def test_all_priorities_keep_prerequisites_and_every_track_once(self):
        tracks = {'failure','ten','validation','alternative','quant','candles','discovery','synthesis','vision'}
        for requested in [*sorted(tracks),None,'unrecognized']:
            with self.subTest(requested=requested):
                order = dispatch.order(requested)
                self.assertEqual(order[0],'promotion')
                self.assertCountEqual(order[1:],tracks)
                self.assertLess(order.index('failure'),order.index('ten'))
                self.assertLess(order.index('ten'),order.index('validation'))
                for needed in ('quant','candles','discovery'):
                    self.assertLess(order.index(needed),order.index('synthesis'))
                if requested in ('validation','ten'):
                    self.assertEqual(order[1:4],['failure','ten','validation'])
                elif requested=='synthesis':
                    self.assertCountEqual(order[1:4],['quant','candles','discovery'])
                    self.assertEqual(order[4],'synthesis')
                elif requested in tracks:
                    self.assertEqual(order[1],requested)
        self.assertEqual(dispatch.order('unrecognized'),dispatch.order(None))

    def test_research_dispatches_quant_before_departments_and_records_actual_order(self):
        self.wire()
        agents.research(dict(priority='quant'))
        record = self.read()
        self.assertEqual(self.calls[:2],['promotion','quant'])
        self.assertEqual(self.calls,dispatch.order('quant'))
        self.assertEqual(self.calls,[r['track'] for r in record['runs']])
        self.assertEqual(record['order'],self.calls)
        self.assertEqual(record['owner'],'operations_manager')
        self.assertEqual(record['requested'],'quant')
        self.assertTrue(record['complete'])
        self.assertFalse(record['unstarted'])
        self.assertTrue(all(r['state']=='returned' and r['seconds']>=0 for r in record['runs']))
        self.assertCountEqual([c.kwargs['only'] for c in self.departments.call_args_list],
                              ['failure','ten','validation','alternative'])
        self.sync.assert_not_called()
        self.board.assert_called_once_with(agents)
        archived = [p for p in self.receipts.glob('*.json') if p.name!='latest.json']
        self.assertEqual(len(archived),1)
        self.assertEqual(json.loads(archived[0].read_text(encoding='utf8')),record)
        self.assertFalse(list(self.receipts.glob('*.tmp')))

    def test_isolated_failure_keeps_other_tracks_and_syncs_without_moderation(self):
        self.wire()
        with patch.object(agents,'candle_cycle',side_effect=ValueError('sensitive hypothesis')):
            with self.assertRaisesRegex(RuntimeError,'Incomplete tracks: candles'):
                agents.research(dict(priority='candles'))
        record = self.read()
        self.assertFalse(record['complete'])
        self.assertIn('vision',self.calls)
        failed = [r for r in record['runs'] if r['state']=='failed']
        self.assertEqual([(r['track'],r['error']) for r in failed],[('candles','ValueError')])
        self.assertNotIn('sensitive hypothesis',json.dumps(record))
        self.sync.assert_called_once_with(agents,'2026-12-23')
        self.board.assert_not_called()

    def test_quota_defers_all_unstarted_jobs(self):
        self.wire()
        with patch.object(agents,'cycle',side_effect=RuntimeError('Usage limit. private detail')):
            with self.assertRaisesRegex(RuntimeError,'Incomplete tracks: quant'):
                agents.research(dict(priority='quant'))
        record = self.read()
        self.assertEqual(record['deferred'],'quota')
        self.assertFalse(record['complete'])
        self.assertEqual(record['unstarted'],dispatch.order('quant')[2:])
        self.assertEqual([r['track'] for r in record['runs']],['promotion','quant'])
        self.assertNotIn('private detail',json.dumps(record))
        self.departments.assert_not_called()
        self.sync.assert_called_once()
        self.board.assert_not_called()

    def test_interrupted_track_is_durable_before_work_begins(self):
        self.wire()
        snapshots = []
        def interrupt():
            snapshots.append(self.read())
            raise KeyboardInterrupt()
        with patch.object(agents,'cycle',side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                agents.research(dict(priority='quant'))
        self.assertEqual(snapshots[0]['runs'][-1]['state'],'started')
        interrupted = self.read()
        self.assertFalse(interrupted['complete'])
        self.assertEqual([r['track'] for r in interrupted['runs']],['promotion','quant'])
        self.assertNotEqual(interrupted['runs'][-1]['state'],'returned')
        self.board.assert_not_called()

    def test_measure_keeps_only_duration_kind_role_and_outcome(self):
        clock = self.stub(patch.object(dispatch,'time'))
        clock.time.return_value = 100
        clock.monotonic.side_effect = [0,1.5,2,4,5,5.5,6,6.25]
        with patch.object(agents,'_answer',side_effect=[
                'secret answer',RuntimeError('usage limit secret'),ValueError('secret observation')]):
            self.assertEqual(agents.ask('reviewer','secret task','secret context'),'secret answer')
            for error in (RuntimeError,ValueError):
                with self.assertRaises(error):
                    agents.ask('reviewer','secret task','secret context')
        with patch.object(agents.subprocess,'run') as child:
            agents.model_job('gpu_ten.py','ten')
            child.assert_called_once()
        with closing(sqlite3.connect(self.root/'state'/'supervisor'/'usage.db')) as db:
            self.assertEqual([r[1] for r in db.execute('PRAGMA table_info(usage)')],
                             ['stamp','role','kind','seconds','outcome'])
            self.assertEqual(db.execute('SELECT * FROM usage ORDER BY rowid').fetchall(),[
                (100,'reviewer','llm',1.5,'ok'),(100,'reviewer','llm',2,'quota'),
                (100,'reviewer','llm',.5,'ValueError'),(100,'ten','gpu_job',.25,'ok')])

    def test_equal_productivity_requires_both_precision_gains_and_stable_coverage(self):
        def round_result(arm,p5=.3,p10=.4,c5=.2,c10=.1):
            scores = {'5':dict(precision=p5,coverage=c5),'10':dict(precision=p10,coverage=c10)}
            return dict(arm=arm,outcome=dict(useful=True,state='done',scores=scores))
        for change,expected in [
            (dict(p5=.31,p10=.41),'retained'),
            (dict(p5=.31,p10=.41,c5=.19),'reverted'),
            (dict(p5=.31,p10=.41,c10=.09),'reverted'),
            (dict(p5=.31),'reverted'),(dict(p10=.41),'reverted'),
            (dict(c5=.5,c10=.5),'reverted'),({},'reverted'),
            (dict(p5=.31,p10=float('nan')),'reverted')]:
            with self.subTest(change=change):
                rounds = [round_result('trial',**change),round_result('control'),
                          round_result('trial',**change),round_result('control')]
                self.assertIsNone(improvement.decide(rounds[:3]))
                self.assertEqual(improvement.decide(rounds),expected)
