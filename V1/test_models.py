"""Regression tests for the daily signal models."""
import unittest

import numpy as np
import pandas as pd

if __package__:
    from .models import BASE_NAMES, _targets, signals
else:
    from models import BASE_NAMES, _targets, signals


class ModelTests(unittest.TestCase):
    def test_t_plus_one_and_strict_threshold(self):
        bars = pd.DataFrame(dict(open=10., high=11., low=9., volume=100.), index=range(20))
        bars.loc[8, "high"] = 11.001

        def hits(end=20):
            return np.flatnonzero(_targets(bars.open, bars.high, bars.low, bars.volume, end)).tolist()

        self.assertEqual(hits(), [3, 4, 5, 6])
        self.assertEqual(hits(8), [])
        bars.loc[4, ["high", "low"]] = 10.
        bars.loc[5, "volume"] = 0.
        self.assertEqual(hits(), [5, 6])

    def test_future_invariance(self):
        rng = np.random.default_rng(123)
        dates = pd.bdate_range("2019-01-01", "2026-12-31")
        close = 20 * np.exp(rng.normal(0, .04, len(dates)).cumsum())
        bars = pd.DataFrame(dict(date=dates, open=close, high=close * 1.03,
                                 low=close * .97, close=close,
                                 volume=rng.integers(1, 1000, len(dates))), index=dates)
        first = signals(bars.iloc[:-80], seed=37)
        full = signals(bars, seed=37)
        base = signals(bars)
        candidates = {'challenger_10':'volume+peak','challenger_11':'slow*day-fast'}
        batch = signals(bars,candidates=candidates)
        for name,expression in candidates.items():
            solo = signals(bars,int(name.split('_')[1]),expression)
            pd.testing.assert_series_equal(batch[name],solo[name])
        for name in BASE_NAMES:
            pd.testing.assert_series_equal(batch[name],base[name])
        self.assertEqual(tuple(base), BASE_NAMES)
        self.assertIn("challenger_37", full)
        self.assertTrue(any(s.any() for s in first.values()))
        for name, s in full.items():
            self.assertFalse(s.loc[:"2025"].any())
            pd.testing.assert_series_equal(s.iloc[:-80], first[name])
            if name in base:
                pd.testing.assert_series_equal(s, base[name])


if __name__ == "__main__":
    unittest.main()
