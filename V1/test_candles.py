import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import numpy as np
import candles, agents, run, models


def bars(values):
    d = pd.DataFrame(values,columns=['open','high','low','close'])
    d['date'] = pd.bdate_range('2026-01-05',periods=len(d))
    d['volume'] = 100
    return d


class CandleTests(unittest.TestCase):
    def test_geometry(self):
        d = bars([(13,14,12,13)]*5+[(12,13,11,12),(10,10.55,8,10.5)])
        flags = candles.detect(d)
        self.assertEqual(tuple(flags),candles.PATTERNS)
        self.assertTrue(flags['hammer'].iloc[-1])
        self.assertFalse(flags['inverted_hammer'].iloc[-1])
        self.assertFalse(any(s.any() for s in candles.detect(bars([(10,10,10,10)])).values()))

    def test_multiday(self):
        d = bars([(12,13,9,10),(9,13,8,12.5),(12.5,14,12,13)])
        flags = candles.detect(d)
        self.assertTrue(flags['bullish_engulfing'].iloc[1])
        self.assertTrue(flags['three_outside_up'].iloc[2])
        d.loc[1,'volume'] = 0
        self.assertFalse(candles.detect(d)['three_outside_up'].iloc[2])
        m = bars([(12,12.1,9.9,10),(9.5,9.9,9.1,9.6),(10,12,9.8,11.7)])
        self.assertTrue(candles.detect(m)['morning_star'].iloc[-1])
        r = bars([(10,15,9,14),(14,14,12,13),(13,14,11,12),(12,13,10,11),(11,17,11,16)])
        self.assertTrue(candles.detect(r)['rising_three_methods'].iloc[-1])

    def test_causal_and_publication_parity(self):
        rng = np.random.default_rng(22)
        prices = 10*np.exp(np.cumsum(rng.normal(0,.045,2000)))
        d = bars([(p,p*1.079,p*.999,p*1.075) for p in prices])
        d.date = pd.bdate_range(end='2026-12-31',periods=len(d))
        short,full = candles.detect(d.iloc[:-50]),candles.detect(d)
        for name in short:
            pd.testing.assert_series_equal(short[name],full[name].iloc[:-50])
        raw = 'candle:bullish_marubozu:'
        formulas = {'raw':raw,'combo':raw+'fast+slow','control':'fast+slow'}
        batch = models.signals(d,candidates=formulas)
        self.assertTrue(batch['raw'].any())
        self.assertFalse(batch['raw'][d.date.dt.year<2026].any())
        pd.testing.assert_series_equal(batch['combo'],batch['raw'] & batch['control'])
        with patch.dict(run.FORMULAS,{'22026121720':formulas['combo']}):
            pd.testing.assert_series_equal(run.predict(d,22026121720)['challenger_22026121720'],batch['combo'])
        with self.assertRaises(ValueError):
            candles.split('candle:unknown:day+volume')

    def test_resumable_separate_review(self):
        with tempfile.TemporaryDirectory() as root, patch.object(agents,'MEM',Path(root)), patch(
                'experiment.candle_screen',return_value={'results':{},'engineer':'candle:hammer:'}) as screen, patch(
                'agents.ask',side_effect=['{"approve":false}','{"advance":false}']) as ask, patch(
                'experiment.decide',return_value='reject'):
            stamp = agents.SLOT.strftime('%Y-%m-%d-%H%M')
            (Path(root)/(stamp+'.json')).write_text(json.dumps(dict(complete=True,candidates=['day+peak'])))
            agents.candle_cycle()
            agents.candle_cycle()
            screen.assert_called_once()
            self.assertEqual(ask.call_count,2)
