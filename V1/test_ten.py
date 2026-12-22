import unittest
import pandas as pd
import models
import run


class TenDayTests(unittest.TestCase):
    def setUp(self):
        self.days = pd.bdate_range('2026-01-02',periods=12).strftime('%Y-%m-%d')
        self.d = pd.DataFrame(dict(date=self.days,open=10.,close=10.,high=11.5,low=9.,volume=100))

    def test_strict_and_timing(self):
        for day,price,hit in [(1,13.,0),(11,12.,0),(10,11.50,0),(10,11.51,1),(2,12.,1)]:
            d = self.d.copy()
            d.loc[day,'high'] = price
            rows = list(run.evaluate_masks('X',d,self.days,{'x':d.volume>0},10))
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[1]['status'],'pending')
            self.assertEqual(rows[0]['target'],11.51)
            self.assertEqual(rows[0]['hit'],hit)
            self.assertEqual(models._targets(d.open,d.high,d.low,d.volume,len(d),10)[0],hit)
            if hit:
                self.assertEqual(rows[0]['first_hit'],self.days[day])

    def test_entry_and_locked(self):
        d = self.d
        d.loc[1,'open'] = 11.
        d.loc[5,'high'] = 12.
        for locked in (False,True):
            if locked:
                d.loc[1,'low'] = d.loc[1,'high']
                d.loc[5,'high'] = 14.
            row = next(run.evaluate_masks('X',d,self.days,{'x':d.volume>0},10))
            self.assertEqual(row['hit'],0)
