"""The online hit breakdown uses only frozen identities and completed windows."""
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import online_hits


class HitDetailsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd())))
        (self.root / '10d15').mkdir()
        self.code = 'SH688030'
        self.days = []
        day = date(2026, 1, 5)
        while len(self.days) < 70:
            if day.weekday() < 5:
                self.days.append(day.isoformat())
            day += timedelta(days=1)
        self.calendar = self.root / 'calendar.json'
        self.calendar.write_text(json.dumps(self.days))
        self.bars = [dict(date=d, open=10, high=10.5, low=9, close=10, volume=100)
                     for d in self.days]
        self.bars_file = self.root / (self.code + '.csv')
        self.request = dict(day=self.days[15], horizon=5, code=self.code, method='pullback',
                            close=10, n=3, wins=3, needHistory=True, needOutcome=True)
        self.rows = [self.call(i) for i in (0, 5, 10)]
        self.call(15)
        self.write(self.bars_file, self.bars)
        self.report = self.root / 'signals.csv'
        self.write(self.report, self.rows)

    @staticmethod
    def write(path, rows):
        with path.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def call(self, i, h=5):
        threshold = 11 if h == 5 else 11.5
        self.bars[i + 1]['high'] = 22
        self.bars[i + 2]['high'] = threshold
        self.bars[i + 3]['high'] = threshold + .001
        self.bars[i + 4].update(high=20, volume=0)
        self.bars[i + h]['high'] = 12
        return dict(code=self.code, method='pullback', date=self.days[i], close=10,
                    status='hit', entry=10, end=self.days[i + h], hit='1.0', price_hit=0,
                    first_hit=self.days[i + 3], peak_return=1)

    def read(self, i=20, requests=None):
        return online_hits.details(self.root, self.root,
                                   [self.request] if requests is None else requests, self.days[i])

    def test_first_and_best_tradable_high_are_not_the_raw_peak(self):
        result, = self.read()
        self.assertEqual([r['day'] for r in result['history']], self.days[:15:5])
        self.assertEqual(result['outcome'], dict(
            status='hit', day=self.days[15], entryDay=self.days[16], entry=10,
            firstDay=self.days[18], firstHigh=11.001, peakDay=self.days[20],
            peakHigh=12, end=self.days[20]))

    def test_ten_sessions_separate_threshold_and_reports(self):
        for bar in self.bars:
            bar.update(high=10.5, volume=100)
        rows = [self.call(i, 10) for i in (0, 10, 20)]
        self.call(30, 10)
        self.write(self.bars_file, self.bars)
        self.write(self.root / '10d15' / 'signals.csv', rows)
        self.request.update(day=self.days[30], horizon=10)
        result, = self.read(40)
        self.assertEqual(len(result['history']), 3)
        self.assertEqual(result['outcome']['firstHigh'], 11.501)
        self.assertEqual(result['outcome']['end'], self.days[40])

    def test_no_lookahead_even_after_early_crossing(self):
        result, = self.read(19)
        self.assertNotIn('outcome', result)
        self.request['needHistory'] = False
        self.assertEqual(self.read(19), [])
        self.assertEqual(self.read(20)[0]['outcome']['status'], 'hit')

    def test_no_entry_miss_and_missing_bar(self):
        self.request['needHistory'] = False
        self.bars[16].update(low=10, high=10)
        self.write(self.bars_file, self.bars)
        self.assertEqual(self.read()[0]['outcome'], dict(status='no_entry', end=self.days[20]))
        self.bars[16].update(high=21)
        self.bars[18].update(high=11)
        self.bars[20].update(high=11)
        self.write(self.bars_file, self.bars)
        self.assertEqual(self.read()[0]['outcome']['status'], 'miss')
        self.write(self.bars_file, self.bars[:17] + self.bars[18:])
        self.assertEqual(self.read()[0]['outcome']['status'], 'missing_bar')

    def test_history_and_prospective_call_are_independent(self):
        # A later report may settle the live call, change policy or add new rows.
        extra = self.call(15)
        self.write(self.report, self.rows + [extra, dict(extra, method='breakout')])
        self.assertEqual(len(self.read()[0]['history']), 3)
        self.request['needOutcome'] = False
        self.assertNotIn('outcome', self.read()[0])
        self.request['needOutcome'] = True
        self.write(self.report, [dict(row, method='breakout') for row in self.rows])
        result, = self.read()
        self.assertNotIn('history', result)
        self.assertEqual(result['outcome']['status'], 'hit')

    def test_wrong_or_overlapping_histories_never_replace_frozen_counts(self):
        for field, val in (('date', self.days[0]), ('date', self.days[4]),
                           ('first_hit', self.days[7]), ('end', self.days[11]),
                           ('hit', '0'), ('entry', 11), ('close', 11),
                           ('peak_return', .2), ('method', 'breakout')):
            with self.subTest(field=field):
                self.write(self.report, [self.rows[0], dict(self.rows[1], **{field: val}), self.rows[2]])
                result, = self.read()
                self.assertNotIn('history', result)
                self.assertEqual(result['outcome']['status'], 'hit')

    def test_365_day_boundary(self):
        prior_date = (date.fromisoformat(self.days[15]) - timedelta(days=365)).isoformat()
        self.days[0] = self.rows[0]['date'] = self.bars[0]['date'] = prior_date
        self.calendar.write_text(json.dumps(self.days))
        self.write(self.bars_file, self.bars)
        outside = dict(self.rows[0], date=(date.fromisoformat(prior_date) -
                                           timedelta(days=1)).isoformat())
        self.write(self.report, [outside, *self.rows])
        self.assertEqual(len(self.read()[0]['history']), 3)
        self.request.update(n=12, wins=11)
        self.assertNotIn('history', self.read()[0])

    def test_standard_record_includes_older_loss_in_total(self):
        rows = [self.call(i) for i in range(0, 60, 5)]
        self.bars[3]['high'] = self.bars[4]['high'] = self.bars[5]['high'] = 11
        rows[0].update(hit='0.0', status='below_threshold', first_hit='', peak_return=.1)
        self.write(self.report, rows)
        self.write(self.bars_file, self.bars)
        self.request.update(day=self.days[60], n=12, wins=11)
        result, = self.read(60)
        self.assertEqual([r['day'] for r in result['history']], self.days[5:60:5])
        self.request.update(n=11)
        self.assertEqual(self.read(60), [])

    def test_bad_forward_bar_does_not_corrupt_history_or_other_methods(self):
        self.bars[17].update(high=-1)
        self.write(self.bars_file, self.bars)
        result, = self.read()
        self.assertEqual(len(result['history']), 3)
        self.assertNotIn('outcome', result)
        self.request.update(close=10.01)
        self.assertEqual(self.read(), [])

    def test_invalid_or_empty_requests_do_not_open_files(self):
        with patch.object(Path, 'read_bytes', side_effect=AssertionError('Unneeded read')):
            self.assertEqual(self.read(requests=[]), [])
            for field, val in [('day', 'bad'), ('horizon', 6), ('code', '../quote'),
                               ('method', 'foo'), ('close', float('inf')),
                               ('wins', 0), ('n', True), ('needOutcome', 1)]:
                self.assertEqual(self.read(requests=[dict(self.request, **{field: val})]), [])

    def test_outcome_without_report_or_method(self):
        self.request.update(method='challenger_111', needHistory=False)
        self.report.rename(self.root / 'unavailable.csv')
        self.assertEqual(self.read()[0]['outcome']['status'], 'hit')
        self.calendar.write_text(json.dumps(self.days + self.days[-1:]))
        self.assertEqual(self.read(), [])


if __name__ == '__main__':
    unittest.main()
