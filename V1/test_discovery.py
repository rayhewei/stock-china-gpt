import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import agents, discovery, features, models, run, experiment


class DiscoveryTests(unittest.TestCase):
    def test_language(self):
        for expr in ['lag(close,-1)','lag(close,0)','lag(close,121)','mean(close,True)',
                     'close.shift(-1)','__import__("os")','close[0]','rank(open,2)**2',
                     'corr(open,close,volume)','abs(close)','lag(close,1)/0','mean(close,3,center=True)']:
            with self.subTest(expr=expr), self.assertRaises((ValueError,SyntaxError)):
                features.parse('discover:example:'+expr)
        d = pd.DataFrame(dict(close=[1.,2.,3.,4.]))
        s = features.score('discover:test:mean(lag(close,1),2)',d)
        np.testing.assert_allclose(s,[np.nan,np.nan,1.5,2.5])

    def test_no_lookahead_and_parity(self):
        rng = np.random.default_rng(993)
        c = np.exp(rng.normal(0,.045,2500).cumsum())*10
        d = pd.DataFrame(dict(date=pd.bdate_range(end='2026-12-17',periods=len(c)),close=c,
                              open=c*.99,high=c*1.05,low=c*.97,volume=rng.integers(100,1000,len(c))))
        key = '32026121720'
        name = 'challenger_'+key
        src = 'discover:response:breakout|rank(volume,20)*corr(lag(volume,1),close/lag(close,1),30)'
        batch = models.signals(d,candidates={name:src})
        self.assertTrue(batch[name].any())
        self.assertFalse((batch[name] & ~batch['breakout']).any())
        with patch.dict(run.FORMULAS,{key:src}):
            deployed = run.predict(d,int(key))
            short = run.predict(d.iloc[:-70],int(key))
        pd.testing.assert_series_equal(batch[name],deployed[name])
        pd.testing.assert_series_equal(short[name],batch[name].iloc[:-70])

    def test_repeated_expression(self):
        r = dict(research_architect=dict(scope='standalone'),research_explorer=dict(category='other'),
                 feature_engineer=dict(expressions=['mean(close, 5)']))
        with self.assertRaises(ValueError):
            discovery.sources_for(r,[dict(sources=['discover:old:mean(close,5)'])])

    def test_daily_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'out').mkdir()
            for name in ('summary.json','failures.csv','rolling_methods.csv'):
                (root/'out'/name).write_text('{"asof":"2026-12-17"}')
            responses = [dict(gap='new'),dict(category='new_category',backlog='search data'),
                         dict(expressions=['mean(close,5)','std(close,5)']),
                         dict(admit=True,scope='standalone',stress='late'),
                         dict(approve=False),dict(advance=True)]
            def result(precision):
                t = {k:dict(lower95=.25) for k in run.BASE_NAMES}
                t[experiment.KEY]=dict(n=500,dates=50,precision=precision,lower95=precision-.05)
                return dict(asof='2026-12-17',full=t,stress=t)
            with patch.object(agents,'MEM',root),patch.object(agents,'HERE',root),patch.object(
                    agents,'ask',side_effect=list(map(json.dumps,responses))) as ask,patch(
                    'experiment.measure_many',return_value=[result(.5),result(.8)]),patch('publish.submit') as submit:
                discovery.daily(agents)
                discovery.daily(agents)
                self.assertEqual(ask.call_count,6)
                submit.assert_not_called()
                entry = discovery.read(root/'discovery'/'catalog.json')['experiments'][0]
                self.assertEqual(entry['primary'],'discover:new_category:mean(close,5)')
                self.assertEqual(entry['decision'],'reject')

    def test_weekly_requires_candidate_dates(self):
        import datetime as dt
        today = dt.date(2026,12,17)
        key = '32026110108'
        dates = pd.bdate_range('2026-11-02',periods=20).strftime('%Y-%m-%d')
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(run,MODE='nightly',NOW=today,
                REG=Path(tmp)/'registry.json',FORMULAS={key:'discover:response:rank(close,5)'}):
            for breadth in (10,20):
                reg = dict(week='2026-50',month='2026-12',pool={'20261217':.5},
                           active={},shadow={key:'2026-11-01'})
                events = pd.DataFrame([dict(date=day,method='breakout',hit=0,price_hit=0) for day in dates]+
                    [dict(date=dates[i%breadth],method='challenger_'+key,hit=1,price_hit=1) for i in range(100)])
                with patch('promotion.authorized',return_value=True):
                    run.research(reg,events,'2026-12-17')
                self.assertEqual(key in reg['active'],breadth==20)
                self.assertEqual(key in reg['shadow'],breadth<20)
