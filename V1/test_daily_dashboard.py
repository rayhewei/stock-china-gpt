"""Daily dashboard tests use only temporary close records and a loopback HTTP server."""
from contextlib import closing
from datetime import date,timedelta
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from collaboration import board, daily, dashboard


class DailyDashboard(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root/'state'
        self.day = '2025-02-12'
        self.one = dict(code='SH600000',method='logistic',wins=3,n=3)
        self.two = dict(code='SH600000',method='breakout',wins=11,n=12)

    def write(self,file,data):
        path = self.state/file
        path.parent.mkdir(exist_ok=True,parents=True)
        path.write_text(json.dumps(data),encoding='utf8')

    def archive(self,h=5,day=None,qualified=None,signals=None):
        day = day or self.day
        self.write(f'daily_screen/{h}/{day}.json',dict(asof=day,horizon=h,total=100,coverage=97,
                   qualified=qualified or [],signals=signals or []))

    def receipt(self,h,day):
        self.write(f'forward/confirmed_alerts/{h}.json',{
            day+'/SZ002045/reversal':dict(prior_wins=3,prior_n=3,verified='Slack receipt, recorded'),
            day+'/SZ000001/invalid':dict(prior_wins=2,prior_n=2,verified='Slack receipt'),
            day+'/SZ000002/invalid':dict(prior_wins=3,prior_n=3,verified='Pending')})

    def test_groups_without_pooling_and_separates_targets(self):
        self.archive(qualified=[self.one,self.two],signals=[self.one,self.two])
        self.archive(10,qualified=[self.one])
        html = daily.render(self.root)
        self.assertEqual(html.count('<b>1</b> qualified tickers'),2)
        self.assertEqual(html.count('<b>1</b> Slack signals'),1)
        self.assertEqual(html.count('<b>0</b> Slack signals'),1)
        self.assertIn('11/12 · 91.67%',html)
        self.assertIn('3/3 · 100.00%',html)
        self.assertNotIn('14/15',html)
        self.assertIn('Delivery unverified',html)
        self.assertNotIn('>Confirmed<',html)

    def test_chinese_names_on_chips_methods_and_grouped_signals(self):
        self.archive(qualified=[self.one,self.two],signals=[self.one,self.two])
        with patch.object(daily,'load_names',return_value={'SH600000':'浦发银行'}) as names:
            html = daily.render(self.root)
        names.assert_called_once_with(self.root)
        label = 'SH600000 <span class="daily-name" lang="zh-Hans">浦发银行</span>'
        self.assertEqual(html.count(label),4)  # One chip, two method rows, one grouped card.
        self.assertIn('<td>'+label+'</td>',html)
        self.assertIn('<strong>'+label+'</strong>',html)
        self.assertIn('<b>1</b> Slack signals',html)

    def test_names_are_escaped_and_missing_names_preserve_codes(self):
        self.archive(qualified=[self.one])
        self.receipt(10,'2025-02-11')
        with patch.object(daily,'load_names',return_value={'SZ002045':'示例 <img src=x> & A'}):
            html = daily.render(self.root)
        self.assertIn('<td>SH600000</td>',html)
        self.assertIn('SZ002045',html)
        self.assertIn('示例 &lt;img src=x&gt; &amp; A',html)
        self.assertNotIn('<img',html)
        self.assertIn('>Confirmed<',html)

    def test_recent_receipt_does_not_become_a_current_signal(self):
        self.archive()
        self.receipt(10,'2025-02-11')
        self.receipt(5,'2025-02-09')
        latest = daily.render(self.root)
        self.assertIn('Previous Slack signals <time>2025-02-11',latest)
        self.assertIn('>Confirmed<',latest)
        self.assertIn('SZ002045',latest)
        self.assertNotIn('SZ000001',latest)
        self.assertNotIn('SZ000002',latest)
        self.assertIn('<b>0</b> Slack signals',latest)
        self.assertIn('<b>—</b> Slack signals',latest)
        selected = daily.render(self.root,'2025-02-09')
        self.assertIn('Slack signals <time>2025-02-09',selected)
        self.assertIn('Only confirmed receipts',selected)
        self.assertNotIn('Previous Slack signals',selected)
        self.assertNotIn('SZ002045',daily.render(self.root,self.day))

    def test_unknown_close_and_bad_records(self):
        self.assertIn('Waiting for',daily.render(self.root))
        self.assertFalse(self.state.exists())
        self.archive(qualified=[dict(self.one,n=2,wins=2)])
        self.archive(10,day='2099-01-01',qualified=[self.one])
        self.write('forward/10/'+self.day+'.json',dict(day=self.day,horizon=10,
                   policies={'breakout':['SZ000001']}))
        html = daily.render(self.root,'../../outside')
        self.assertNotIn('2099',html)
        self.assertNotIn('SZ000001',html)
        self.assertNotIn('SH600000',html)
        self.assertNotIn('<b>0</b>',html)

    def test_frozen_screen_only_and_escaping(self):
        self.write('forward/5/'+self.day+'.json',dict(day=self.day,horizon=5,
                   screened={'SH600000':['breakout']}))
        unsafe = dict(self.one,method='<script>alert(1)</script>')
        self.archive(10,qualified=[unsafe],signals=[unsafe])
        html = daily.render(self.root)
        self.assertIn('History unavailable',html)
        self.assertIn('&lt;script&gt;',html)
        self.assertNotIn('<script>',html)
        self.assertEqual(html.count('Delivery unverified'),2)

    def test_per_hit_changes_use_the_frozen_method_and_settlement(self):
        stock = self.root/'StockData'
        stock.mkdir()
        self.root = self.root/'V1'
        self.state = self.root/'state'
        out = self.root/'out'
        out.mkdir(parents=True)
        dates = [date.fromisoformat(self.day)-timedelta(days=i) for i in range(35)]
        days = [d.isoformat() for d in dates if d.weekday()<5][:21][::-1]
        (out/'summary.json').write_text(json.dumps(dict(asof=self.day)))
        (out/'calendar.json').write_text(json.dumps(days))
        prices = ['date,open,high,low,close,volume']
        for i,d in enumerate(days):
            high = {1:15,2:11.25,3:11.75}.get(i%5,10.5)
            prices.append(f'{d},10,{high},9,10,50')
        (stock/'SZ002045.csv').write_text('\n'.join(prices))
        events = ['code,method,date,close,status,entry,end,hit,first_hit,peak_return']
        for i in range(0,20,5):
            events.append(f'SZ002045,reversal,{days[i]},10,hit,10,{days[i+5]},1,{days[i+2]},0.175')
        (out/'signals.csv').write_text('\n'.join(events))
        row = dict(code='SZ002045',method='reversal',wins=4,n=4,close=10)
        self.archive(qualified=[row],signals=[row])
        self.receipt(5,days[15])
        # The earlier shadow hit has no archived alert or confirmed receipt.
        for i in (10,15):
            self.write(f'forward/outcomes/5/{days[i]}/reversal_SZ002045.json',
                       dict(code='SZ002045',method='reversal',date=days[i],entry=10,close=10,
                            status='hit',hit=1,first_hit=days[i+2],end=days[i+5]))
        with patch.object(daily,'details',wraps=daily.details) as replay:
            html = daily.render(self.root)
            self.assertIn('Historical hits · 4',html)
            self.assertIn('Forward hits · 1',html)
            self.assertIn('Current call · Awaiting settlement',html)
            self.assertIn('Also in history',html)
            self.assertEqual(html.count('+12.50%'),5)
            self.assertEqual(html.count('+17.50%'),5)
            self.assertNotIn('+50.00%',html)
            self.assertEqual(daily.render(self.root),html)
            replay.assert_called_once()
            (out/'signals.csv').write_text('\n'.join(events[:-1]))
            partial = daily.render(self.root)
            self.assertNotIn('Historical hits ·',partial)
            self.assertIn('Forward hits · 1',partial)
            self.assertEqual(replay.call_count,2)
        old = daily.render(self.root,days[15])
        self.assertIn('Historical hits · 3',old)
        self.assertIn('Current call · Hit',old)
        self.assertNotIn('Also in history',old)
        self.write(f'forward/outcomes/5/{days[15]}/reversal_SZ002045.json',
                   dict(code='SZ002045',method='reversal',date=days[15],entry=10,close=10,
                        status='below_threshold',hit=0,end=self.day))
        self.assertNotIn('Forward hits ·',daily.render(self.root,days[15]))

    def test_live_fragment_updates_and_preserves_local_restrictions(self):
        self.archive()
        (self.root/'collaboration').mkdir()
        (self.root/'collaboration'/'daily.js').write_bytes((board.HOME/'collaboration'/'daily.js').read_bytes())
        server = dashboard.ThreadingHTTPServer((dashboard.HOST,0),dashboard.Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.shutdown)
        with patch.object(board,'HOME',self.root),patch.object(dashboard,'PORT',server.server_port):
            def get(path,host=None):
                with closing(HTTPConnection(dashboard.HOST,server.server_port,timeout=4)) as conn:
                    conn.request('GET',path,headers={'Host':host} if host else {})
                    resp = conn.getresponse()
                    return resp.status,resp.read().decode(),resp.headers
            status,body,headers = get('/daily')
            self.assertEqual(status,200)
            self.assertIn(self.day,body)
            self.assertEqual(headers['Cache-Control'],'no-store')
            self.assertIn("connect-src 'self'",headers['Content-Security-Policy'])
            self.assertEqual(get('/daily','invalid')[0],403)
            self.assertEqual(get('/daily.js')[0],200)
            self.assertEqual(get('/daily/../agents.py')[0],404)
            self.archive(day='2025-02-13',qualified=[self.one],signals=[self.one])
            self.assertIn('SH600000',get('/daily')[1])
            self.assertNotIn('SH600000',get('/daily?day='+self.day)[1])
