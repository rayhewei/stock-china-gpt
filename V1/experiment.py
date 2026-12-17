"""Trusted experiment runner. Strategy authors cannot change evaluation rules."""
import json
from pathlib import Path
import pandas as pd
import run
from formula import validate


def measure(source,stress):
    validate(source)
    root = run.HERE.parent
    codes = (root/'StockTicker.txt').read_text(encoding='utf-8-sig').split()
    frames = {c:pd.read_csv(root/'StockData'/(c+'.csv')) for c in codes}
    days = pd.Index(sorted(set().union(*(set(d.date) for d in frames.values()))))
    seed = 100000000
    run.FORMULAS[str(seed)] = source
    rows = pd.DataFrame(r for c,d in frames.items() for r in run.evaluate(c,d,days,[seed]))
    done = rows.dropna(subset=['hit'])
    since = str(pd.Timestamp(days[-1]).date()-pd.Timedelta(days=90))
    subset = {'early':done.date.between('2026-01-01','2026-06-30'),
              'late':done.date.between('2026-07-01','2026-12-31'),
              'recent':done.date>=since}[stress]
    def table(sample):
        result = run.stats(sample,['method'])
        return json.loads(result.to_json(orient='index'))
    return dict(asof=days[-1],stocks=len(frames),full=table(done),stress=table(done[subset]),
                failures=done[done.method=='challenger_100000000'].status.value_counts().to_dict())


def passed(result):
    for part,n in [('full',300),('stress',100)]:
        table = result[part]
        candidate = table.get('challenger_100000000')
        if not candidate or candidate['n']<n or candidate['dates']<20:
            return False
        if candidate['precision']<.4 or candidate['lower95']<=max(table[k]['lower95'] for k in run.BASE_NAMES):
            return False
    return True


def decide(record):
    if not (passed(record['results']) and record['reviewer']['approve'] is True
            and record['evolution']['advance'] is True):
        return 'reject'
    from publish import submit
    submit(record['date'],record['engineer'])
    return 'submitted for forward shadow evaluation'
