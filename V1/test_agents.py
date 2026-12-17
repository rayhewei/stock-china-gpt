import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
import formula, experiment, run


class AgentTests(unittest.TestCase):
    def test_interpreter(self):
        x = np.arange(26).reshape(2,13)
        np.testing.assert_allclose(formula.score('fast-0.5*volume',x),x[:,4]-.5*x[:,6])
        for expr in ['open("x")','day+volume[0]','day.__class__','fast**slow','volume/peak','fast+6*slow','fast+unknown','fast+True']:
            with self.assertRaises(ValueError):
                formula.validate(expr)

    def test_double_veto(self):
        table = {s:dict(lower95=.3) for s in run.BASE_NAMES}
        table['challenger_100000000'] = dict(n=400,dates=50,precision=.5,lower95=.45)
        rec = dict(results=dict(full=table,stress=table),date='2026-12-17',engineer='fast+slow',
                   reviewer=dict(approve=False),evolution=dict(advance=True))
        with patch('publish.submit') as send:
            self.assertEqual(experiment.decide(rec),'reject')
            rec['reviewer']['approve'] = True
            rec['evolution']['advance'] = False
            self.assertEqual(experiment.decide(rec),'reject')
            send.assert_not_called()
            rec['evolution']['advance'] = True
            experiment.decide(rec)
            send.assert_called_once()
            table['challenger_100000000']['n'] = 4
            self.assertEqual(experiment.decide(rec),'reject')

    def test_shadow_dispatch(self):
        key = 120261217
        with patch.dict(run.FORMULAS,{str(key):'fast+slow'}), patch.object(run,'signals') as call:
            run.predict(None,key)
            call.assert_called_once_with(None,key,'fast+slow')
        with self.assertRaises(KeyError):
            run.predict(None,199999999)

    def test_batch_filter(self):
        import agents
        self.assertEqual(agents.parse_candidates('["fast+slow","fast + slow","bad()","day*peak"]'),
                         ['fast+slow','day*peak'])
        with self.assertRaises(ValueError):
            agents.parse_candidates('["unknown+volume"]')

    def test_shortlist(self):
        def result(score,n):
            t = {name:dict(lower95=.3) for name in run.BASE_NAMES}
            t[experiment.KEY] = dict(n=n,dates=40,precision=.6,lower95=score)
            return dict(full=t,stress=t)
        with patch('experiment.measure_many',return_value=[result(.55,20),result(.42,350)]):
            best = experiment.screen(['fast+slow','volume+peak'],'late')
            self.assertEqual(best['engineer'],'volume+peak')
            self.assertEqual(len(best['trials']),2)

    def test_research_slots(self):
        import datetime as dt
        import agents
        for hour,minute,day,expected in [(8,29,16,20),(8,30,17,8),(12,30,17,12),(16,30,17,16),(20,30,17,20)]:
            now = dt.datetime(2026,12,17,hour,minute,tzinfo=agents.SHANGHAI)
            slot = agents.research_slot(now)
            self.assertEqual((slot.day,slot.hour,slot.minute),(day,expected,30))
