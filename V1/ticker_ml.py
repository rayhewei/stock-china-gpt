"""Local CPU research. Never writes to the production registry, alerts or Slack."""
import argparse
from contextlib import closing
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

from dispatch import write
from fetch import closed_tickers
from organization import ML_FAMILIES, ML_ROLES, valid_ml_trial

HERE = Path(__file__).resolve().parent
SHANGHAI = dt.timezone(dt.timedelta(hours=8))
HORIZONS = (5,10)


def state(root):
    return root/'state'/'ticker_ml'


def read(path):
    try:
        return json.loads(path.read_text(encoding='utf8'))
    except (OSError,ValueError):
        return {}


def universe(root,day):
    """Require matching, adequately covered source snapshots for both targets."""
    if not day or not re.fullmatch(r'\d{4}-\d\d-\d\d',day):
        return []
    try:
        codes = closed_tickers(root.parent,dt.date.fromisoformat(day))
    except (ValueError,OSError):
        return []
    if len(codes)!=len(set(codes)) or not all(re.fullmatch(r'(SH|SZ|BJ)[0-9]{6}',c) for c in codes):
        return []
    for h,folder in [(5,root/'out'),(10,root/'out'/'10d15')]:
        s = read(folder/'summary.json')
        if (s.get('asof')!=day or s.get('horizon')!=h or s.get('threshold_pct')!=h+5
                or s.get('total')!=len(codes) or type(s.get('coverage')) is not int
                or not .95*len(codes)<=s['coverage']<=len(codes)):
            return []
    return codes


def database(root):
    folder = state(root)
    folder.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(folder/'research.sqlite',timeout=8)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS runs (
            day TEXT, code TEXT, h INTEGER, status TEXT, selected TEXT,
            trials INTEGER, errors INTEGER, signals INTEGER, screened INTEGER,
            rank REAL, result TEXT, PRIMARY KEY (day,code,h));
        CREATE TABLE IF NOT EXISTS requests (
            day TEXT, role TEXT, code TEXT, h INTEGER, family TEXT, variant INTEGER,
            PRIMARY KEY (day,role,code,h,family,variant));
        CREATE TABLE IF NOT EXISTS forecasts (
            day TEXT, code TEXT, h INTEGER, method TEXT, issued TEXT, evidence TEXT,
            PRIMARY KEY(day,code,h,method));
        CREATE TABLE IF NOT EXISTS outcomes (
            day TEXT, code TEXT, h INTEGER, method TEXT, settled TEXT, hit INTEGER, reason TEXT,
            PRIMARY KEY(day,code,h,method));
        CREATE INDEX IF NOT EXISTS method_history ON forecasts(code,h,method,day);
    """)
    return db


def receipt(row):
    data = dict(asof=row['day'],role=row['role'],code=row['code'],horizon=row['h'],
                family=row['family'],variant=row['variant'],available=True,research_only=True)
    if row['result'] is None:
        return dict(data,state='queued')
    report = json.loads(row['result'])
    if (report.get('asof',row['day'])!=row['day'] or report.get('horizon',row['h'])!=row['h']
            or report.get('code',row['code'])!=row['code']):
        return dict(data,state='unavailable',available=False)
    family = report['families'].get(row['family'],{})
    matches = [t for t in family.get('trials',[]) if t['variant']==row['variant']]
    if not matches:
        return dict(data,state='skipped',reason=report.get('reason',report.get('status','no_trial')))
    if len(matches)!=1 or type(matches[0]['variant']) is not int:
        return dict(data,state='unavailable',available=False)
    trial = matches[0]
    if family.get('variant')==row['variant'] and trial['status']=='ok':
        # Replays only exist for each family's chosen variant.
        data.update({k:family[k] for k in ('rolling','historical') if k in family})
    if report.get('revision'):
        data['revision'] = report['revision']
    return dict(data,state='completed' if trial['status']=='ok' else trial['status'],trial=trial,
                selected=report['selected']==row['family'] and family.get('variant')==row['variant'])


JOIN = ' FROM requests q LEFT JOIN runs r USING(day,code,h) WHERE q.day=? AND q.h=? '


def lookups(root,through,waiting):
    """Resolve frozen jobs from the exact original request. Never enqueue or replay here."""
    path = state(root)/'research.sqlite'
    if (state(root)/'PAUSE').exists():
        return {key:dict(state='paused') for key in waiting}
    answers = {}
    if not waiting or not path.is_file():
        return answers
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.3)) as db:
            db.row_factory = sqlite3.Row
            for (role,day),action in waiting.items():
                if day>through or not valid_ml_trial(role,action):
                    continue
                row = db.execute('SELECT q.*,r.result'+JOIN+
                    'AND q.role=? AND q.code=? AND q.family=? AND q.variant=?',
                    (day,action['horizon'],role,action['code'],action['family'],action['variant'])).fetchone()
                if row is None:
                    continue
                try:
                    result = receipt(row)
                    if result['state']=='queued' and day<through:
                        result['state'] = 'expired'
                    answers[role,day] = result
                except (ValueError,KeyError,TypeError,AttributeError):
                    # A malformed receipt must never be interpreted as a completed test.
                    continue
    except sqlite3.Error:
        return {}
    return answers


def request(root,day,role,action):
    """Queue exact, bounded work. A full panel covers every permitted variant."""
    if (not valid_ml_trial(role,action) or action['code'] not in universe(root,day)
            or (state(root)/'PAUSE').exists()):
        return dict(asof=day,available=False,state='rejected')
    h,code,family,v = (action[k] for k in ('horizon','code','family','variant'))
    with closing(database(root)) as db, db:
        db.execute('INSERT OR IGNORE INTO requests VALUES (?,?,?,?,?,?)',(day,role,code,h,family,v))
        return receipt(db.execute('SELECT q.*,r.result'+JOIN+
            'AND q.role=? AND q.code=? AND q.family=? AND q.variant=?',(day,h,role,code,family,v)).fetchone())


def queue_info(db,day,h):
    pending = db.execute('SELECT COUNT(*)'+JOIN+'AND r.result IS NULL',(day,h)).fetchone()[0]
    recent = [receipt(row) for row in db.execute(
        'SELECT q.*,r.result'+JOIN+'ORDER BY q.rowid DESC LIMIT 8',(day,h))]
    return dict(pending_requests=pending,requests=recent)


def history(root,day,role):
    """Return the last three trials requested by this researcher through this close."""
    path = state(root)/'research.sqlite'
    if role not in ML_ROLES or not path.is_file() or (state(root)/'PAUSE').exists():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=8)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT q.*,r.result FROM requests q LEFT JOIN runs r USING(day,code,h)
            WHERE q.role=? AND q.day<=? ORDER BY q.day DESC,q.rowid DESC LIMIT 3""",(role,day))
        items = [receipt(row) for row in rows]
    for item in items:
        if item['asof']<day and item['state']=='queued':
            item['state'] = 'expired'
    return items


def brief(root,day,horizon):
    report = read(root/'out'/'ticker_ml'/'summary.json')
    if (report.get('asof')!=day or horizon not in HORIZONS or (state(root)/'PAUSE').exists()
            or not universe(root,day)):
        return {}
    data = report.get('horizons',{}).get(str(horizon),{})
    path = state(root)/'research.sqlite'
    if data and path.exists():
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                db.row_factory = sqlite3.Row
                data.update(queue_info(db,day,horizon))
        except sqlite3.Error:
            return {}
    return data


def sessions(root,day,codes):
    """Take the same union of exchange dates as the full V1 market panel."""
    from concurrent.futures import ThreadPoolExecutor
    import pandas as pd
    cache = state(root)/'calendar.json'
    with os.scandir(root.parent/'StockData') as files:
        metadata = {f.name:f.stat() for f in files if f.name.endswith('.csv')}
    digest = hashlib.sha256(day.encode())
    for code in codes:
        stat = metadata.get(code+'.csv')
        digest.update(f'{code}:{stat.st_size}:{stat.st_mtime_ns}'.encode() if stat else code.encode())
    key = digest.hexdigest()
    saved = read(cache)
    if saved.get('key')==key:
        return pd.Index(saved['dates'])
    dates = set()
    covered = 0
    def read_dates(code):
        path = root.parent/'StockData'/(code+'.csv')
        if path.name not in metadata:
            return set()
        return {line[:10] for line in path.read_bytes().splitlines()[1:] if line}
    # Overlap file opens, with bounded prefetch. Training remains single-threaded.
    with ThreadPoolExecutor(max_workers=8) as pool:
        for start in range(0,len(codes),32):
            for days in pool.map(read_dates,codes[start:start+32]):
                dates.update(days)
                covered += day.encode() in days
    dates = sorted(d.decode('ascii') for d in dates if b'2015-01-01'<=d<=day.encode())
    if not dates or dates[-1]!=day or covered<.95*len(codes):
        raise ValueError('Insufficient raw market coverage')
    for d in dates:
        dt.date.fromisoformat(d)
    write(cache,dict(key=key,dates=dates,coverage=covered))
    return pd.Index(dates)


def bars(root,code,day):
    import pandas as pd
    frame = pd.read_csv(root.parent/'StockData'/(code+'.csv'))
    return frame[frame.date.between('2015-01-01',day)].reset_index(drop=True)


def rotation(db,day,codes):
    """Oldest first, even across close changes. Alternate requests and ordinary coverage."""
    seen = {(c,h):d for c,h,d in db.execute('SELECT code,h,MAX(day) FROM runs GROUP BY code,h')}
    pairs = [(c,h) for c in codes for h in HORIZONS if seen.get((c,h),'')<day]
    pairs.sort(key=lambda p:seen.get(p,''))
    remaining = set(pairs)
    priority = [(r[0],r[1]) for r in db.execute(
        'SELECT code,h FROM requests WHERE day=? GROUP BY code,h ORDER BY MIN(rowid)',(day,))]
    result = []
    for i,pair in enumerate(pairs):
        for p in ([priority[i],pair] if i<len(priority) else [pair]):
            if p in remaining:
                remaining.remove(p)
                result.append(p)
    return result


def record(db,code,report,revision,calendar,now):
    """A single transaction freezes the panel and any same-evening observations."""
    day,h = report['asof'],report['horizon']
    rows = report['families']
    selected = report['selected']
    rank = rows[selected]['validation']['lower95'] if selected else None
    trials = [t for r in rows.values() for t in r['trials']]
    signals = [f for f,r in rows.items() if r['signal']]
    screened = sum(bool(rows[f]['rolling']['passes_sample_screen']) for f in signals)
    published = now.date().isoformat()==day and now.time()>=dt.time(15,15) and now.weekday()<5
    result = dict(report,revision=revision,observed=now.isoformat(),same_close=published)
    with db:
        inserted = db.execute('INSERT OR IGNORE INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            (day,code,h,report['status'],selected,len(trials),
             sum(t['status']=='error' for t in trials),len(signals),screened,rank,
             json.dumps(result,allow_nan=False,separators=(',',':'))))
        if not inserted.rowcount or not published:
            return
        for family in signals:
            row = rows[family]
            method = f"{family}.v{row['variant']}.{revision}"
            prev = db.execute('SELECT MAX(day) FROM forecasts WHERE code=? AND h=? AND method=?',
                              (code,h,method)).fetchone()[0]
            if prev and calendar.get_loc(day)-calendar.get_loc(prev)<h:
                continue
            facts = {k:row[k] for k in ('threshold','score','rolling','validation','logit_offset')}
            facts['selected'] = family==selected
            db.execute('INSERT INTO forecasts VALUES(?,?,?,?,?,?)',
                       (day,code,h,method,now.isoformat(),json.dumps(facts,allow_nan=False)))


def settle(root,db,calendar):
    from run import evaluate_masks
    import math
    import miss_review
    pending = db.execute("""SELECT f.day,f.code,f.h,f.method,f.evidence FROM forecasts f
        LEFT JOIN outcomes o USING(day,code,h,method) WHERE o.hit IS NULL""").fetchall()
    for day,code,h,method,evidence in pending:
        if day not in calendar or calendar.get_loc(day)+h>=len(calendar):
            continue
        try:
            frame = bars(root,code,calendar[-1])
        except FileNotFoundError:
            continue
        if frame.empty or frame.date.max()<calendar[calendar.get_loc(day)+h]:
            continue
        event = next(evaluate_masks(code,frame,calendar,{method:frame.date==day},h),None)
        if event and 'hit' in event:
            frozen = json.loads(evidence)['rolling']
            if not event['hit'] and frozen['passes_sample_screen']:
                for key in ('entry','peak_return','close'):
                    value = event.get(key)
                    event[key] = float(value) if value is not None and math.isfinite(value) else None
                miss_review.record(root,h,event,'forward',calendar[-1],
                    dict(research_only=True,department='ticker_ml',prior_n=frozen['n'],prior_wins=frozen['wins']))
            with db:
                db.execute('INSERT OR IGNORE INTO outcomes VALUES(?,?,?,?,?,?,?)',
                    (day,code,h,method,event['end'],event['hit'],event['status']))


def prospective(db,h,day='9999-12-31'):
    import math
    rows = []
    for code,method,n,wins,pending in db.execute("""SELECT code,method,COUNT(hit),COALESCE(SUM(hit),0),
            COUNT(*)-COUNT(hit) FROM forecasts LEFT JOIN
            (SELECT * FROM outcomes WHERE settled<=?) USING(day,code,h,method)
            WHERE h=? AND day<=? GROUP BY code,method ORDER BY MAX(day) DESC,code,method""",(day,h,day)):
        p = wins/n if n else None
        z = 1.96
        lower = (wins+z*z/2-z*math.sqrt(wins*(1-p)+z*z/4))/(n+z*z) if n else None
        rows.append(dict(code=code,method=method,n=n,wins=wins,pending=pending,precision=p,lower95=lower))
    return rows


def summarize(root,db,day,codes,revision):
    remaining = rotation(db,day,codes)
    versions = [r[0] for r in db.execute(
        "SELECT DISTINCT json_extract(result,'$.revision') FROM runs WHERE day=? ORDER BY 1",(day,))]
    report = dict(asof=day,research_only=True,device='CPU',worker_revision=revision,
                  revisions=versions,total=len(codes),
                  updated=dt.datetime.now(SHANGHAI).isoformat(),horizons={})
    for h in HORIZONS:
        metrics = dict(db.execute("""SELECT COUNT(*) AS processed,COUNT(selected) AS supported,
            COALESCE(SUM(trials),0) AS trials,COALESCE(SUM(errors),0) AS trial_errors,
            COALESCE(SUM(signals),0) AS signals,COALESCE(SUM(screened),0) AS screened,
            COUNT(CASE WHEN status='error' THEN 1 END) AS failed FROM runs WHERE day=? AND h=?""",
            (day,h)).fetchone())
        examples = []
        for c,s,data in db.execute("""SELECT code,selected,result FROM runs WHERE day=? AND h=?
            AND selected IS NOT NULL ORDER BY rank DESC,code LIMIT 5""",(day,h)):
            row = json.loads(data)['families'][s]
            examples.append(dict(code=c,family=s,**{k:v for k,v in row.items() if k!='trials'}))
        options = [c for c,target in remaining if target==h][:8]+[x['code'] for x in examples]
        screened = []
        for c,data in db.execute('SELECT code,result FROM runs WHERE day=? AND h=? AND screened>0 ORDER BY code',(day,h)):
            panel = json.loads(data)
            for family,row in panel['families'].items():
                if row['signal'] and row['rolling']['passes_sample_screen']:
                    screened.append(dict(code=c,family=family,variant=row['variant'],rolling=row['rolling'],
                        revision=panel['revision'],selected=family==panel['selected']))
        forward = prospective(db,h,day)
        write(root/'out'/'ticker_ml'/f'screened_{h}.json',screened)
        write(root/'out'/'ticker_ml'/f'prospective_{h}.json',forward)
        report['horizons'][str(h)] = dict(asof=day,horizon=h,target_pct=h+5,research_only=True,
            total=len(codes),codes=list(dict.fromkeys(options))[:12],examples=examples,
            screened_tickers=len({r['code'] for r in screened}),screened_examples=screened[:12],
            prospective=forward[:8],prospective_pairs=len(forward),**metrics,**queue_info(db,day,h))
    write(root/'out'/'ticker_ml'/'summary.json',report)
    return report


def version():
    from importlib.metadata import version as installed,PackageNotFoundError
    digest = hashlib.sha256()
    for source in ('ticker_models.py','ticker_experiment.py','market_data.py','models.py'):
        digest.update((HERE/source).read_text(encoding='utf8').encode())
    for name in ('numpy','pandas','scipy','xgboost','lightgbm','catboost'):
        try:
            value = installed(name)
        except PackageNotFoundError:
            value = 'absent'
        digest.update((name+value).encode())
    return digest.hexdigest()[:16]


def progress(root,stage,**metrics):
    write(state(root)/'last_batch.json',dict(state='running',stage=stage,
          updated=dt.datetime.now(SHANGHAI).isoformat(),**metrics))


def batch(root,limit,seconds,only=None):
    progress(root,'loading_models')
    from ticker_experiment import evaluate
    start = time.monotonic()
    day = read(root/'out'/'summary.json').get('asof')
    codes = universe(root,day)
    folder = state(root)
    if not codes or day>(dt.datetime.now(SHANGHAI)-dt.timedelta(hours=15,minutes=15)).date().isoformat():
        return dict(state='waiting_for_close',asof=day)
    if only and set(only)-set(codes):
        raise ValueError('Ticker outside the closed universe')
    revision = version()
    with closing(database(root)) as db:
        progress(root,'checking_calendar',asof=day)
        calendar = sessions(root,day,codes)
        progress(root,'settling',asof=day)
        settle(root,db,calendar)
        work = rotation(db,day,codes)
        if only:
            work = [p for p in work if p[0] in only]
        count = 0
        progress(root,'training',asof=day,processed=0)
        for code,h in work[:limit]:
            if (time.monotonic()-start>=seconds or (folder/'PAUSE').exists()
                    or read(root/'out'/'summary.json').get('asof')!=day):
                break
            try:
                frame = bars(root,code,day)
                result = evaluate(frame,calendar,h,ML_FAMILIES)
            except (ValueError,OSError,RuntimeError,KeyError,ArithmeticError) as e:
                result = dict(asof=day,horizon=h,status='error',reason=str(e)[:200],
                              selected=None,families={},research_only=True)
            record(db,code,result,revision,calendar,dt.datetime.now(SHANGHAI))
            count += 1
            if count==1 or count%30==0:
                progress(root,'training',asof=day,processed=count)
                summarize(root,db,day,codes,revision)
        summary = summarize(root,db,day,codes,revision)
        return dict(state='complete',asof=day,processed=count,seconds=round(time.monotonic()-start,2),
                    totals={k:{key:m[key] for key in ('processed','trials','supported','screened','trial_errors','failed')}
                            for k,m in summary['horizons'].items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit',type=int,default=480,help='maximum ticker and horizon pairs per batch')
    parser.add_argument('--seconds',type=int,default=480)
    parser.add_argument('--codes',nargs='+')
    args = parser.parse_args()
    if not (1<=args.limit<=12000 and 1<=args.seconds<=3600):
        parser.error('Invalid batch budget')
    for key in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','NUMEXPR_NUM_THREADS'):
        os.environ[key] = '1'
    folder = state(HERE)
    folder.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(folder/'packages'))
    if (folder/'PAUSE').exists():
        print('Ticker ML paused')
        return
    with closing(sqlite3.connect(folder/'worker.sqlite',timeout=.2)) as lock:
        try:
            lock.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
                print('Ticker ML already running')
                return
            raise
        try:
            result = batch(HERE,args.limit,args.seconds,args.codes)
        except Exception as exc:
            write(folder/'last_batch.json',dict(state='error',error=str(exc)[:300],
                                                updated=dt.datetime.now(SHANGHAI).isoformat()))
            raise
        print(json.dumps(result))
        write(folder/'last_batch.json',dict(result,updated=dt.datetime.now(SHANGHAI).isoformat()))


if __name__=='__main__':
    main()
