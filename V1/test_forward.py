import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import unittest
import pandas as pd
import forward as f
import supervisor


class ForwardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.days = pd.bdate_range('2027-01-04',periods=13).strftime('%Y-%m-%d')
        self.d = pd.DataFrame(dict(date=self.days,open=10.,close=10.,high=10.1,low=9.,volume=5))

    def save(self,h,i=0,code='X'):
        now = datetime.fromisoformat(self.days[i]+'T16:00:00+08:00')
        with patch.object(f,'capture',return_value=dict(policies={'test':[code],'skip':[]})):
            f.record(self.root,now,self.days[:i+1],{},h)

    def test_frozen_both_horizons(self):
        for h in [5,10]:
            self.save(h)
            self.save(h,code='Y')
            self.save(h,1)
            table,done = f.settle(self.root,self.days[:h],{'X':self.d},h)
            self.assertTrue(done.empty)
            self.assertEqual(table.loc['test','pending'],1)
            self.assertEqual(table.loc['test','overlaps'],1)
            self.assertEqual(table.loc['skip','issued'],0)
            self.d.loc[1,'high']=20
            self.d.loc[h,'high']=11.01 if h==5 else 11.51
            table,done = f.settle(self.root,self.days,{'X':self.d},h)
            self.assertEqual(done.first_hit.iloc[0],self.days[h])
            self.d.loc[h,'high']=10
            self.assertEqual(f.settle(self.root,self.days,{'X':self.d},h)[0].loc['test','wins'],1)

    def test_no_backfill(self):
        for timestamp in ['2027-01-04T14:59:00+08:00','2027-01-05T16:00:00+08:00']:
            f.record(self.root,datetime.fromisoformat(timestamp),self.days[:1],{},5)
        self.assertEqual(list(self.root.iterdir()),[])

    def test_no_entry(self):
        self.save(10)
        self.d.loc[1,'volume']=0
        self.d.loc[2,'high']=15
        table,done=f.settle(self.root,self.days,{'X':self.d},10)
        self.assertEqual(done.status.iloc[0],'no_entry')
        self.assertEqual(table.loc['test','precision'],0)

    def test_volume(self):
        d = pd.DataFrame(dict(volume=[10]*20+[2,3,4,5]))
        self.assertTrue(f.volume_rebound(d))
        d.loc[20,'volume']=10
        self.assertFalse(f.volume_rebound(d))

    def test_probe(self):
        row = dict(attempts=4,error='timed out',time='2026-12-22T02:00')
        chief = dict(result={},time='2026-12-22T04:00')
        self.assertFalse(supervisor.retry_available(row,{}))
        self.assertTrue(supervisor.retry_available(row,chief))
        self.assertFalse(supervisor.retry_available(dict(row,attempts=5),chief))
        self.assertFalse(supervisor.retry_available(dict(row,error='quota'),chief))
