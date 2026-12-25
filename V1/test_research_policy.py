"""Synthetic closes and isolated journals for the autonomous research gates."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import brain_memory
import research_policy as policy


class PolicyTests(unittest.TestCase):
    day = '2026-11-26'

    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)/'V1'
        self.out = self.root/'out'
        for h,label in policy.lab.HORIZONS.items():
            folder = self.out if h==5 else self.out/'10d15'
            self.write(folder/'summary.json',dict(asof=self.day,horizon=h,threshold_pct=h+5,
                                                   coverage=99,total=100))
            self.panel(h,[self.row('T1'),self.row('T2',strength=None,peer_excess=.02),
                          self.row('T3',end='2026-12-12',observed='2026-11-02',NOTICE_DATE='2026-11-01')])
        self.write(self.out/'context'/'summary.json',dict(asof=self.day,**{'5d10':[1],'10d15':[1]}))

    def write(self,path,value):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(value),encoding='utf8')

    def row(self,code,**changes):
        return dict(dict(code=code,method='breakout',date='2026-11-02',end=self.day,breakout=True,
                         status='hit',hit=1,observed=None,NOTICE_DATE=None,regime='mixed',strength=.92,
                         peer_excess=None,breadth=.7,industry_excess=.04,WEIGHTAVG_ROE=3,YSTZ=4,SJLTZ=5),
                    **changes)

    def panel(self,h,rows):
        path = self.out/'context'/policy.lab.HORIZONS[h]/'decisions.csv'
        path.parent.mkdir(parents=True,exist_ok=True)
        pd.DataFrame(rows).to_csv(path,index=False)

    def plan(self,h=5,filters=('top_decile',),**changes):
        return dict(action=dict(tool='test',spec=dict(dict(horizon=h,stress='recent',filters=list(filters)),
                                                      **changes)))

    def remember(self,role,plan,day=None,lesson='test less'):
        metrics = dict(summary=dict(full=dict(n=20)))
        notes = dict(decision='retire',lesson=lesson)
        with brain_memory.connect(self.root) as db:
            db.execute('INSERT INTO sessions(role,asof,plan,observation,reflection) VALUES(?,?,?,?,?)',
                       (role,day or self.day,json.dumps(plan),json.dumps(metrics),json.dumps(notes)))

    def test_readiness_joint_coverage_and_point_in_time(self):
        self.panel(10,[self.row('T1',observed='2026-11-02',NOTICE_DATE='2026-11-01')])
        info = policy.readiness(self.root,self.day)
        five,ten = info['horizons']['5'],info['horizons']['10']
        self.assertEqual((five['mature'],ten['mature']),(2,1))
        self.assertEqual((five['filters']['industry'],ten['filters']['industry']),(0,1))
        self.assertEqual((five['fields']['YSTZ'],ten['filters']['fundamental']),(0,1))
        self.assertEqual(five['filters']['high_peer'],1)
        self.assertEqual(five['filters']['top_decile'],1)
        self.assertFalse(policy.filter_check(self.root,self.day,5,['top_decile','high_peer'])['allowed'])
        self.assertFalse(policy.filter_check(self.root,self.day,10,['weak_breadth','expansion'])['allowed'])
        self.assertFalse((self.root/'state').exists())
        self.assertFalse(info['feeds']['news_events']['available'])
        self.assertTrue(json.dumps(info,allow_nan=False))
        check = policy.check(self.root,self.day,'fundamentals',self.plan(filters=['fundamental']))
        self.assertEqual((check['reason'],check['owners']),('unavailable',['fundamentals']))
        self.assertFalse(policy.blocked(check)['summary']['available'])
        self.assertTrue(policy.filter_check(self.root,self.day,10,['fundamental'])['allowed'])

    def test_bad_or_late_disclosure_blocks_before_scoring(self):
        for notice in ['2026-11-02','2026-11-03','invalid']:
            self.panel(5,[self.row('T1',observed='2026-11-01',NOTICE_DATE=notice)])
            self.assertEqual(policy.filter_check(self.root,self.day,5,['industry'])['reason'],'invalid_panel')

    def test_optional_feeds_and_stale_reports(self):
        folder = self.root.parent/'StockData'/'alternative'
        folder.mkdir(parents=True)
        for name,timestamp in [('capital_flow','2026-11-26T14:59:00+08:00'),
                               ('news_events','2026-11-26T15:01:00+08:00')]:
            pd.DataFrame([dict(code='A',value=2,published_at=timestamp,observed_at=timestamp)]).to_csv(
                folder/(name+'.csv'),index=False)
        feeds = policy.readiness(self.root,self.day)['feeds']
        self.assertTrue(feeds['capital_flow']['available'])
        self.assertFalse(feeds['news_events']['available'])
        action = dict(tool='inspect',source='forward',horizon=5)
        for day,expected in [('2026-11-25',False),('2026-11-27',False),(self.day,True)]:
            self.write(self.out/'forward'/'summary.json',dict(asof=day,**{'5':{'method':{'n':None}}}))
            check = policy.check(self.root,self.day,'director',dict(action=action))
            self.assertEqual(check['allowed'],expected)
        self.assertFalse(policy.check(self.root,self.day,'ten_director',dict(action=dict(action,horizon=10)))['allowed'])

    def test_tickers_and_ml_policy_require_same_target_close_and_available_code(self):
        current = dict(asof=self.day,horizon=5,codes=['SZ300829'])
        trial = dict(tool='ml_trial',horizon=5,code='SZ300829',family='temporal',variant=1)
        def gate(action,role='time_series_researcher'):
            return policy.check(self.root,self.day,role,dict(action=action))
        inspect = dict(tool='inspect',source='ticker_ml',horizon=5)
        with patch('ticker_ml.brief',return_value=current) as report:
            self.assertTrue(gate(inspect)['allowed'])
            self.assertTrue(gate(trial)['allowed'])
            self.assertFalse(gate(dict(inspect,horizon=10))['allowed'])
            self.assertFalse(gate(dict(trial,horizon=10))['allowed'])
            self.assertEqual(gate(dict(trial,code='SH600000'))['reason'],'ticker_unavailable')
            with patch('ticker_ml.universe',return_value=['SH600000']):
                self.assertTrue(gate(dict(trial,code='SH600000'))['allowed'])
            with self.assertRaises(ValueError):
                gate(trial,'catboost_researcher')
            report.return_value = dict(current,asof='2026-11-25')
            self.assertFalse(gate(trial)['allowed'])
            self.assertFalse(gate(inspect)['allowed'])
            report.return_value = current
            summary = self.out/'summary.json'
            meta = dict(policy.org.read(summary),historical_examples=[],alerts=0,alert_pairs=0,corroborated=0)
            self.write(summary,meta)
            self.assertTrue(gate(dict(inspect,source='tickers'))['allowed'])
            self.write(summary,dict(meta,coverage=94))
            self.assertFalse(gate(dict(inspect,source='tickers'))['allowed'])
            self.assertFalse(gate(trial)['allowed'])

    def test_primary_duplicate_aliases_stress_and_privacy(self):
        prior = self.plan()
        self.remember('reviewer',prior,lesson='private')
        self.remember('quant',prior,day='2026-11-27',lesson='future')
        alias = self.plan(filters=[],stress='early',conditions=[dict(field='strength',op='>=',value=.9)])
        self.assertTrue(policy.check(self.root,self.day,'director',alias)['allowed'])
        self.remember('engineer',prior)
        self.assertEqual(policy.check(self.root,self.day,'director',alias)['reason'],'duplicate')
        self.assertTrue(policy.check(self.root,self.day,'ten_director',self.plan(h=10))['allowed'])
        self.assertTrue(policy.check(self.root,self.day,'leakage_auditor',alias)['allowed'])
        self.assertTrue(policy.check(self.root,self.day,'experiment',alias)['allowed'])
        failures = policy.context(self.root,self.day,'director')['prior_failures']
        self.assertEqual([x['role'] for x in failures],['engineer'])
        self.assertFalse(policy.context(self.root,self.day,'vision_auditor')['prior_failures'])
        self.assertEqual(policy.signature(dict(horizon=5,filters=['selective'],stress='late')),
                         policy.signature(dict(horizon=5,filters=['expansion','peer_strength',
                             'relative_strength','strong_breadth'],stress='early')))

    def test_retired_primary_cannot_be_reissued_immediately(self):
        import datetime as dt
        prior = self.plan()
        day = dt.date.fromisoformat(self.day)
        self.remember('quant',prior,day=(day-dt.timedelta(days=31)).isoformat())
        self.assertTrue(policy.check(self.root,self.day,'director',prior)['allowed'])
        self.remember('quant',prior,day=(day-dt.timedelta(days=1)).isoformat())
        self.assertEqual(policy.check(self.root,self.day,'director',prior)['reason'],'retired')

    def test_challenge_requires_strongest_control_and_stress(self):
        metric = lambda p:dict(n=100,precision=p)
        row = dict(full=metric(.51),control=metric(.41),stress=metric(.52),stress_control=metric(.44),
                   ablations={'peer':metric(.49)},stress_ablations={'peer':metric(.55)},delta95=[.01,.15])
        check = policy.challenge(row)
        self.assertEqual((check['status'],check['best_control']),('contradicted','peer'))
        self.assertEqual((check['delta'],check['stress_delta']),(.02,-.03))
        row['stress_ablations'] = dict(peer=metric(.51))
        self.assertEqual(policy.challenge(row)['status'],'replicate_only')
        self.assertEqual(policy.challenge(dict(row,delta95=[-.01,.14]))['status'],'uncertain')
        self.assertEqual(policy.challenge(dict(row,delta95=[None,None]))['status'],'insufficient')
        self.assertEqual(policy.challenge(dict(row,stress_ablations={}))['status'],'insufficient')
