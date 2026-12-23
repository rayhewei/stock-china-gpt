"""Slack API or incoming webhook. Check mode never sends a message."""
import csv
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
from urllib.request import Request, urlopen
from alert_policy import STANDARD_MIN, sample_gate


def history(row):
    # A left join on historical results can serialize integer counts as "3.0".
    wins, n = float(row['wins']), float(row['n'])
    if not (wins.is_integer() and n.is_integer() and sample_gate(wins, n)):
        raise ValueError('Invalid completed prediction counts for Slack alert')
    wins, n = int(wins), int(n)
    note = ' · 小样本' if n < STANDARD_MIN else ''
    return f"Historical wins {wins}/{n} ({wins/n:.2%}){note}"


def signal_line(row):
    result = history(row)
    return f"{row['code']} {row['method']} 收盘 {row['close']}，{result}"


def ticker_batches(rows):
    """Group one close and horizon by ticker. Never pool wins across methods."""
    groups = {}
    for row in rows:
        code, method = row['code'], row['method']
        close, methods = groups.setdefault(code, (row['close'], {}))
        if close != row['close'] or (method in methods and history(methods[method]) != history(row)):
            raise ValueError('Conflicting alerts for the same ticker and close')
        methods[method] = row

    # Keep each ticker intact, including when its methods straddle a batch boundary.
    batch = []
    count = 0
    for code, (close, methods) in groups.items():
        if batch and count + len(methods) > 30:
            yield batch
            batch = []
            count = 0
        if len(methods) == 1:
            batch.append(signal_line(next(iter(methods.values()))))
        else:
            batch.append(f"{code} 收盘 {close}，{len(methods)} 种方法同向，分别统计")
            batch.extend(f"  • {method}，{history(row)}" for method, row in methods.items())
        count += len(methods)
    if batch:
        yield batch


def main(ten=False):
    out = Path(__file__).resolve().parent/'out'
    if ten:
        out = out/'10d15'
    horizon,threshold = (10,15) if ten else (5,10)
    url = os.getenv('SLACK','').strip().strip(chr(34)+chr(39))
    if url.startswith('{'):
        try:
            conf = json.loads(url)
            url = conf.get('url') or conf.get('webhook') or conf.get('webhook_url') or ''
        except Exception:
            raise SystemExit('Check Slack JSON configuration') from None
    token = url.startswith('xox')
    channel = os.getenv('SLACK_CHANNEL')
    if token:
        headers = {'Authorization':'Bearer '+url,'Content-Type':'application/json; charset=utf-8'}
        req = Request('https://slack.com/api/auth.test',b'{}',headers)
        with urlopen(req,timeout=15) as resp:
            info = json.load(resp)
            scopes = resp.headers.get('x-oauth-scopes','').split(',')
        if not info.get('ok'):
            raise SystemExit('Slack authentication failed')
        if info.get('team_id')!=os.getenv('SLACK_TEAM') or not channel:
            raise SystemExit('Slack workspace or destination mismatch')
        if scopes!=[''] and not any(s.strip().startswith('chat:write') for s in scopes):
            raise SystemExit('Slack chat:write required')
        print('Slack authentication and workspace OK')
        url = 'https://slack.com/api/chat.postMessage'
    else:
        if not re.fullmatch(r'https://hooks\.slack\.com/services/[A-Za-z0-9_/-]+',url):
            raise SystemExit('Invalid Slack webhook')
        headers = {'Content-Type':'application/json'}
        print('Slack webhook format OK')
    if os.getenv('MODE')!='daily':
        return
    today = str(datetime.now(timezone(timedelta(hours=8))).date())
    with (out/'alerts.csv').open() as f:
        rows = [r for r in csv.DictReader(f) if r['date']==today and r['alert']=='True']
    # Validate all rows before the first post, including later batches.
    for batch in list(ticker_batches(rows)):
        lines = [f"V1 {today} 收盘观察，假设次日开盘买入，信号后第2至{horizon}交易日内涨超{threshold}%的研究信号。",
                 "历史命中按同一股票、同一方法近365天已完成的预测统计。回测结果仍需前瞻验证，历史命中不代表未来收益。"]
        lines.extend(batch)
        try:
            body = dict(text='\n'.join(lines))
            if token:
                body['channel'] = channel
            req = Request(url,json.dumps(body).encode(),headers)
            with urlopen(req,timeout=15) as resp:
                if not (json.load(resp).get('ok') if token else resp.read().strip()==b'ok'):
                    raise ValueError()
        except Exception:
            raise SystemExit('Slack delivery failed') from None


if __name__=='__main__':
    import sys
    main('--ten' in sys.argv)


