import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

import pandas as pd
import brain_memory as memory
import miss_review as review


class MissReviews(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))/'V1'
        self.day = '2026-12-24'
        self.row = dict(code='X',method='breakout',date='2026-12-01',end='2026-12-15',
                        hit=0,status='below_threshold',qualifying_methods=1)
        self.api = SimpleNamespace(HERE=self.root,MODEL='fixture',ask=Mock(side_effect=[
            json.dumps(dict(observed_miss='Below target',hypothesis='Weak reversal',uncertainty='One observation')),
            json.dumps(dict(lesson='Check reversals',next_test='Run a paired control',falsifier='No precision gain'))]))

    def test_maturity_and_ownership(self):
        rows = pd.DataFrame([self.row,dict(self.row,code='Y',hit=1,status='hit'),
            dict(self.row,code='Z',qualifying_methods=0),dict(self.row,code='T',end='2027-01-01'),
            dict(self.row,code='P',hit=None,status='pending')])
        for _ in range(2):
            review.ingest(self.root,10,rows,self.day)
        self.assertEqual(review.brief(self.root,self.day)['open'],1)
        self.assertFalse(review.brief(self.root,self.day,'director')['cases'])
        self.assertFalse(review.brief(self.root,'2026-12-14')['cases'])
        for expected in ('failure_analyst','ten_director'):
            self.assertEqual(review.review_one(self.api,self.day)['role'],expected)
        self.assertIsNone(review.review_one(self.api,self.day))
        result = review.brief(self.root,self.day,'ten_quant')
        self.assertEqual(result['open'],0)
        self.assertEqual(result['cases'][0]['lesson']['lesson'],'Check reversals')
        self.assertFalse(review.brief(self.root,self.day,'reviewer'))

    def test_legacy_confirmation_and_failed_review(self):
        path = self.root/'state'/'forward'/'confirmed_alerts'/'5.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'2026-12-01/X/breakout':{'prior_n':3}}))
        rows = pd.DataFrame([dict(self.row,qualifying_methods=0)])
        review.ingest(self.root,5,rows,self.day)
        with patch.object(memory,'DAILY_LIMIT',0):
            self.assertEqual(review.review_one(self.api,self.day)['state'],'miss_review_deferred')
        self.api.ask.assert_not_called()
        self.api.ask.side_effect = ['{}']
        self.assertEqual(review.review_one(self.api,self.day)['state'],'miss_review_retry')
        self.assertEqual(review.brief(self.root,self.day)['open'],1)
        self.assertIsNone(review.review_one(self.api,self.day))
        self.assertEqual(review.brief(self.root,self.day)['cases'][0]['evidence']['source'],'confirmed_alert')

    def test_replay_uses_only_preceding_volume_and_completed_history(self):
        out = self.root/'out'
        out.mkdir(parents=True)
        data = self.root.parent/'StockData'
        data.mkdir()
        dates = pd.bdate_range('2026-04-01',periods=52).strftime('%Y-%m-%d')
        bars = pd.DataFrame(dict(date=dates,volume=100))
        bars.loc[44,'volume'] = 201
        bars.to_csv(data/'X.csv',index=False)
        (out/'summary.json').write_text(json.dumps(dict(asof=self.day,horizon=5)))
        records = [dict(self.row,date=dates[i],end=dates[i+5],hit=int(i<44),
                        status='hit' if i<44 else 'below_threshold') for i in (20,26,32,44)]
        pd.DataFrame(records).to_csv(out/'signals.csv',index=False)
        key = review.historical(self.root,5,'X','breakout',dates[44])
        self.assertTrue(key.startswith('historical/'))
        self.assertEqual(review.review_one(self.api,self.day)['role'],'failure_analyst')
        self.assertEqual(review.review_one(self.api,self.day)['role'],'director')
        result = review.check_volume_proposal(self.root,key)
        self.assertEqual(result['filtered'],[0,1])
        self.assertEqual(result['baseline'],[3,4])
        self.assertEqual(review.brief(self.root,self.day)['cases'][0]['follow_up'],result)
