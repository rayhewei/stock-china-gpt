"""Exercise ticker grouping without authenticating or sending to Slack."""
import csv
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import notify


class TickerNotifications(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(notify, '__file__', str(self.root/'notify.py')))
        self.enterContext(patch.dict(os.environ, MODE='daily',
                                     SLACK='https://hooks.slack.com/services/Fake/Test/Only'))
        self.send = self.enterContext(patch.object(notify, 'urlopen'))
        self.send.return_value.__enter__.return_value.read.return_value = b'ok'
        self.today = '2026-12-23'
        clock = self.enterContext(patch.object(notify, 'datetime'))
        clock.now.return_value.date.return_value = self.today

    def report(self, rows, ten=False, with_names=False):
        folder = self.root/'out'
        if ten:
            folder /= '10d15'
        folder.mkdir(parents=True, exist_ok=True)
        with (folder/'alerts.csv').open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            fields = ['date','alert','code','method','close','wins','n']
            writer.writerow(fields + (['name_cn'] if with_names else []))
            writer.writerows(rows)

    def messages(self):
        return [json.loads(call.args[0].data)['text'] for call in self.send.call_args_list]

    def test_chinese_names_once_per_ticker_on_both_horizons(self):
        names = {'AAA':'甲方科技', 'BBB':'*ST乙方'}
        with patch.object(notify, 'load_names', return_value=names) as lookup:
            for ten in (False, True):
                self.report([[self.today,True,'AAA','pullback',10,3,3,'旧名'],
                             [self.today,True,'AAA','reversal',10,5,5,'旧名'],
                             [self.today,True,'BBB','breakout',20,11,12,'']],
                            ten=ten, with_names=True)
                notify.main(ten)
                lookup.assert_called_once_with(self.root.resolve())
                lookup.reset_mock()
        five, ten = self.messages()
        self.assertIn('5个交易日', five)
        self.assertIn('10个交易日', ten)
        for message in (five, ten):
            self.assertIn('AAA 甲方科技 收盘 10，2 种方法同向', message)
            self.assertEqual(message.count('甲方科技'), 1)
            self.assertNotIn('旧名', message)
            self.assertIn('pullback，Historical wins 3/3', message)
            self.assertIn('reversal，Historical wins 5/5', message)
            self.assertIn('BBB *ST乙方 breakout 收盘 20，Historical wins 11/12', message)

    def test_report_name_fallback_escaping_and_missing_names(self):
        self.report([[self.today,True,'AAA','breakout',10,3,3,'甲&乙\n<!channel>'],
                     [self.today,True,'BBB','pullback',12,4,4,' ']], with_names=True)
        with patch.object(notify, 'load_names', return_value={}):
            notify.main()
        message, = self.messages()
        self.assertIn('AAA 甲&amp;乙 &lt;!channel&gt; breakout 收盘 10', message)
        self.assertNotIn('<!channel>', message)
        self.assertEqual(len(message.splitlines()), 3)
        self.assertIn('BBB pullback 收盘 12', message)

    def test_one_ticker_separate_histories_and_horizons(self):
        first = [self.today,True,'AAA','breakout',10,3,3]
        self.report([first, [self.today,True,'BBB','logistic',8,4,4],
                     [self.today,True,'AAA','breakout',10,3.0,3.0],
                     [self.today,True,'AAA','logistic',10,11,12],
                     [self.today,False,'AAA','inactive',10,5,5],
                     ['2026-12-22',True,'AAA','stale',10,5,5]])
        self.report([[self.today,True,'AAA','breakout',10,6,6]], ten=True)
        notify.main()
        notify.main(ten=True)
        five, ten = self.messages()
        self.assertEqual(five.count('AAA'), 1)
        self.assertEqual(five.count('Historical wins'), 3)
        self.assertIn('2 种方法同向', five)
        self.assertIn('breakout，Historical wins 3/3 (100.00%) · 小样本', five)
        self.assertIn('logistic，Historical wins 11/12 (91.67%)', five)
        self.assertIn('BBB logistic 收盘 8，Historical wins 4/4', five)
        for ignored in ('14/15','inactive','stale','6/6'):
            self.assertNotIn(ignored, five)
        self.assertIn('AAA breakout 收盘 10，Historical wins 6/6', ten)
        self.assertNotIn('种方法同向', ten)
        for message in (five,ten):
            self.assertTrue(message.splitlines()[1].startswith('AAA '))
            self.assertNotIn('收盘观察', message)
            self.assertNotIn('历史命中按同一股票', message)
            self.assertNotIn('回测结果仍需前瞻验证', message)

    def test_batches_keep_ticker_intact_and_repeat_heading(self):
        self.report([[self.today,True,str(i),'first',10,3,3] for i in range(30)] +
                    [[self.today,True,'29','second',10,5,5]])
        notify.main()
        a,b = self.messages()
        self.assertEqual(a.splitlines()[0], b.splitlines()[0])
        self.assertNotIn('29 收盘', a)
        self.assertIn('29 收盘 10，2 种方法同向', b)
        self.assertEqual(b.count('Historical wins'), 2)

    def test_no_partial_send_for_conflicts_or_unqualified_pairs(self):
        base = [[self.today,True,str(i),'first',10,3,3] for i in range(31)]
        for extra in (['first',10,4,4],['second',11,3,3],['second',10,2,2]):
            self.report(base + [[self.today,True,'30',*extra]])
            with self.assertRaises(ValueError):
                notify.main()
            self.send.assert_not_called()

    def test_check_does_not_send(self):
        self.report([[self.today,True,'AAA','first',10,3,3]])
        with patch.dict(os.environ, MODE='check'):
            notify.main()
        self.send.assert_not_called()
