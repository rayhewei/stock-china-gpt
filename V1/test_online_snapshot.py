"""Hosted feed tests. Never connect to a remote service or change live research state."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import online_snapshot as online


class OnlineSnapshotTests(unittest.TestCase):
    day = '2026-12-29'

    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.clock = self.enterContext(patch.object(online, 'datetime'))
        self.clock.now.return_value = datetime.fromisoformat(self.day+'T18:00:00+08:00')
        (self.root/'ticker_names.csv').write_text('code,name_cn\nSZ002642,荣联科技\n',encoding='utf8')
        a = dict(code='SZ002642', method='pullback', wins=3, n=3, private_notes='HIDDEN')
        b = dict(code='SZ002642', method='reversal', wins=5, n=5)
        self.screens = {
            5: dict(asof=self.day, horizon=5, total=100, coverage=95,
                    qualified=[a,b], signals=[dict(a, close=10.51),dict(b, close=10.51)],
                    author='HIDDEN'),
            10: dict(asof=self.day, horizon=10, total=100, coverage=95, qualified=[b],
                     signals=[dict(b,close=10.51,confirmed=True)])
        }

    def archive(self):
        for h,screen in self.screens.items():
            path = self.root/'state'/'daily_screen'/str(h)/(self.day+'.json')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(screen))

    def test_archive_binds_receipt_to_ticker_method_horizon_date_and_record(self):
        self.archive()
        path = self.root/'state'/'forward'/'confirmed_alerts'/'5.json'
        path.parent.mkdir(parents=True)
        receipt = dict(prior_n=5, prior_wins=5, verified='Slack receipt, HIDDEN')
        path.write_text(json.dumps({
            self.day+'/SZ002642/reversal':receipt,
            self.day+'/SZ002642/pullback':receipt,
            '2026-12-28/SZ002642/pullback':dict(receipt,prior_n=3,prior_wins=3),
        }))
        result = online.snapshot(self.root,self.day)
        self.assertNotIn('HIDDEN',json.dumps(result))
        self.assertEqual(set(result), {'day','targets'})
        self.assertEqual(result['day'],self.day)
        five,ten = (result['targets'][k] for k in ('5','10'))
        self.assertEqual(set(five), {'coverage','total','qualified','signals'})
        self.assertEqual([r['confirmed'] for r in five['signals']], [False,True])
        self.assertFalse(ten['signals'][0]['confirmed'])
        self.assertEqual(five['signals'][1], dict(code='SZ002642',name='荣联科技',method='reversal',
                                                 wins=5,n=5,close=10.51,confirmed=True))
        self.assertEqual([r['n'] for r in five['qualified']],[3,5])

    def test_live_uses_validated_reports_and_explicit_delivery_only(self):
        with patch('daily_screen.build',side_effect=lambda root,h:self.screens[h]) as build:
            targets = online.snapshot(self.root,delivered=[10])['targets']
            self.assertEqual(build.call_count,2)
            self.assertTrue(targets['10']['signals'][0]['confirmed'])
            self.assertTrue(all(not r['confirmed'] for r in targets['5']['signals']))
            self.screens[10]['asof'] = '2026-12-28'
            with self.assertRaises(ValueError):
                online.snapshot(self.root)
            self.screens[5]['asof'] = '2026-12-28'
            with self.assertRaises(online.StaleClose):
                online.snapshot(self.root,delivered=[5,10])

    def test_reject_missing_or_malformed_archive(self):
        with self.assertRaises(FileNotFoundError):
            online.snapshot(self.root,self.day)
        for change in (dict(asof='2026-12-28'),dict(horizon=10),dict(coverage=94),
                       dict(signals=[],qualified=[dict(code='SZ002642',method='pullback',wins=9,n=10)]),
                       dict(qualified=[]),dict(signals=[dict(self.screens[5]['signals'][0],close=float('nan'))])):
            with self.subTest(change=change),patch.dict(self.screens[5],change):
                self.archive()
                with self.assertRaises(ValueError):
                    online.snapshot(self.root,self.day)
        for day in ('../other','20261229','2026-12-30'):
            with self.assertRaises(ValueError):
                online.snapshot(self.root,day)

    def test_empty_signal_set_is_a_real_result(self):
        self.screens[10].update(qualified=[],signals=[])
        self.archive()
        ten = online.snapshot(self.root,self.day)['targets']['10']
        self.assertEqual(ten,dict(coverage=95,total=100,qualified=[],signals=[]))

    def test_cli_does_not_write_stale_payload(self):
        dest = self.root/'snapshot.json'
        with patch('daily_screen.build',side_effect=lambda root,h:self.screens[h]), \
                patch.object(online,'__file__',str(self.root/'online_snapshot.py')):
            self.clock.now.return_value = datetime.fromisoformat('2026-12-30T01:00:00+08:00')
            args = ['--output',str(dest),'--delivered','5']
            online.main(args)
            self.assertFalse(dest.exists())
            self.clock.now.return_value = datetime.fromisoformat(self.day+'T18:00:00+08:00')
            online.main(args)
            self.assertEqual(json.loads(dest.read_bytes()),online.snapshot(self.root,delivered=[5]))
