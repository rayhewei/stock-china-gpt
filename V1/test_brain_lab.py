"""The autonomous lab accepts data-only plans and uses frozen matured outcomes."""
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd
import brain_lab as lab
import organization


class BrainLabTests(unittest.TestCase):
    day = '2026-12-23'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root/'out'
        for folder,horizon in [(self.out,5),(self.out/'10d15',10)]:
            folder.mkdir(parents=True)
            (folder/'summary.json').write_text(json.dumps(dict(asof=self.day,horizon=horizon,
                threshold_pct=horizon+5,coverage=100,total=100)))
            path = self.panel(horizon)
            path.parent.mkdir(parents=True)
            pd.DataFrame([
                self.row('2026-02-09',status='hit' if horizon==5 else 'flat_or_down'),
                self.row('2026-10-12',status='no_entry'),
                self.row('2026-11-10',strength=.82),
                self.row('2026-11-18',breadth=.23),
                self.row('2026-11-21',breadth=None),
                self.row('2026-12-21',end='2026-12-31'),
                self.row(self.day,status='pending')
            ]).to_csv(path,index=False)
        (self.out/'context'/'summary.json').write_text(json.dumps(dict(asof=self.day,regime='mixed')))
        self.plan = dict(horizon=5,stress='recent',filters=['top_decile'],
                         conditions=[dict(field='breadth',op='>=',value=.6)])

    def panel(self,h):
        return self.out/'context'/lab.HORIZONS[h]/'decisions.csv'

    def row(self,date,status='hit',**changes):
        hit = int(status=='hit') if status!='pending' else None
        row = dict(code='TEST',method='breakout',breakout=True,date=date,observed=None,NOTICE_DATE=None,
                   hit=hit,price_hit=1,status=status,end=self.day if hit is not None else None,
                   regime='mixed',breadth=.6,strength=.92,peer_excess=.02,industry_excess=.04)
        return {**row,**changes}

    def test_data_only_and_canonical(self):
        interval = [dict(field='risk',op='>=',value=.01),dict(field='risk',op='<',value=.02)]
        plan = dict(self.plan,conditions=interval,filters=['top_decile','high_peer'])
        self.assertEqual(lab.validate(plan),lab.validate(
            dict(plan,conditions=interval[::-1],filters=plan['filters'][::-1])))
        for bad in [None,{},dict(self.plan,path='../../'),dict(self.plan,horizon=5.0),
                    dict(self.plan,stress='future'),dict(self.plan,filters=['hit']),
                    dict(self.plan,filters=[],conditions=[]),dict(plan,filters=['high_peer']*3),
                    dict(plan,filters=['strong_breadth','weak_breadth']),dict(self.plan,conditions=[{}]),
                    dict(plan,conditions=interval[:1]*2),
                    dict(plan,conditions=[interval[0],dict(interval[1],value=.01)])]:
            with self.assertRaises(ValueError):
                lab.validate(bad)
        for change in [dict(field='end'),dict(field='hit'),dict(field='entry'),dict(field='peak_return'),
                       dict(value='0.5'),dict(value=True),dict(value=float('nan')),dict(value=1.1),
                       dict(value=float('inf')),dict(op='or'),dict(code='import os')]:
            with self.assertRaises(ValueError):
                lab.validate(dict(self.plan,conditions=[dict(self.plan['conditions'][0],**change)]))
        with self.assertRaises(ValueError):
            lab.run(self.root,'../out',self.plan)
        self.assertFalse((self.root/'state').exists())

    def test_freeze_controls_stress_and_missing_inputs(self):
        menu = lab.catalog(self.root,self.day)
        lab.validate(menu['example'])
        self.assertEqual(set(menu['filters']),set(organization.FILTERS))
        self.panel(5).write_text('mutated after planning')
        r = lab.run(self.root,self.day,self.plan)
        self.assertEqual((r['mature'],r['control']['n'],r['full']['n']),(5,4,2))
        self.assertEqual(r['full']['precision'],.5)
        self.assertLess(r['full']['lower95'],.5)
        self.assertEqual(r['coverage'],.4)
        self.assertEqual(r['delta95'],[None,None])
        self.assertEqual(r['misses']['no_entry'],1)
        self.assertEqual(r['stress']['wins'],0)
        self.assertEqual(r['stress_control']['n'],3)
        self.assertEqual([m['n'] for m in r['ablations'].values()],[3,3])
        self.assertEqual(set(r['ablations']),set(r['stress_ablations']))
        for name,metric in r['stress_ablations'].items():
            self.assertEqual(r['stress_retention_vs_ablation'][name],round(r['stress']['n']/metric['n'],6))
        self.assertTrue(r['exploratory'])
        self.assertNotIn('TEST',json.dumps(r,allow_nan=False))
        ten = lab.run(self.root,self.day,dict(self.plan,horizon=10,stress='early'))
        self.assertEqual((ten['full']['wins'],ten['stress']['n']),(0,1))
        self.assertFalse((self.root/'state'/'collaboration'/'messages.db').exists())

    def test_unobserved_disclosures_and_pending_only(self):
        pd.DataFrame([self.row(self.day,'pending')]).to_csv(self.panel(10),index=False)
        ten = lab.run(self.root,self.day,dict(self.plan,horizon=10))
        self.assertIsNone(ten['coverage'])
        action = dict(horizon=5,stress='late',conditions=[dict(field='industry_excess',op='>=',value=0)])
        r = lab.run(self.root,self.day,action)
        self.assertEqual(r['control']['n'],0)
        self.assertIsNone(r['full']['precision'])

    def test_reject_future_information(self):
        d = pd.DataFrame([self.row('2026-01-01',observed='2026-01-01',NOTICE_DATE='2026-01-02')])
        d.to_csv(self.panel(5),index=False)
        with self.assertRaises(ValueError):
            lab.run(self.root,self.day,self.plan)

    def test_block_interval_for_numeric_only_rule(self):
        rows = []
        for date in pd.bdate_range('2026-04-01',periods=40).strftime('%Y-%m-%d'):
            rows.extend([self.row(date),self.row(date,'below_threshold',strength=.7,code='SECOND')])
        pd.DataFrame(rows).to_csv(self.panel(5),index=False)
        action = dict(horizon=5,stress='early',conditions=[dict(field='strength',op='>=',value=.8)])
        r = lab.run(self.root,self.day,action)
        self.assertEqual(r['delta95'],[.5,.5])
        self.assertEqual(r['full']['dates'],40)
        self.assertTrue(r['exploratory'])
