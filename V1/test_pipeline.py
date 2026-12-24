"""Check close-based vs executable outcomes and notification boundaries."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import run
import notify
from alert_policy import alert_mask


class PipelineTests(unittest.TestCase):
    def test_alert_sample_and_method_boundaries(self):
        # The fourth case is a loss followed by three wins, not a perfect history.
        cases = [(2,2), (3,3), (9,9), (3,4), (8,9), (9,10), (10,10), (10,11),
                 (18,20), (19,20), (None,None)]
        rows = pd.DataFrame(cases,columns=['wins','n'])
        rows['method'] = 'active'
        rows['lower95_method'] = .901
        rows['dates_method'] = 30
        self.assertEqual(alert_mask(rows,{'active'}).tolist(),[
            False,True,True,False,False,False,True,True,False,True,False])
        self.assertFalse(alert_mask(rows,{'other'}).any())
        pd.testing.assert_series_equal(alert_mask(rows,{'active'}),
            alert_mask(rows.assign(lower95_method=.05,dates_method=1),{'active'}))

    def test_perfect_sample_keeps_tickers_and_methods_separate(self):
        from neural_audit import audit
        records = pd.DataFrame([
            ('A','first',1,1), ('A','first',2,1), ('A','first',3,None),
            ('A','second',1,1), ('B','first',1,1),
            ('B','second',1,1), ('B','second',2,1), ('B','second',3,1),
        ],columns=['code','method','date','hit'])
        table = audit(records)
        self.assertEqual(table.loc[('first','A'),'n'],2)
        self.assertEqual(table[table.sample_gate].index.tolist(),[('second','B')])

    def test_calendar(self):
        days = pd.Index(pd.bdate_range('2026-01-05', periods=8).strftime('%Y-%m-%d'))
        bars = pd.DataFrame(dict(date=days,open=10,high=11,low=9,close=10,volume=5))
        bars.loc[[1,6],'high'] = 12
        bars = bars.drop(index=3)
        flags = pd.Series(True,index=bars.index)
        with patch.object(run,'signals',return_value={'test':flags}):
            first,second = list(run.evaluate('test',bars,days,[]))
        self.assertEqual(first['price_hit'],1)
        self.assertEqual(first['hit'],0)
        self.assertEqual(first['end'],days[5])
        self.assertEqual(second['status'],'pending')

    def test_slack(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(notify,'__file__',str(Path(tmp)/'notify.py')), patch.dict(os.environ, MODE='daily', SLACK='https://hooks.slack.com/services/Fake/Test/Only'), patch.object(notify,'urlopen') as send:
            out = Path(tmp)/'out'
            out.mkdir()
            today = str(run.NOW)
            report = out/'alerts.csv'
            report.write_text('date,alert,code,method,close,wins,n\n2000-01-01,True,X,test,10,10,10\n')
            notify.main()
            send.assert_not_called()
            with report.open('a') as f:
                f.write(f'{today},True,TEST,test,10,10,10\n')
            send.return_value.__enter__.return_value.read.return_value = b'ok'
            notify.main()
            send.assert_called_once()
            text = json.loads(send.call_args.args[0].data)['text']
            self.assertIn('TEST',text)
            self.assertIn('Historical wins 10/10 (100.00%)',text)
            self.assertNotIn('小样本',text)

    def test_slack_both_horizons_with_perfect_and_standard_samples(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(notify,'__file__',str(Path(tmp)/'notify.py')), patch.dict(os.environ, MODE='daily', SLACK='https://hooks.slack.com/services/Fake/Test/Only'), patch.object(notify,'urlopen') as send:
            send.return_value.__enter__.return_value.read.return_value = b'ok'
            for ten in (False,True):
                out = Path(tmp)/'out'
                if ten:
                    out = out/'10d15'
                out.mkdir()
                live = pd.DataFrame(dict(date=str(run.NOW),code=['A','B','C','D','E'],
                    method=['breakout','breakout','breakout','blocked','breakout'],close=10,
                    wins=[3.,11.,2.,3.,6.],n=[3.,12.,2.,3.,6.],
                    dates_method=30,lower95_method=[.91,.91,.91,.91,.70]))
                live['alert'] = alert_mask(live,{'breakout'})
                live[live.alert].to_csv(out/'alerts.csv',index=False)
                notify.main(ten)
                send.assert_called_once()
                text = json.loads(send.call_args.args[0].data)['text']
                target = '10个交易日 · 涨幅 >15%' if ten else '5个交易日 · 涨幅 >10%'
                self.assertEqual(text.splitlines()[0],f'V1 {run.NOW} · {target}')
                self.assertIn('A breakout 收盘 10，Historical wins 3/3 (100.00%) · 小样本',text)
                self.assertIn('B breakout 收盘 10，Historical wins 11/12 (91.67%)',text)
                self.assertIn('E breakout 收盘 10，Historical wins 6/6 (100.00%)',text)
                self.assertEqual(text.count('Historical wins'),3)
                self.assertEqual(text.count('小样本'),2)
                send.reset_mock()

    def test_slack_rejects_invalid_win_counts(self):
        for wins,n in [('1','1'),('3','4'),('9','10'),('3.5','3.5'),('11','10'),('nan','nan')]:
            with self.assertRaises(ValueError):
                notify.signal_line(dict(wins=wins,n=n))
