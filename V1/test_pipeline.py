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


class PipelineTests(unittest.TestCase):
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
            self.assertIn('TEST',json.loads(send.call_args.args[0].data)['text'])
