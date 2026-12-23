import tempfile
import unittest
from pathlib import Path
from datetime import datetime
import numpy as np
import pandas as pd
import gpu_ten
from market_data import targets,training_blocks
from architecture_eval import panel,select
from forward import read


class GPU10Tests(unittest.TestCase):
    def test_labels(self):
        days = pd.bdate_range('2025-01-01',periods=270).strftime('%Y-%m-%d')
        d = pd.DataFrame(dict(date=days,open=10.,high=11.5,low=9.,close=10.,volume=100))
        self.assertFalse(targets(d,days,10).any())
        d.loc[250,'high']=11.51
        self.assertTrue(targets(d,days,10)[240])
        self.assertFalse(targets(d,days,10)[239])
        d.loc[241,'volume']=0
        self.assertFalse(targets(d,days,10)[240])
        _,data=panel({'A':d},days,horizon=10,include_pending=True)
        self.assertEqual(data.hit.isna().sum(),10)
        self.assertEqual(data.dropna().day.max(),259)

    def test_split(self):
        days = pd.bdate_range('2023-01-01','2025-02-01').strftime('%Y-%m-%d')
        d = pd.DataFrame(dict(date=days,open=10.,high=11.,low=9.,close=10.,volume=100))
        first = training_blocks(d,days,60,10)
        d.loc[d.date>='2025-01-01','high']=20
        for a,b in zip(first,training_blocks(d,days,60,10)):
            np.testing.assert_array_equal(a,b)

    def test_selection(self):
        d = pd.DataFrame(dict(day=range(25),code='A',hit=False))
        scores = dict(a=np.arange(25,dtype=float),b=np.arange(25,dtype=float))
        limits = {}
        picks = dict(gpu_ten.policies(d,5,scores,limits))
        self.assertEqual(picks['consensus'].day.tolist(),[5,15])
        self.assertAlmostEqual(limits['a_990'],3.96)
        scores['a'][:5]=500
        self.assertEqual(dict(gpu_ten.policies(d,5,scores,limits))['a_990'].day.tolist(),[5,15])

    def test_freeze(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            day = '2026-12-22'
            meta = dict(version='v1',methods=['alpha','beta'],asof=day,horizon=10,limits={})
            latest = pd.DataFrame(dict(date=[day],method=['alpha'],code=['A']))
            for code in ['A','B']:
                latest['code']=code
                gpu_ten.track(dict(A=None,B=None),pd.Index([day]),meta,latest,dest,dest,
                              datetime.fromisoformat(day+'T18:00:00+08:00'))
            frozen = read(dest/'10'/(day+'.json'))
            self.assertEqual(frozen['policies'],dict(v1_alpha=['A'],v1_beta=[]))

    def test_neural_audit_support(self):
        from neural_audit import audit
        data = pd.DataFrame(dict(method='m',code=['a']*10+['b']*10+['c']*10,
                                 date=range(30),hit=[1]*9+[None]+[1]*9+[0]+[1]*10))
        table = audit(data)
        self.assertEqual(table.loc[('m','a'),'n'],9)
        self.assertTrue(table.loc[('m','a'),'perfect'])
        self.assertFalse(table.loc[('m','a'),'sample_gate'])
        self.assertFalse(table.loc[('m','b'),'sample_gate'])
        self.assertTrue(table.loc[('m','c'),'sample_gate'])
        self.assertFalse(table.loc[('m','c'),'method_gate'])
        with self.assertRaises(ValueError):
            audit(pd.concat([data,data]))
