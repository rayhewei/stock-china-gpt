import unittest
import numpy as np
import pandas as pd
from architecture_eval import panel, compare, select, interval


class StudyTests(unittest.TestCase):
    def test_same_calendar_and_mature_only(self):
        dates = pd.bdate_range("2025-01-01",periods=250).strftime("%Y-%m-%d")
        d = pd.DataFrame(dict(date=dates,open=10.,high=11.,low=9.,close=10.,volume=100))
        _,rows = panel({"a":d,"b":d.iloc[1:]},dates)
        self.assertEqual(rows.day.max(),244)
        self.assertEqual(rows[rows.code=="b"].end.min(),490)
        self.assertFalse(rows.hit.any())

    def test_cooldown(self):
        frame = pd.DataFrame(dict(code=["a"]*6,day=range(6),score=.6))
        self.assertEqual(select(frame,.5).day.tolist(),[0,5])
        self.assertTrue(select(frame,.7).empty)

    def test_cutoff_and_paired_interval(self):
        frame = pd.DataFrame(dict(code=list("abcdefgh"),day=[1,1]+[2]*6,hit=[False]*7+[True]))
        metrics,_ = compare(frame,2,np.arange(8)/10)
        self.assertAlmostEqual(metrics["cutoff"],.099)
        self.assertEqual(metrics["top_calls"],5)
        self.assertEqual(metrics["top_hits"],1)
        np.testing.assert_array_equal(interval(np.zeros(23)),[0,0])
