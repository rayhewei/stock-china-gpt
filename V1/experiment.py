"""Trusted experiment runner. Strategy authors cannot change evaluation rules."""
import json
import pandas as pd
import run
from formula import validate



KEY = 'challenger_100000000'


def measure(source,stress):
    return measure_many([source],stress)[0]


def measure_many(sources,stress,workers=None):
    if not 1<=len(sources)<=8:
        raise ValueError('expected 1-8 candidates')
    candidates = {}
    for i,source in enumerate(sources):
        validate(source)
        candidates[f'challenger_{100000000+i}'] = source
    root = run.HERE.parent
    codes = (root/'StockTicker.txt').read_text(encoding='utf-8-sig').split()
    frames = {c:pd.read_csv(root/'StockData'/(c+'.csv')) for c in codes}
    days = pd.Index(sorted(set().union(*(set(d.date) for d in frames.values()))))
    rows = run.evaluate_market(frames,days,candidates=candidates,workers=workers)
    done = rows.dropna(subset=['hit'])
    since = str(pd.Timestamp(days[-1]).date()-pd.Timedelta(days=90))
    subset = {'early':done.date.between('2026-01-01','2026-06-30'),
              'late':done.date.between('2026-07-01','2026-12-31'),
              'recent':done.date>=since}[stress]
    def table(sample):
        result = run.stats(sample,['method'])
        return json.loads(result.to_json(orient='index'))
    full, stressed = table(done), table(done[subset])
    def select(t,name):
        data = {k:t[k] for k in run.BASE_NAMES if k in t}
        if name in t:
            data[KEY] = t[name]
        return data
    return [dict(asof=days[-1],stocks=len(frames),full=select(full,name),stress=select(stressed,name),
                 failures=done[done.method==name].status.value_counts().to_dict()) for name in candidates]


def screen(sources,stress):
    results = measure_many(sources,stress)
    def rank(i):
        r = results[i]
        return passed(r), r['full'].get(KEY,{}).get('lower95',-1)
    best = max(range(len(results)),key=rank)
    return dict(engineer=sources[best],results=results[best],
                trials=[dict(source=s,full=r['full'].get(KEY),stress=r['stress'].get(KEY))
                        for s,r in zip(sources,results)])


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
    submit(record['date'],record['engineer'],record.get('slot'))
    return 'submitted for forward shadow evaluation'
