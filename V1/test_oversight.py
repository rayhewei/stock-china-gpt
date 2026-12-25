"""Supervisor tests use temporary close reports and independent research ledgers."""
from contextlib import closing
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dispatch
import oversight as o
import research_policy
import supervisor
import ticker_ml
from collaboration import board,dashboard


class OversightTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)/'V1'
        self.root.mkdir()
        self.now = dt.datetime(2026,12,25,10,30,tzinfo=ticker_ml.SHANGHAI)
        self.day = '2026-12-24'
        self.folder = ticker_ml.state(self.root)
        self.folder.mkdir(parents=True)
        (self.root.parent/'StockTicker.txt').write_text('SH600006\nSZ002045\n')
        self.reports = {}
        for h,s in ((5,''),(10,'10d15')):
            self.reports[h] = self.root/'out'/s/'summary.json'
            dispatch.write(self.reports[h],dict(total=2,coverage=2,asof=self.day,horizon=h,threshold_pct=h+5,
                                               alerts=0,alert_pairs=0,corroborated=0,historical_examples=[]))
        dispatch.write(self.root/'out'/'context'/'summary.json',dict(asof=self.day))
        self.snapshot = dict(asof=self.day,readiness=dict(horizons={
            '5':dict(ready=True,filters=dict(industry=0,fundamental=0)),
            '10':dict(ready=True,filters=dict(industry=0,fundamental=23))}))
        self.audit = dict(decisions=dict(quant=dict(incomplete=4),candles=dict(incomplete=1)))

    def test_workload_takes_the_real_close(self):
        item = dict(time=self.now.isoformat(),asof=self.day)
        self.assertTrue(research_policy.workload_current(item,self.day))
        self.assertFalse(research_policy.workload_current(item,'2026-12-25'))
        self.assertTrue(research_policy.workload_current(dict(time=self.now.isoformat()),'2026-12-25'))

    def test_malformed_worker_retries_only_when_idle_and_bounded(self):
        (self.folder/'last_batch.json').write_bytes(b'\0'*48)
        self.assertFalse(o.worker_health(self.root,self.now)['restart'])
        first = o.worker_health(self.root,self.now,True)
        self.assertTrue(first['restart'])
        busy = o.worker_health(self.root,self.now+dt.timedelta(minutes=15),True,first)
        self.assertFalse(busy['restart'])
        second = o.worker_health(self.root,self.now+dt.timedelta(minutes=30),True,busy)
        self.assertTrue(second['restart'])
        self.assertFalse(o.worker_health(self.root,self.now+dt.timedelta(hours=1),True,second)['restart'])
        (self.folder/'PAUSE').touch()
        paused = o.worker_health(self.root,self.now,True)
        self.assertEqual((paused['state'],paused['restart']),('paused',False))

    def test_dont_restart_busy_or_complete_worker(self):
        dispatch.write(self.folder/'last_batch.json',dict(state='running',updated=self.now.isoformat()))
        self.assertFalse(o.worker_health(self.root,self.now,True)['restart'])
        self.assertTrue(o.worker_health(self.root,self.now+dt.timedelta(minutes=20),True)['restart'])
        dispatch.write(self.folder/'last_batch.json',dict(state='complete',asof=self.day,updated=self.now.isoformat()))
        dispatch.write(self.root/'out'/'ticker_ml'/'summary.json',dict(asof=self.day,total=2,
            horizons={'5':dict(processed=2),'10':dict(processed=2)}))
        self.assertEqual(o.worker_health(self.root,self.now+dt.timedelta(hours=1),True)['state'],'finished')

    def test_missing_coverage_and_horizon_disagreement_fail_closed(self):
        dispatch.write(self.reports[5],dict(asof=self.day,coverage=1,total=2,horizon=5,threshold_pct=10))
        self.assertFalse(o.worker_health(self.root,self.now,True)['restart'])
        with self.assertRaises((ValueError,RuntimeError)):
            o.refresh(self.root,self.now,self.snapshot,self.audit,{})

    def test_incident_review_bounded_and_non_authoritative(self):
        issues = dict(issues=[dict(key='unreviewed_results')])
        first = supervisor.schedule_review(self.now,False,issues)
        self.assertEqual(first['organization_architect'],
            supervisor.schedule_review(self.now+dt.timedelta(hours=1),True,issues)['organization_architect'])
        self.assertNotEqual(first['organization_architect'],
            supervisor.schedule_review(self.now,False,{})['organization_architect'])
        result = supervisor.validate('chief_supervisor',dict(brief='example',focus='regime',
            test='Freeze the next observation',autorun=True,eligibility=True))
        self.assertEqual(set(result),{'brief','focus','test'})

    def test_independent_horizons_and_exact_ledger(self):
        act = dict(tool='ml_trial',family='lightgbm',horizon=5,variant=1,code='SH600006')
        for role in ('ml_director','lightgbm_researcher'):
            self.assertEqual(ticker_ml.request(self.root,self.day,role,act)['state'],'queued')
        ticker_ml.request(self.root,self.day,'ml_director',dict(act,horizon=10))
        trial = dict(variant=1,status='ok',validation=dict(n=44,wins=6,lower95=.06))
        row = dict(asof=self.day,horizon=5,research_only=True,selected=None,status='ok',
                   families=dict(lightgbm=dict(variant=1,trials=[trial],signal=False)))
        with closing(ticker_ml.database(self.root)) as db:
            ticker_ml.record(db,act['code'],row,'revision',[],self.now)
        data = o.refresh(self.root,self.now,self.snapshot,self.audit,{})
        self.assertEqual(data['panels']['targets']['5']['completed'],2)
        self.assertEqual(data['panels']['targets']['5']['processed'],1)
        self.assertEqual(data['panels']['targets']['10']['pending'],1)
        self.assertEqual(len(data['cases']),2)
        self.assertEqual([c['owner'] for c in data['cases']],['director','ten_director'])
        self.assertEqual(len(data['cases'][0]['methods']),1)
        self.assertEqual(data['budget']['typical_rotation'],96)
        self.assertEqual(data['budget']['limit'],88)
        issues = set(data['opened'])
        self.assertTrue({'capacity','incomplete_quant','industry_5','fundamental_5'}<=issues)
        self.assertFalse({'fundamental_10','incomplete_candles'}&issues)
        self.assertFalse(board.PRIVATE&set(data['assignments']))
        self.assertTrue(o.assignment(self.root,self.day,'director')['cases'])
        self.assertEqual(o.assignment(self.root,'2026-12-25','director'),{})
        roles = ['quant','director','ten_director','market']
        self.assertEqual(o.prioritize(self.root,self.day,roles),['director','ten_director','quant','market'])
        data = o.refresh(self.root,self.now,self.snapshot,self.audit,{})
        self.assertFalse(data['opened'])
        self.assertFalse((self.root/'registry.json').exists())
        with patch.object(board,'HOME',self.root):
            page = dashboard.supervisor_view()
            self.assertIn('SH600006',page)
            self.assertIn('ML ledger · verified',page)

    def test_frozen_model_does_not_acquire_another_tickers_results(self):
        with closing(ticker_ml.database(self.root)):
            pass
        def reports(code):
            dispatch.write(self.root/'out'/'ticker_ml'/'summary.json',dict(asof=self.day,
                horizons={'5':dict(codes=[code],asof=self.day,horizon=5,
                        examples=[dict(code=code,family='lightgbm',variant=0)])}))
        reports('SH600006')
        o.refresh(self.root,self.now,self.snapshot,self.audit,{})
        reports('SZ002045')
        data = o.refresh(self.root,self.now,self.snapshot,self.audit,{})
        self.assertEqual([c['code'] for c in data['cases']],['SH600006'])
        (self.folder/'PAUSE').touch()
        paused = o.refresh(self.root,self.now,self.snapshot,self.audit,{})
        self.assertFalse(paused['cases'])
        self.assertFalse(paused['worker']['restart'])

    def test_untrusted_content_is_escaped(self):
        with patch.object(board,'HOME',self.root):
            self.assertIn('Waiting',dashboard.supervisor_view())
            o.refresh(self.root,self.now,self.snapshot,self.audit,{})
            dispatch.write(self.root/'state'/'supervisor'/'engineering'/'summary.json',
                dict(tickets=[dict(post=1,state='manual review',reason='<script>')]))
            self.assertNotIn('<script>',dashboard.supervisor_view())
            self.assertIn('&lt;script&gt;',dashboard.supervisor_view())
