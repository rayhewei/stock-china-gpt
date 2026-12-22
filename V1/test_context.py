import unittest
import numpy as np
import pandas as pd
import context_study as study
import agents


class ContextTests(unittest.TestCase):
    def test_future_prices(self):
        dates = pd.bdate_range('2024-01-01','2026-03-01').strftime('%Y-%m-%d')
        prices = pd.DataFrame(np.exp(np.random.default_rng(17).normal(0,.01,(len(dates),8)).cumsum(0)),index=dates)
        old = study.market(prices.iloc[:-10])
        prices.iloc[-10:] *= 3
        new = study.market(prices)
        for a,b in zip(old[:3],new[:3]):
            pd.testing.assert_frame_equal(a,b.iloc[:-10])
        self.assertEqual(old[3],new[3])
        self.assertTrue(all(k not in v for k,v in new[3].items()))

    def test_peer_exclusion_and_notice(self):
        obs = {c:dict(BOARD_NAME='bank',NOTICE_DATE='2026-01-01',REPORTDATE='2025-09-30',
                      WEIGHTAVG_ROE=1,YSTZ=1,SJLTZ=1) for c in 'abcde'}
        obs['d']['NOTICE_DATE']='2026-01-04'
        obs['e']['BOARD_NAME']='other'
        w = pd.Series(dict(a=.7,b=.1,c=.2,d=.3,e=-.2))
        s = study.sectors('2026-01-02',w,obs)
        self.assertNotIn('d',s.index)
        self.assertEqual(s.loc['a','peers'],2)
        self.assertTrue(pd.isna(s.loc['e','industry_excess']))
        self.assertAlmostEqual(s.loc['a','industry_excess'],.15-.1)
        w['a'] = -.7
        self.assertAlmostEqual(study.sectors('2026-01-02',w,obs).loc['a','industry_excess'],.05)

    def test_abstain(self):
        frame = pd.DataFrame(dict(regime=['mixed','stress','expansion','expansion'],
            peer_excess=.1,strength=.9,industry_excess=[.1,.1,np.nan,.1],WEIGHTAVG_ROE=2,YSTZ=1,SJLTZ=2))
        masks = study.filters(frame)
        self.assertEqual(masks['selective'].tolist(),[False,False,True,True])
        self.assertEqual(masks['confirmed'].tolist(),[False,False,False,True])

    def test_rank_duplicates(self):
        result = agents.novel(['week+day','2*(day+week)','volume-day','volume*2-day*2','week-day'],['day+week'])
        self.assertEqual(result,['volume-day','week-day'])

    def test_equal_policy(self):
        data = pd.DataFrame(dict(date=range(50),hit=[0,1]*25))
        np.testing.assert_array_equal(study.paired_interval(data,data.hit>=0),[0.,0.])
