import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
import blend, synthesis, run, agents

PLAN = dict(weights=[3,1,3,1],threshold=6,primary='weighted')
PARTS = dict(quant='fast+slow',candles='candle:long_lower_shadow:',discovery='discover:test:rank(volume,20)')
STATE = dict(components=PARTS,ensemble_learning=PLAN)


class SynthesisTests(unittest.TestCase):
    def test_learner_maturity_and_abstention(self):
        votes = np.ones((150,4),int)
        trend = np.ones(150,int)
        truth = np.ones(150,int)
        original = blend.learn(votes,trend,truth,PLAN)
        self.assertFalse(original[:40,1:].any())
        self.assertTrue(original[40].all())
        truth[41:] = 0
        changed = blend.learn(votes,trend,truth,PLAN)
        np.testing.assert_array_equal(original[:46],changed[:46])
        self.assertFalse(changed[-1,1:].any())
        votes[:,2] = 0
        self.assertFalse(blend.learn(votes,trend,truth,PLAN)[:,0].any())

    def test_validation(self):
        self.assertEqual(blend.decode(blend.encode(STATE))['components'],PARTS)
        for bad in (dict(threshold=3),dict(weights=[1,1,1,False]),dict(primary='unknown')):
            with self.assertRaises(ValueError):
                synthesis.check_plan(dict(PLAN,**bad))
        with self.assertRaises(ValueError):
            blend.encode(dict(STATE,components=dict(PARTS,quant='eval(close)')))

    def test_replay_parity(self):
        rng = np.random.default_rng(92)
        c = 10*np.exp(rng.normal(0,.045,2500).cumsum())
        d = pd.DataFrame(dict(date=pd.bdate_range(end='2026-12-17',periods=len(c)).strftime('%Y-%m-%d'),
                              open=c*.99,high=c*1.03,low=c*.91,close=c,volume=rng.integers(100,1000,len(c))))
        days = pd.Index(d.date)
        key=42026121708
        for primary in blend.METHODS:
            src=blend.encode(dict(STATE,ensemble_learning=dict(PLAN,primary=primary)))
            test=list(run.evaluate('X',d,days,[],candidates={'synthesis_plan':src}))
            with patch.dict(run.FORMULAS,{str(key):src}):
                live=list(run.evaluate('X',d,days,[key]))
            def rows(data,name):
                return [(r['date'],r['status']) for r in data if r['method']==name]
            self.assertTrue(rows(test,'union'))
            self.assertEqual(rows(test,primary),rows(live,'challenger_'+str(key)))

    def test_uncertainty(self):
        with tempfile.TemporaryDirectory() as tmp:
            records = pd.DataFrame([dict(date=i,method=name,hit=i%2)
                for i in range(100) for name in ('weighted',*blend.NAMES)])
            result = synthesis.block_intervals(records,'weighted',Path(tmp))
            self.assertTrue(all(d['low']==d['high']==0 for d in result.values()))
            self.assertEqual(len(result),4)

    def test_gates(self):
        table = {k:dict(precision=.3,lower95=.27) for k in (*blend.NAMES,*run.BASE_NAMES)}
        table['weighted'] = dict(n=400,dates=60,precision=.55,lower95=.5)
        bounds = {k:dict(low=.05) for k in blend.NAMES}
        state = dict(STATE,comparison=dict(full=table,stress=table,block_intervals=bounds),
                     meta_learning=dict(nominate=True),reviewer=dict(approve=True),evolution=dict(advance=True))
        self.assertTrue(synthesis.qualifies(state))
        state['reviewer']['approve'] = False
        self.assertFalse(synthesis.qualifies(state))
        state['reviewer']['approve'] = True
        bounds['candles']['low'] = -.01
        self.assertFalse(synthesis.qualifies(state))

    def test_daily_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(agents,'MEM',Path(tmp)), patch.object(agents,'ask') as ask:
            folder = Path(tmp)/'synthesis'
            folder.mkdir()
            agents.save(folder/(agents.TODAY+'.json'),dict(STATE,complete=True,research_synthesis={}))
            synthesis.daily(agents)
            ask.assert_not_called()
