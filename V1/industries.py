"""Append daily observations of Eastmoney industry and financial disclosures."""
import json
from pathlib import Path
import time
from urllib.request import urlopen
from datetime import datetime,timezone,timedelta

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT/'StockData'/'industries'
URL = ('https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_LICO_FN_CPD'
       '&columns=SECURITY_CODE,BOARD_NAME,PUBLISHNAME,REPORTDATE,NOTICE_DATE,WEIGHTAVG_ROE,YSTZ,SJLTZ'
       '&pageSize=1000&pageNumber={}&sortColumns=SECURITY_CODE&sortTypes=1&filter=(ISNEW%3D1)')


def page(n):
    for attempt in range(3):
        try:
            with urlopen(URL.format(n),timeout=12) as response:
                return json.load(response)['result']
        except (OSError,ValueError,KeyError):
            if attempt==2:
                raise
            time.sleep(2)


def refresh():
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    STORE.mkdir(exist_ok=True,parents=True)
    path = STORE/(today+'.json')
    existing = json.loads(path.read_text()) if path.exists() else {}
    codes = {c[2:]:c for c in (ROOT/'StockTicker.txt').read_text(encoding='utf-8-sig').split()}
    if len(set(existing).intersection(codes.values()))>=.9*len(codes):
        return
    result = {}
    first = page(1)
    for n in range(1,first['pages']+1):
        for row in (first if n==1 else page(n))['data']:
            code = codes.get(row['SECURITY_CODE'])
            if not code or not row['BOARD_NAME'] or not row['NOTICE_DATE'] or row['NOTICE_DATE'][:10]>today:
                continue
            if code not in result or result[code]['REPORTDATE']<row['REPORTDATE']:
                result[code] = row
    # Preserve already observed values when the universe expands intraday.
    result.update({k:v for k,v in existing.items() if k[2:] in codes})
    print('Industry coverage',len(result),len(codes))
    if len(result)<.9*len(codes):
        raise RuntimeError('Insufficient industry coverage')
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result,sort_keys=True))
    tmp.replace(path)


if __name__=='__main__':
    refresh()
