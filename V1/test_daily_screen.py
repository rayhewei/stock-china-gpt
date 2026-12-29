"""Local synthetic dashboard archives. Never write research state or notify Slack."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import daily_screen


class DailyScreen(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))
        self.root = Path(temp)/'V1'
        self.root.mkdir()
        self.day = '2025-01-08'
        (self.root.parent/'StockTicker.txt').write_text('SH600000\nSZ000001\n')
        self.registry = dict(active={'12':{}},paused={'pullback':'hold'})
        for name in ('registry.json','registry_10d15.json'):
            (self.root/name).write_text(json.dumps(self.registry))
        self.pairs = [
            self.row('SH600000','breakout',11,12),self.row('SH600000','reversal',3,3),
            self.row('SH600000','pullback',5,5),self.row('SH600000','challenger_99',4,4),
            self.row('SZ000001','challenger_12',4,4),self.row('SZ000001','breakout',2,2),
            self.row('SZ000001','logistic',9,10)]
        self.live = [dict(r,date=self.day,close=10.25,alert=i<2,
                          qualifying_methods=2 if r['code']=='SH600000' else 0)
                     for i,r in enumerate(self.pairs) if i!=4]
        for r in self.live:
            r['n'] = float(r['n'])
        self.live.append(dict(code='SH600000',method='logistic',date=self.day,close=10.25,
                              alert=False,n='',wins='',dates='',precision='',qualifying_methods=2))

    @staticmethod
    def row(code,method,wins,n):
        return dict(code=code,method=method,wins=wins,n=n,dates=n,precision=wins/n)

    def reports(self,horizon=5,skip_alert=False,truncate=False,**changes):
        folder = self.root/'out' if horizon==5 else self.root/'out'/'10d15'
        folder.mkdir(exist_ok=True,parents=True)
        strong = [r for r in self.pairs if r['precision']>.9]
        alerts = [r for r in self.live if r['alert']]
        for name,rows,example in [('rolling_pairs',self.pairs,self.pairs[0]),
                                  ('rolling_over90',strong[1:] if truncate else strong,self.pairs[0]),
                                  ('latest',self.live,self.live[0]),
                                  ('alerts',alerts[1:] if skip_alert else alerts,self.live[0])]:
            with (folder/(name+'.csv')).open('w',newline='') as stream:
                writer = csv.DictWriter(stream,fieldnames=list(example))
                writer.writeheader()
                writer.writerows(rows)
        summary = dict(asof=self.day,coverage=2,total=2,horizon=horizon,threshold_pct=horizon+5,
                       alerts=1,alert_pairs=2,corroborated=1)
        summary.update(changes)
        (folder/'summary.json').write_text(json.dumps(summary))

    def test_historical_watchlist_is_separate_from_triggered_methods(self):
        self.reports()
        result = daily_screen.capture(self.root,5)
        self.assertEqual([r['method'] for r in result['qualified']],['breakout','reversal','challenger_12'])
        self.assertEqual(result['signals'],[
            dict(code='SH600000',method='breakout',wins=11,n=12,close=10.25),
            dict(code='SH600000',method='reversal',wins=3,n=3,close=10.25)])
        self.assertEqual(result,daily_screen.capture(self.root,5))
        archive = self.root/'state'/'daily_screen'/'5'/(self.day+'.json')
        self.assertEqual(json.loads(archive.read_text()),result)
        self.live = [self.live[-2]]
        self.reports(horizon=10,alerts=0,alert_pairs=0,corroborated=0)
        self.assertEqual(daily_screen.capture(self.root,10)['signals'],[])
        self.reports(alerts=0,alert_pairs=0,corroborated=0)
        with self.assertRaisesRegex(ValueError,'archived'):
            daily_screen.capture(self.root,5)
        self.assertEqual(json.loads(archive.read_text()),result)

    def test_source_integrity(self):
        for changes in [dict(coverage=1),dict(total=1),dict(asof='2025-01-09'),
                        dict(threshold_pct=15),dict(alerts=2),dict(corroborated=0),
                        dict(skip_alert=True),dict(truncate=True),dict(asof='2999-01-01')]:
            self.reports(**changes)
            with self.subTest(changes),self.assertRaises(ValueError):
                daily_screen.capture(self.root,5)
        self.live.append(self.live[0])
        self.reports()
        with self.assertRaises(ValueError):
            daily_screen.capture(self.root,5)
        self.assertFalse((self.root/'state').exists())

    def test_damaged_row_or_disagreement(self):
        for changes in [dict(close='NaN'),dict(qualifying_methods=1),dict(date='2025-01-07'),
                        dict(wins=11.1),dict(wins=12,precision=1),dict(alert=False)]:
            with self.subTest(changes),patch.dict(self.live[0],changes):
                self.reports()
                with self.assertRaises(ValueError):
                    daily_screen.build(self.root,5)
        self.reports()
        (self.root/'out'/'alerts.csv').write_text('')
        with self.assertRaises(ValueError):
            daily_screen.capture(self.root,5)

    def test_remote_registry_matches_check_revision(self):
        self.reports(horizon=10)
        revision = '1'*40
        (self.root/'registry_10d15.json').write_text(json.dumps(dict(active={},paused={})))
        with patch.object(daily_screen.subprocess,'check_output',return_value=json.dumps(self.registry)) as git:
            data = daily_screen.build(self.root,10,revision)
            self.assertEqual(len(data['qualified']),3)
            self.assertEqual(git.call_args.args[0],['git','show',revision+':V1/registry_10d15.json'])
            with self.assertRaises(ValueError):
                daily_screen.build(self.root,10,'main')
            self.assertEqual(git.call_count,1)

    def test_artifact_includes_named_files_without_modifying_inputs(self):
        import qualified_report
        (self.root/'ticker_names.csv').write_text(
            'code,name_cn\nSH600000,浦发银行\nSZ000001,平安银行\n',encoding='utf8')
        for h in (5,10):
            self.reports(horizon=h)
        original = (self.root/'out'/'alerts.csv').read_bytes()
        dest = qualified_report.publish_artifact(self.root)
        for folder in [dest,dest/'10d15']:
            for filename in ('alerts.csv','latest.csv'):
                with (folder/filename).open(encoding='utf-8-sig',newline='') as f:
                    first = next(csv.DictReader(f))
                    self.assertEqual(first['name_cn'],'浦发银行')
        with (dest/f'qualified-{self.day}.csv').open(encoding='utf-8-sig',newline='') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows),6)
        self.assertTrue(all(r['Chinese name (中文简称)'] for r in rows))
        self.assertEqual(original,(self.root/'out'/'alerts.csv').read_bytes())
        self.assertEqual(len(daily_screen.build(self.root,10)['signals']),2)
