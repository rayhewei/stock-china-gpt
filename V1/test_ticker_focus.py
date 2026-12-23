"""Regression checks for the standing ticker-specific objective."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

import agents
import alert_policy
import forward
import organization
import run


class TickerFocusTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.day = '2026-12-23'
        self.reg = dict(active={'1':self.day},shadow={'2':self.day},paused={'reversal':'operator'})

    def signals(self,methods):
        return pd.DataFrame([dict(code=c,method=m,close=10,target=11.01,date=self.day)
                             for c,m in methods])

    def pairs(self,records):
        data = [dict(code=c,method=m,date=i,hit=int(i<wins),price_hit=1)
                for (c,m),(wins,n) in records.items() for i in range(n)]
        return run.stats(pd.DataFrame(data),['code','method'])

    def test_other_tickers_cannot_veto_or_qualify_this_one(self):
        same = {('A','logistic'):(3,3),('B','logistic'):(9,10),('C','logistic'):(2,2)}
        for wins in (0,200):
            pairs = self.pairs({**same,('OTHER','logistic'):(wins,200)})
            live = run.screen(self.signals(same),pairs,self.day,self.reg)
            self.assertEqual(live[live.alert].code.tolist(),['A'])

    def test_research_reports_individual_hits_without_pooling_or_pending(self):
        events = pd.DataFrame([dict(code=code,method='test',date=day,hit=hit,price_hit=1)
            for code,day,hit in [('A','2025-01-01',0),('A','2026-03-02',1),('A','2026-05-06',1),
                                 ('A','2026-11-01',1),('A',self.day,None),('B','2026-09-01',0)]])
        support = run.ticker_support(events,self.day)
        self.assertEqual((support['tested'],support['matched']),(2,1))
        self.assertEqual([(r['code'],r['n']) for r in support['examples']],[('A',3)])
        events.loc[0,'method'] = 'other'
        events.loc[0,'date'] = '2026-02-02'
        with self.assertRaises(ValueError):
            run.ticker_support(events,self.day)

    def test_only_released_methods_and_individual_samples_count(self):
        history = {('A','logistic'):(2,2),('A','reversal'):(4,4),
                   ('A','breakout'):(1,1),('A','challenger_2'):(6,6),
                   ('B','pullback'):(11,12),('B','challenger_1'):(4,4)}
        summary = run.write_screen(self.root,self.signals(history),self.pairs(history),
                                   self.reg,self.day,5,2,2)
        self.assertEqual((summary['alerts'],summary['alert_pairs'],summary['corroborated']),(1,2,1))
        records = pd.read_csv(self.root/'alerts.csv')
        self.assertEqual(set(zip(records.code,records.method,records.wins,records.n)),
                         {('B','pullback',11,12),('B','challenger_1',4,4)})
        self.assertEqual(records.qualifying_methods.tolist(),[2,2])
        self.assertTrue(organization.ticker_evidence(self.root,self.day,5))
        self.assertFalse(organization.ticker_evidence(self.root,self.day,10))
        self.assertFalse(organization.ticker_evidence(self.root,'2026-12-24',5))

    def test_no_history_and_duplicates(self):
        signals = self.signals([('B','logistic')])
        pairs = self.pairs({('A','logistic'):(10,10)})
        summary = run.write_screen(self.root,signals,pairs,self.reg,self.day,10,2,2)
        self.assertEqual(summary['historical_examples'],[])
        self.assertEqual(summary['alerts'],0)
        with self.assertRaises(ValueError):
            run.screen(pd.concat([signals,signals]),pairs,self.day,self.reg)

    def test_monthly_performance_does_not_pause_or_reactivate_other_tickers(self):
        now = dt.date.fromisoformat(self.day)
        self.reg.update(month='2026-11',week=now.strftime('%G-%V'),pool={})
        events = pd.DataFrame([dict(code=str(i),method=m,date=d,hit=int(d<'2026-10-01'),price_hit=1)
            for m in ('logistic','challenger_1') for d in ('2026-04-01','2026-12-01') for i in range(120)])
        with patch.multiple(run,MODE='nightly',REG=self.root/'reg.json',NOW=now,OUT=self.root):
            run.research(self.reg,events,self.day)
        self.assertEqual(self.reg['paused'],{'reversal':'operator'})
        self.assertEqual(self.reg['active'],{'1':self.day})
        self.assertIn('code',pd.read_csv(self.root/'monthly.csv').columns)

    def test_role_rules_and_plan_version(self):
        roles = ' '.join(organization.TEAMS.values()).split()
        for role in roles:
            self.assertIn(alert_policy.OBJECTIVE,organization.rules(role,agents.RULES))
        self.assertIn(alert_policy.OBJECTIVE,organization.dual(agents.RULES))
        path = self.root/'state'/'supervisor'/'plan.json'
        path.parent.mkdir(parents=True)
        record = dict(time=dt.datetime.now(agents.SHANGHAI).isoformat())
        with patch.object(agents,'HERE',self.root):
            path.write_text(json.dumps(record))
            self.assertEqual(agents.assignment(),{})
            record['objective'] = alert_policy.OBJECTIVE
            path.write_text(json.dumps(record))
            self.assertEqual(agents.assignment(),record)

    def test_separate_forward_evidence_for_agreement_and_solo(self):
        calls = pd.DataFrame([dict(date=d,code=c,method=m,hit=w,price_hit=w,qualifying_methods=n)
            for c,m,d,w,n in [('A','logistic',1,1,2),('A','pullback',1,1,2),
                              ('A','logistic',2,0,1),('B','logistic',1,0,1),('C','logistic',3,1,0)]])
        summary = forward.ticker_results(self.root,5,calls)
        self.assertEqual((summary['settled_pairs'],summary['settled_tickers']),(3,2))
        pairs = pd.read_csv(self.root/'5d_tickers.csv').set_index(['code','method'])
        self.assertEqual(pairs.loc[('A','logistic'),'precision'],.5)
        self.assertEqual(pairs.loc[('A','pullback'),'n'],1)
        split = pd.read_csv(self.root/'5d_agreement.csv').set_index(['code','method','corroborated'])
        self.assertEqual(split.loc[('A','logistic',True),'wins'],1)
        self.assertEqual(split.loc[('A','logistic',False),'wins'],0)
