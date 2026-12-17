"""Slack incoming webhook. Check mode never sends a message."""
import csv
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
from urllib.request import Request, urlopen


def main():
    out = Path(__file__).resolve().parent/'out'
    url = os.getenv('SLACK','').strip()
    if not re.fullmatch(r'https://hooks\.slack\.com/services/[A-Za-z0-9_/-]+',url):
        raise SystemExit('SLACK must be a Slack incoming webhook URL')
    print('Slack webhook format OK')
    if os.getenv('MODE')!='daily':
        return
    today = str(datetime.now(timezone(timedelta(hours=8))).date())
    with (out/'alerts.csv').open() as f:
        rows = [r for r in csv.DictReader(f) if r['date']==today and r['alert']=='True']
    for i in range(0,len(rows),30):
        lines = [f"V1 {today} 收盘观察，次日开盘买入后第2至5交易日内涨超10%的研究信号。历史命中不代表未来收益。"]
        for r in rows[i:i+30]:
            lines.append(f"{r['code']} {r['method']} 收盘 {r['close']}，组合历史命中 {r['wins']}/{r['n']}")
        try:
            req = Request(url,json.dumps(dict(text='\n'.join(lines))).encode(),{'Content-Type':'application/json'})
            with urlopen(req,timeout=15) as resp:
                if resp.read().strip()!=b'ok':
                    raise ValueError()
        except Exception:
            raise SystemExit('Slack delivery failed') from None


if __name__=='__main__':
    main()
