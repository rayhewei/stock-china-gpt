"""Exercise the full Actions handoff using synthetic reports and a fake HTTPS transport."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import online_publish as publisher
import online_snapshot
from qualified_report import report


class PublisherTests(unittest.TestCase):
    day = '2026-12-29'

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd())))
        self.output = self.root/'github-output'
        self.logs = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(self.logs))
        self.connection = self.enterContext(patch.object(publisher, 'HTTPSConnection'))
        self.http = self.connection.return_value
        self.enterContext(patch.object(publisher.time, 'sleep'))
        self.env = self.enterContext(patch.dict(publisher.os.environ, {
            'GITHUB_OUTPUT': str(self.output),
            'GITHUB_REPOSITORY': publisher.REPOSITORY,
            'GITHUB_REF': 'refs/heads/main',
            'GITHUB_WORKFLOW_REF': publisher.WORKFLOW,
            'GITHUB_EVENT_NAME': 'schedule',
            'MODE': 'daily', 'NOTIFY_5': 'failure', 'NOTIFY_10': 'success',
            'ACTIONS_ID_TOKEN_REQUEST_TOKEN': 'SECRET-runner',
            'ACTIONS_ID_TOKEN_REQUEST_URL': 'https://pipelines.actions.githubusercontent.com/job?api-version=2.0',
        }))
        for module in publisher, online_snapshot:
            clock = self.enterContext(patch.object(module, 'datetime'))
            clock.now.return_value = datetime.fromisoformat(self.day+'T18:00:00+08:00')
        self.enterContext(patch.object(publisher, '__file__', str(self.root/'online_publish.py')))
        self.names = {'SZ002642': '荣联科技'}
        (self.root/'ticker_names.csv').write_text('code,name_cn\nSZ002642,荣联科技\n', encoding='utf-8')
        record = dict(code='SZ002642', method='pullback', wins=3, n=3)
        self.screens = {
            h: dict(asof=self.day, horizon=h, total=100, coverage=97, qualified=[record],
                    signals=[dict(record, close=10.51)]) for h in (5, 10)
        }
        self.enterContext(patch('daily_screen.build', side_effect=lambda root, h: self.screens[h]))
        self.publisher_args = ['publish', str(self.root)]
        self.hit_args = ['hits', str(self.root), str(self.root/'StockData')]

    def tearDown(self):
        self.assertNotIn('SECRET', self.logs.getvalue())
        self.assertNotIn('SZ002642', self.logs.getvalue())
        self.assertNotIn('https://', self.logs.getvalue())

    def prepare(self):
        report(self.root, list(self.screens.values()), self.names)
        for h, base in ((5, self.root), (10, self.root/'10d15')):
            base.mkdir(exist_ok=True)
            screen = self.screens[h]
            (base/'summary.json').write_bytes(json.dumps(screen).encode())
            alerts = ['code,name_cn,method,close']
            for row in screen['signals']:
                alerts.append(f"{row['code']},荣联科技,{row['method']},{row['close']}")
            (base/'alerts.csv').write_text('\n'.join(alerts), encoding='utf-8-sig')
        self.assertEqual(publisher.main(['prepare']), 0)
        self.connection.assert_not_called()
        outputs = self.output.read_text().splitlines()
        self.assertEqual(len(outputs), 2)
        for row in outputs:
            key, value = row.split('=')
            self.env['V1_'+key.upper()] = value

    @staticmethod
    def response(status=200, **data):
        reply = Mock(status=status)
        reply.read.return_value = json.dumps(data).encode()
        return reply

    def authenticated_body(self, offset=0):
        get, post = self.http.request.call_args_list[offset:offset+2]
        verb, path, data, headers = get.args
        self.assertEqual((verb, data, headers['Authorization']), ('GET', None, 'Bearer SECRET-runner'))
        self.assertNotIn('SECRET', path)
        verb, target, body, headers = post.args
        self.assertEqual((verb, target, headers['Authorization']),
                         ('POST', '/api/ingest', 'Bearer SECRET.jwt.token'))
        self.assertEqual(self.connection.call_args.args[0], urlsplit(publisher.ENDPOINT).hostname)
        self.assertEqual(parse_qs(urlsplit(path).query), {
            'api-version': ['2.0'], 'audience': [publisher.ENDPOINT+'#'+sha256(body).hexdigest()]})
        self.assertNotIn(b'SECRET', body)
        return body

    def deliver(self):
        self.http.getresponse.side_effect = [self.response(value='SECRET.jwt.token'), self.response(state='saved')]
        self.assertEqual(publisher.main(self.publisher_args), 0)
        body = self.authenticated_body()
        self.assertEqual(sha256(body).hexdigest(), self.env['V1_DIGEST'])
        return json.loads(body)

    def test_probe_uses_a_bound_identity_and_only_outputs_due(self):
        for state in ('due', 'current'):
            with self.subTest(state=state):
                self.http.reset_mock()
                self.output.write_text('prior=kept\n')
                self.http.getresponse.side_effect = [
                    self.response(value='SECRET.jwt.token'), self.response(state=state)]
                self.assertEqual(publisher.main(['probe']), 0)
                self.assertEqual(self.authenticated_body(), b'{"action":"probe"}')
                self.assertEqual(self.output.read_text().splitlines(),
                                 ['prior=kept', 'due=true' if state == 'due' else 'due=false'])

    def test_probe_rejects_invalid_response_without_output(self):
        for reply in (self.response(307), self.response(403), self.response(),
                      self.response(state='saved'), self.response(state='due', other='SECRET'),
                      self.response(state='due\nSECRET=true')):
            self.http.getresponse.side_effect = [self.response(value='SECRET.jwt.token'), reply]
            self.assertEqual(publisher.main(['probe']), 1)
            self.assertFalse(self.output.exists())

    def test_probe_rejects_untrusted_ref_before_authentication(self):
        self.env['GITHUB_REF'] = 'refs/heads/dev'
        self.assertEqual(publisher.main(['probe']), 1)
        self.connection.assert_not_called()
        self.assertFalse(self.output.exists())

    def hit_replies(self, *replies):
        self.http.getresponse.side_effect = [
            reply for data in replies
            for reply in (self.response(value='SECRET.jwt.token'), self.response(**data))]

    def test_hit_batches_bound_to_authenticated_request_and_limited_by_record_count(self):
        self.prepare()
        request = dict(self.screens[5]['signals'][0], day=self.day, horizon=5,
                       needHistory=True, needOutcome=True)
        records = [dict(code='SZ002642', i=i) for i in range(26)]
        self.hit_replies(dict(asof=self.day, requests=[request]), dict(state='saved'), dict(state='unchanged'))
        with patch.object(publisher, '_details', return_value=records) as details:
            self.assertEqual(publisher.main(self.hit_args), 0)
            details.assert_called_once_with(self.root, self.root/'StockData', [request], self.day)
        self.assertEqual(self.http.request.call_count, 6)
        self.assertEqual(self.authenticated_body(), b'{"action":"hit-requests"}')
        for offset, expected in ((2, records[:25]), (4, records[25:])):
            self.assertEqual(json.loads(self.authenticated_body(offset)),
                             dict(action='hit-details', asof=self.day, records=expected))

    def test_hit_body_limit_measures_utf8_envelope_and_rejects_oversized_record(self):
        row = dict(text='股'*110_000)
        bodies = list(publisher._detail_bodies([row, row], self.day))
        self.assertEqual(len(bodies), 2)
        self.assertTrue(all(len(body) <= 650_000 for body in bodies))
        with self.assertRaises(ValueError):
            list(publisher._detail_bodies([dict(text='A'*650_000)], self.day))

    def test_hits_skip_empty_requests_and_empty_calculations(self):
        self.prepare()
        with patch.object(publisher, '_details', return_value=[]) as calculator:
            self.hit_replies(dict(asof=self.day, requests=[]))
            self.assertEqual(publisher.main(self.hit_args), 0)
            calculator.assert_not_called()
            self.hit_replies(dict(asof=self.day, requests=[{}]))
            self.assertEqual(publisher.main(self.hit_args), 0)
            calculator.assert_called_once()
            self.assertEqual(self.http.request.call_count, 4)

    def test_hits_verify_identity_dates_and_digest_before_calculation(self):
        self.prepare()
        for key, value in (('GITHUB_REF', 'refs/heads/dev'), ('V1_DELIVERED', '5'), ('V1_DIGEST', 'wrong')):
            with patch.dict(self.env, {key: value}):
                self.assertEqual(publisher.main(self.hit_args), 1)
        self.connection.assert_not_called()
        with patch.object(publisher, '_details') as calculator:
            for reply in (dict(asof='2026-12-28', requests=[{}]), dict(asof=self.day, requests='SECRET')):
                self.hit_replies(reply)
                self.assertEqual(publisher.main(self.hit_args), 1)
            calculator.assert_not_called()
        (self.root/'summary.json').write_text('{"asof":"2026-12-28","horizon":5}')
        self.connection.reset_mock()
        self.assertEqual(publisher.main(self.hit_args), 1)
        self.connection.assert_not_called()

    def test_hits_fail_closed_on_invalid_acknowledgement(self):
        self.prepare()
        self.hit_replies(dict(asof=self.day, requests=[{}]), dict(state='SECRET'))
        with patch.object(publisher, '_details', return_value=[dict(code='SZ002642')]):
            self.assertEqual(publisher.main(self.hit_args), 1)

    def test_hit_calculator_loaded_only_from_publisher_directory(self):
        checkout = self.root/'checkout'
        checkout.mkdir()
        (checkout/'online_hits.py').write_text('def details(folder, stock, requests, asof): return requests')
        (self.root/'online_hits.py').write_text('raise AssertionError("untrusted reports")')
        with patch.object(publisher, '__file__', str(checkout/'online_publish.py')):
            self.assertEqual(publisher._details(self.root, self.root, [dict(id=1)], self.day), [dict(id=1)])

    def test_exact_utf8_body_and_only_successful_daily_batch_confirmed(self):
        self.prepare()
        data = self.deliver()
        self.assertEqual(data, online_snapshot.snapshot(self.root, delivered=[10]))
        self.assertEqual(data['targets']['5']['signals'][0]['name'], '荣联科技')
        self.assertFalse(data['targets']['5']['signals'][0]['confirmed'])
        self.assertTrue(data['targets']['10']['signals'][0]['confirmed'])

    def test_non_daily_does_not_confirm(self):
        self.env.update(MODE='nightly', GITHUB_EVENT_NAME='workflow_dispatch')
        self.prepare()
        self.assertFalse(self.deliver()['targets']['10']['signals'][0]['confirmed'])

    def test_zero_signal_close_still_published(self):
        for screen in self.screens.values():
            screen.update(qualified=[], signals=[])
        self.env.update(NOTIFY_5='skipped', NOTIFY_10='skipped')
        self.prepare()
        self.assertEqual(self.deliver()['targets']['5']['signals'], [])

    def test_stale_screen_has_no_outputs(self):
        for screen in self.screens.values():
            screen['asof'] = '2026-12-28'
        self.assertEqual(publisher.main(['prepare']), 0)
        self.assertFalse(self.output.exists())
        self.connection.assert_not_called()

    def test_untrusted_or_modified_handoff_fails_before_authentication(self):
        self.prepare()
        for key, value in (
            ('GITHUB_REPOSITORY', 'fork/stock-china-gpt'), ('GITHUB_REF', 'refs/heads/dev'),
            ('GITHUB_WORKFLOW_REF', 'other.yml'), ('GITHUB_EVENT_NAME', 'pull_request'),
            ('V1_DELIVERED', '5,10'), ('V1_DIGEST', 'a'*64),
            ('ACTIONS_ID_TOKEN_REQUEST_URL', 'https://pipelines.actions.githubusercontent.com.example/job'),
            ('ACTIONS_ID_TOKEN_REQUEST_URL', 'http://pipelines.actions.githubusercontent.com/job'),
            ('ACTIONS_ID_TOKEN_REQUEST_URL', 'https://pipelines.actions.githubusercontent.com/job?audience=bad'),
        ):
            with self.subTest(key=key), patch.dict(self.env, {key: value}):
                self.assertEqual(publisher.main(self.publisher_args), 1)
        (self.root/'alerts.csv').write_text('code,method,close\nSZ002642,pullback,12.00\n')
        self.assertEqual(publisher.main(self.publisher_args), 1)
        self.connection.assert_not_called()

    def test_no_redirects_or_error_details(self):
        self.prepare()
        for replies in ([self.response(302, error='SECRET-redirect')],
                        [self.response(value='SECRET.jwt.token'), self.response(307)],
                        [self.response(value='SECRET.jwt.token'), self.response(401)],
                        [self.response(value='SECRET.jwt.token'), self.response(state='rejected')],
                        [self.response(value='SECRET\nInjected-header')],
                        [ValueError('SECRET-runner')]):
            self.http.reset_mock()
            self.http.getresponse.side_effect = replies
            self.assertEqual(publisher.main(self.publisher_args), 1)
            self.assertEqual(self.http.request.call_count, len(replies))

    def test_retry_uses_the_same_body_and_fresh_authorization(self):
        self.prepare()
        self.http.getresponse.side_effect = [
            self.response(value='SECRET.first.token'), self.response(503),
            self.response(value='SECRET.second.token'), self.response(state='unchanged')]
        self.assertEqual(publisher.main(self.publisher_args), 0)
        first, second = self.http.request.call_args_list[1::2]
        self.assertEqual(first.args[2], second.args[2])
        self.assertNotEqual(first.args[3]['Authorization'], second.args[3]['Authorization'])


if __name__ == '__main__':
    unittest.main()
