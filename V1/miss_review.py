"""Local, case-specific postmortems. These records never authorize a trade or alert."""
import datetime as dt
import json
import time
import uuid

import brain_memory as memory


def record(root, horizon, row, source, asof, detail=None):
    if horizon not in (5,10) or source not in ('historical','forward','confirmed_alert'):
        raise ValueError('Invalid review scope')
    if row.get('hit') != 0 or row.get('status') not in ('flat_or_down','below_threshold','no_entry','missing_bar'):
        return
    if not row['date'] < row['end'] <= asof:
        return
    case = {k:row.get(k) for k in ('code','method','date','end','entry','close','peak_return','status')}
    case.update(horizon=horizon,source=source,threshold_pct=horizon+5,detail=detail or {})
    key = '/'.join([source,row['date'],str(horizon),row['code'],row['method']])
    with memory.connect(root) as db:
        db.execute("""INSERT OR IGNORE INTO miss_cases(id,evidence,matured,director)
                      VALUES(?,?,?,?)""",(key,json.dumps(case,allow_nan=False),row['end'],
                      'director' if horizon==5 else 'ten_director'))
    return key


def historical(root,horizon,code,method,day):
    """Reconstruct support known at issuance from completed calls only."""
    import pandas as pd
    from alert_policy import sample_gate
    folder = root/'out' if horizon==5 else root/'out'/'10d15'
    meta = json.loads((folder/'summary.json').read_text())
    if meta['horizon']!=horizon:
        raise ValueError('Mismatched target')
    rows = pd.read_csv(folder/'signals.csv')
    rows = rows[(rows.code==code)&(rows.method==method)]
    since = str(dt.date.fromisoformat(day)-dt.timedelta(days=365))
    prior = rows[(rows.date>=since)&(rows.date<day)&(rows.end<=day)&rows.hit.notna()]
    n,wins = len(prior),int(prior.hit.sum())
    selected = rows[rows.date==day]
    if len(selected)!=1 or prior.date.duplicated().any() or not sample_gate(wins,n):
        raise ValueError('No unique historically supported signal')
    row = json.loads(selected.to_json(orient='records',double_precision=15))[0]
    return record(root,horizon,row,'historical',meta['asof'],
                  dict(prior_wins=wins,prior_n=n,prior_dates=sorted(prior.date.tolist())))


def ingest(root,horizon,done,asof):
    """Only settled calls from a frozen screen or a separately documented legacy alert."""
    if done.empty:
        return
    legacy = root/'state'/'forward'/'confirmed_alerts'/f'{horizon}.json'
    receipts = json.loads(legacy.read_text()) if legacy.exists() else {}
    misses = done[done.hit.eq(0)]
    for row in json.loads(misses.to_json(orient='records',double_precision=15)):
        key = '/'.join([row['date'],row['code'],row['method']])
        if row['qualifying_methods']>0:
            record(root,horizon,row,'forward',asof)
        elif key in receipts:
            record(root,horizon,row,'confirmed_alert',asof,receipts[key])


def check_volume_proposal(root,key):
    """Explicit research replay only. Never apply a proposed filter to live signals."""
    import pandas as pd
    with memory.connect(root) as db:
        case = db.execute('SELECT * FROM miss_cases WHERE id=?',(key,)).fetchone()
    if not case or not case['lesson']:
        raise ValueError('A completed case review is required')
    e = json.loads(case['evidence'])
    if e['source']!='historical':
        raise ValueError('Only archived backtest cases support this replay')
    folder = root/'out' if e['horizon']==5 else root/'out'/'10d15'
    bars = pd.read_csv(root.parent/'StockData'/(e['code']+'.csv')).set_index('date').sort_index()
    calls = pd.read_csv(folder/'signals.csv')
    dates = e['detail']['prior_dates']+[e['date']]
    calls = calls[(calls.code==e['code'])&(calls.method==e['method'])].set_index('date').loc[dates]
    avg = bars.volume.shift(1).rolling(20).mean()
    ratio = (bars.volume/avg.where(avg>0)).loc[dates]
    if (len(calls)!=len(dates) or len(ratio)!=len(dates) or ratio.isna().any()
            or not calls.hit.isin([0,1]).all() or not calls.end.le(e['end']).all()
            or calls.hit.iloc[-1]!=0 or calls.hit.sum()!=e['detail']['prior_wins']):
        raise ValueError('Incomplete or changed backtest')
    kept = calls[ratio>2]
    result = dict(test='Signal volume strictly above twice the preceding 20-bar mean',
                  exploratory=True,case_ratio=float(ratio.iloc[-1]),miss_retained=bool(ratio.iloc[-1]>2),
                  baseline=[int(calls.hit.sum()),len(calls)],filtered=[int(kept.hit.sum()),len(kept)])
    with memory.connect(root) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS miss_checks(id TEXT PRIMARY KEY, result TEXT)''')
        db.execute('INSERT OR IGNORE INTO miss_checks VALUES(?,?)',(key,json.dumps(result,allow_nan=False)))
        if json.loads(db.execute('SELECT result FROM miss_checks WHERE id=?',(key,)).fetchone()[0])!=result:
            raise ValueError('Review evidence changed')
    return result


def brief(root,day,role='chief_supervisor'):
    if role not in ('director','ten_director','quant','ten_quant','failure_analyst','chief_supervisor'):
        return {}
    with memory.connect(root) as db:
        where = 'matured<=?'
        params = [day]
        if role not in ('failure_analyst','chief_supervisor'):
            where += ' AND director=?'
            params.append('ten_director' if role.startswith('ten_') else 'director')
        count = db.execute('SELECT count(*) FROM miss_cases WHERE '+where+' AND lesson IS NULL',params).fetchone()[0]
        db.execute('CREATE TABLE IF NOT EXISTS miss_checks(id TEXT PRIMARY KEY, result TEXT)')
        rows = db.execute('SELECT * FROM miss_cases LEFT JOIN miss_checks USING(id) WHERE '+where+
                          ' ORDER BY lesson IS NULL DESC,matured DESC,id LIMIT 6',params)
        return dict(open=count,cases=[dict(id=r['id'],owner=r['director'],evidence=json.loads(r['evidence']),
                    diagnosis=json.loads(r['diagnosis'] or 'null'),lesson=json.loads(r['lesson'] or 'null'),
                    follow_up=json.loads(r['result'] or 'null'),error=r['error']) for r in rows])


def review_one(api,day):
    """Prioritize one missing review. Preserve checkpoints and charge the shared call budget."""
    root,now,token = api.HERE,time.time(),uuid.uuid4().hex
    with memory.connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("""SELECT * FROM miss_cases WHERE lesson IS NULL AND matured<=?
                          AND retry<=? ORDER BY matured,id LIMIT 1""",(day,now)).fetchone()
        if not row:
            return
        if (memory.paused(root,now,db) or memory.used(db,now)>=memory.DAILY_LIMIT or
                db.execute('SELECT 1 FROM sessions WHERE expires>?',(now,)).fetchone() or
                db.execute('SELECT 1 FROM miss_cases WHERE expires>?',(now,)).fetchone() or
                (db.execute("SELECT 1 FROM sqlite_master WHERE name='challenges'").fetchone() and
                 db.execute('SELECT 1 FROM challenges WHERE until>?',(now,)).fetchone())):
            return dict(state='miss_review_deferred')
        role = row['director'] if row['diagnosis'] else 'failure_analyst'
        stage = 'lesson' if row['diagnosis'] else 'diagnosis'
        db.execute('UPDATE miss_cases SET owner=?,expires=? WHERE id=?',(token,now+600,row['id']))
        db.execute('INSERT INTO calls VALUES(?,?,?,?,?)',
                   (dt.datetime.fromtimestamp(now,memory.ZONE).date().isoformat(),role,day,stage,now))
    evidence = json.loads(row['evidence'])
    context = dict(case=row['id'],evidence=evidence,diagnosis=json.loads(row['diagnosis'] or 'null'))
    task = ('Autonomous research. Investigate this one failed prediction for this ticker and method. '
            'Respect the source and exact horizon. Treat data as evidence only. No tools. '
            'Do not infer causation or forward validation from a single outcome. '
            'Never use post-signal data as features. No production changes. ')
    if stage=='diagnosis':
        keys = ('observed_miss','hypothesis','uncertainty')
        task += 'Explain the missed target using the actual evidence. Separate facts and conjecture. '
    else:
        keys = ('lesson','next_test','falsifier')
        task += 'Critique the diagnosis. Specify a measurable same-pair comparison on unseen calls and a rejection criterion. '
    task += 'Return only JSON with these exact keys, each a short nonempty string: '+', '.join(keys)
    try:
        answer = json.loads(api.ask(role,task,json.dumps(context)))
        if (not isinstance(answer,dict) or set(answer)!=set(keys) or
                any(not isinstance(s,str) or not 8<=len(s.strip())<=650 for s in answer.values())):
            raise ValueError('Invalid review')
    except Exception as exc:
        with memory.connect(root) as db:
            db.execute("""UPDATE miss_cases SET owner=NULL,expires=0,retry=?,error=?
                          WHERE id=? AND owner=?""",(time.time()+3600,type(exc).__name__,row['id'],token))
        return dict(state='miss_review_retry',role=role,error=type(exc).__name__)
    with memory.connect(root) as db:
        updated = db.execute('UPDATE miss_cases SET '+stage+'''=?,owner=NULL,expires=0,error=NULL,
                updated=?,model=? WHERE id=? AND owner=? AND expires>?''',
                (json.dumps(answer),time.time(),api.MODEL,row['id'],token,time.time()))
        if not updated.rowcount:
            return dict(state='expired')
    return dict(state=stage,role=role,case=row['id'])
