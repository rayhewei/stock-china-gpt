"""Regression checks for full-universe data ingestion."""
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import fetch
import industries


class ExpansionTests(unittest.TestCase):
    def test_zero_volume_reference_close(self):
        valid = dict(day='2024-11-05',open=10,high=11,low=9,close=10,volume=5)
        reference = dict(day='2024-11-06',open=0,high=0,low=0,close=10,volume=0)
        with TemporaryDirectory() as tmp, patch.object(fetch,'DATA',Path(tmp)),patch.object(fetch,'urlopen') as get:
            get.return_value.__enter__.return_value.read.return_value=json.dumps([valid,reference])
            fetch.update('SH688089')
            path=Path(tmp)/'SH688089.csv'
            self.assertIn(valid['day'],path.read_text())
            self.assertNotIn(reference['day'],path.read_text())
            reference['volume']=1
            get.return_value.__enter__.return_value.read.return_value=json.dumps([reference])
            with self.assertRaises(ValueError):
                fetch.update('SH688089')

    def test_expand_same_day_snapshot(self):
        today=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'StockTicker.txt').write_text('SH600000\nSZ000001')
            path=root/(today+'.json')
            path.write_text(json.dumps({'SH600000':{'BOARD_NAME':'frozen'}}))
            rows=[dict(SECURITY_CODE=c,BOARD_NAME='new',NOTICE_DATE=today) for c in ('600000','000001')]
            with patch.multiple(industries,ROOT=root,STORE=root),patch.object(industries,'page',return_value=dict(pages=1,data=rows)) as get:
                industries.refresh()
                industries.refresh()
                get.assert_called_once_with(1)
            data=json.loads(path.read_text())
            self.assertEqual(data['SH600000']['BOARD_NAME'],'frozen')
            self.assertEqual(data['SZ000001']['BOARD_NAME'],'new')
