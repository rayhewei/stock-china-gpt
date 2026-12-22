"""Slack API or incoming webhook. Check mode never sends a message."""
import csv
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
from urllib.request import Request, urlopen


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
    for i in range(0,len(rows),30):
        lines = [f"V1 {today} 收盘观察，次日开盘买入，信号后第2至{horizon}交易日内涨超{threshold}%的研究信号。历史命中不代表未来收益。"]
        for r in rows[i:i+30]:
            lines.append(f"{r['code']} {r['method']} 收盘 {r['close']}，组合历史命中 {r['wins']}/{r['n']}")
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


