"""Isolated worker tests using temporary market snapshots and research ledgers."""
from contextlib import closing
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

import ticker_ml as ml


A,B,C = 'SH600000','SZ000001','BJ920001'


def panel(day,h=5,signal=True):
    evidence = dict(n=3,wins=3,precision=1.,lower95=.438,passes_sample_screen=True)
    model = dict(status='ok',variant=1,signal=signal,threshold=.4,score=.6 if signal else .2,
                 logit_offset=.03,abstention=None,rolling=evidence,validation=dict(n=11,wins=9,lower95=.52,precision=9/11),
                 trials=[dict(variant=0,status='insufficient_support'),dict(variant=1,status='ok')])
    return dict(asof=day,horizon=h,status='ok',selected='logistic',research_only=True,
                families=dict(logistic=model))


def clock(day,time='15:15'):
    return dt.datetime.fromisoformat(day+'T'+time).replace(tzinfo=ml.SHANGHAI)


class TickerWorkerTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        self.root = base/'V1'
        self.days = pd.bdate_range('2026-06-01',periods=12).strftime('%Y-%m-%d')
        self.day = self.days[0]
        self.tickers = base/'StockTicker.txt'
        self.data = base/'StockData'
        self.data.mkdir()
        self.codes = [A,B,C]
        self.tickers.write_text('\n'.join(self.codes))
        self.five = self.root/'out'/'summary.json'
        self.ten = self.root/'out'/'10d15'/'summary.json'
        for path,h in [(self.five,5),(self.ten,10)]:
            ml.write(path,dict(asof=self.day,total=3,coverage=3,horizon=h,threshold_pct=h+5))
        self.db = self.enterContext(closing(ml.database(self.root)))
        self.action = dict(tool='ml_trial',code=C,horizon=10,family='logistic',variant=1)

    def bars(self,code,days,hit=False):
        frame = pd.DataFrame(dict(date=days,open=10.,close=10.,high=10.1,low=9.9,volume=100.))
        if hit:
            frame.loc[2,'high'] = 11.5
        frame.to_csv(self.data/(code+'.csv'),index=False)

    def submit(self,role='ml_director',**kwargs):
        return ml.request(self.root,self.day,role,dict(self.action,**kwargs))

    def record(self,code=A,index=0,h=5,now=None,revision='r1',report=None):
        day = self.days[index]
        ml.record(self.db,code,report or panel(day,h),revision,self.days,now or clock(day))

    def test_snapshot_metadata_and_universe_validation(self):
        self.assertEqual(ml.universe(self.root,self.day),self.codes)
        self.assertEqual(ml.universe(self.root,'2026-02-30'),[])
        for path in (self.five,self.ten):
            good = ml.read(path)
            for change in (dict(asof=self.days[1]),dict(horizon=7),dict(threshold_pct=7),
                           dict(total=2),dict(coverage=4),dict(coverage=2),dict(coverage=True)):
                ml.write(path,dict(good,**change))
                self.assertEqual(ml.universe(self.root,self.day),[])
                self.assertFalse(self.submit()['available'])
            ml.write(path,good)
        for codes in ([A,B,B],[A,B,'../../oops']):
            self.tickers.write_text('\n'.join(codes))
            self.assertEqual(ml.universe(self.root,self.day),[])

    def test_raw_coverage_cutoff_and_calendar_union(self):
        codes = [f'SH{600000+i}' for i in range(20)]
        for code in codes[:18]:
            self.bars(code,['2014-12-31',self.day,self.days[1]])
        with self.assertRaisesRegex(ValueError,'coverage'):
            ml.sessions(self.root,self.day,codes)
        self.bars(codes[18],['2026-05-29',self.day])
        for _ in range(2):
            calendar = ml.sessions(self.root,self.day,codes)
            self.assertEqual(calendar.tolist(),['2026-05-29',self.day])
        self.assertEqual(ml.bars(self.root,A,self.day).date.tolist(),[self.day])

    def test_reject_invalid_or_paused_requests(self):
        for kwargs in (dict(code='SH600001'),dict(horizon=15),dict(variant=True),dict(variant=2),
                       dict(tool='trade'),dict(command='anything'),dict(family='unknown'),
                       dict(role='failure_analyst'),dict(role='xgboost_researcher')):
            self.assertEqual(self.submit(**kwargs)['state'],'rejected')
        (ml.state(self.root)/'PAUSE').touch()
        self.assertEqual(self.submit()['state'],'rejected')
        self.assertEqual(ml.queue_info(self.db,self.day,10)['pending_requests'],0)

    def test_queue_idempotence_and_variant_specific_receipts(self):
        self.assertEqual(self.submit()['state'],'queued')
        self.assertEqual(self.submit()['state'],'queued')
        self.submit(variant=0)
        self.assertEqual(ml.queue_info(self.db,self.day,10)['pending_requests'],2)
        self.assertEqual(ml.queue_info(self.db,self.day,5)['requests'],[])
        self.record(C,h=10)
        result = self.submit()
        self.assertEqual(result['state'],'completed')
        self.assertTrue(result['selected'])
        self.assertTrue(result['research_only'])
        self.assertEqual(self.submit(variant=0)['state'],'insufficient_support')
        self.assertFalse(self.submit(variant=0)['selected'])
        self.assertEqual(ml.queue_info(self.db,self.day,10)['pending_requests'],0)
        self.record(A,report=dict(panel(self.day),status='insufficient_history',selected=None,families={}))
        self.assertEqual(self.submit(code=A,horizon=5)['state'],'skipped')

    def test_rotation_prioritizes_requests_and_keeps_ordinary_coverage(self):
        self.submit()
        self.submit(code=B,horizon=5)
        work = ml.rotation(self.db,self.day,self.codes)
        self.assertEqual(work[:3],[(C,10),(A,5),(B,5)])
        self.assertCountEqual(work,[(c,h) for c in self.codes for h in (5,10)])
        self.record(C,h=10)
        self.assertNotIn((C,10),ml.rotation(self.db,self.day,self.codes))
        self.record(B,index=1)
        self.assertEqual(ml.rotation(self.db,self.days[2],self.codes)[-2:],[(C,10),(B,5)])

    def test_earlier_and_later_runs_cannot_be_backfilled(self):
        self.record(A,now=clock(self.day,'15:14'))
        self.record(B,now=clock(self.days[1]))
        self.record(C,report=panel(self.day,signal=False))
        for code in self.codes:
            self.record(code,revision='r2')
        self.assertEqual(ml.prospective(self.db,5),[])
        reports = {code:json.loads(r) for code,r in self.db.execute('SELECT code,result FROM runs')}
        self.assertEqual([reports[c]['same_close'] for c in self.codes],[False,False,True])
        self.assertTrue(all(r['revision']=='r1' for r in reports.values()))

    def test_nonoverlap_is_scoped_to_exact_ticker_method_and_horizon(self):
        self.record()
        self.record(index=4)
        self.record(index=5)
        self.record(index=1,h=10)
        self.record(B,index=1)
        self.record(index=2,revision='r2')
        results = ml.prospective(self.db,5)
        self.assertCountEqual([(r['code'],r['method'],r['pending']) for r in results],
                              [(A,'logistic.v1.r1',2),(B,'logistic.v1.r1',1),(A,'logistic.v1.r2',1)])
        self.assertEqual(ml.prospective(self.db,10)[0]['pending'],1)
        self.assertTrue(all(r['precision'] is None and r['n']==0 for r in results))

    def test_settlement_waits_for_maturity_and_never_rewrites(self):
        self.record()
        self.record(h=10)
        self.bars(A,self.days,hit=True)
        ml.settle(self.root,self.db,self.days[:5])
        self.assertEqual(ml.prospective(self.db,5)[0]['pending'],1)
        ml.settle(self.root,self.db,self.days[:6])
        self.assertEqual(ml.prospective(self.db,5)[0]['precision'],1.)
        self.assertEqual(ml.prospective(self.db,10)[0]['pending'],1)
        ml.settle(self.root,self.db,self.days[:11])
        self.assertEqual(ml.prospective(self.db,10)[0]['precision'],0.)
        self.bars(A,self.days,hit=False)
        ml.settle(self.root,self.db,self.days)
        outcomes = self.db.execute('SELECT h,settled,hit FROM outcomes ORDER BY h')
        self.assertEqual(list(map(tuple,outcomes)),[(5,self.days[5],1),(10,self.days[10],0)])
        import brain_memory
        with brain_memory.connect(self.root) as db:
            cases = db.execute("SELECT evidence FROM miss_cases").fetchall()
            self.assertEqual(len(cases),1)
            self.assertTrue(json.loads(cases[0][0])['detail']['research_only'])

    def test_no_later_ledger_or_stale_ticker_leakage(self):
        self.record()
        self.record(B,index=6)
        self.bars(A,self.days[:4])
        ml.settle(self.root,self.db,self.days[:6])
        self.assertEqual(ml.prospective(self.db,5,self.days[5])[0]['pending'],1)
        self.bars(A,self.days,hit=True)
        ml.settle(self.root,self.db,self.days[:6])
        rows = ml.prospective(self.db,5,self.days[4])
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['pending'],rows[0]['wins']),(1,0))
        self.assertEqual(ml.prospective(self.db,5,self.days[5])[0]['wins'],1)

    def test_all_screened_methods_on_dashboard_with_no_registry_writes(self):
        from collaboration import board,dashboard
        (self.root/'collaboration').mkdir()
        (self.root/'collaboration'/'board.css').write_text('')
        report = panel(self.day)
        report['families']['xgboost'] = report['families']['logistic']
        self.record(report=report)
        with patch.object(board,'HOME',self.root),patch.object(board,'DB',self.root/'board.db'):
            self.assertIn('Waiting for the first batch',dashboard.render({'view':'ticker_ml'}))
            item = ml.summarize(self.root,self.db,self.day,self.codes,'r2')['horizons']['5']
            self.assertEqual((item['screened_tickers'],item['screened']),(1,2))
            html = dashboard.render({'view':'ticker_ml'})
            self.assertIn('xgboost v1',html)
            self.assertIn('logistic v1',html)
            self.assertIn('No prospective calls recorded',html)
        self.assertFalse((self.root/'registry.json').exists())

    def test_summary_and_live_queue_brief_are_target_specific(self):
        self.record()
        self.record(B,h=10,report=panel(self.day,10,False))
        summary = ml.summarize(self.root,self.db,self.day,self.codes,'r1')
        self.assertTrue(summary['research_only'])
        self.assertEqual(summary['device'],'CPU')
        self.submit()
        five = ml.brief(self.root,self.day,5)
        ten = ml.brief(self.root,self.day,10)
        self.assertEqual((five['screened'],five['prospective_pairs'],five['pending_requests']),(1,1,0))
        self.assertEqual((ten['screened'],ten['prospective_pairs'],ten['pending_requests']),(0,0,1))
        self.assertEqual(five['examples'][0]['code'],A)
        self.assertNotIn('trials',five['examples'][0])
        self.assertEqual(ten['examples'][0]['code'],B)
        self.assertEqual(ten['requests'][0]['code'],C)
        self.assertEqual(ml.brief(self.root,self.days[1],5),{})
        self.assertEqual(ml.brief(self.root,self.day,7),{})
        (ml.state(self.root)/'PAUSE').touch()
        self.assertEqual(ml.brief(self.root,self.day,5),{})

    @patch('ticker_ml.version',return_value='r1')
    @patch('ticker_experiment.evaluate')
    def test_batch_isolates_bad_panels_and_does_not_repeat_work(self,evaluate,version):
        for code in self.codes:
            self.bars(code,self.days)
        evaluate.side_effect = [ValueError('broken panel'),panel(self.day,10),panel(self.day)]
        with patch.object(ml.dt,'datetime',wraps=dt.datetime) as fake:
            fake.now.return_value = clock(self.days[1])
            with self.assertRaises(ValueError):
                ml.batch(self.root,2,60,['SH600001'])
            first = ml.batch(self.root,2,60,[A])
            self.assertEqual(first['totals']['5']['failed'],1)
            self.assertEqual(first['totals']['10']['supported'],1)
            self.assertEqual(ml.batch(self.root,2,60,[A])['processed'],0)
            self.assertEqual(ml.batch(self.root,1,60)['processed'],1)
        self.assertEqual(evaluate.call_count,3)
        self.assertEqual(ml.prospective(self.db,10),[])
        self.assertEqual(ml.brief(self.root,self.day,5)['examples'][0]['code'],B)
