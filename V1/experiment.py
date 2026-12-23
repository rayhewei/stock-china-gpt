"""Trusted experiment runner. Strategy authors cannot change evaluation rules."""
import json
import pandas as pd
import run
from formula import validate
from candles import PATTERNS, split, PREFIX



KEY = 'challenger_100000000'


def measure(source,stress):
    return measure_many([source],stress)[0]


def measure_many(sources,stress,workers=None,*,report=None):
    if not 1<=len(sources)<=(8+2*len(PATTERNS) if report else 8):
        raise ValueError('unexpected number of candidates')
    candidates = {}
    for i,source in enumerate(sources):
        pattern,expr = split(source)
        if source.startswith('discover:'):
            from features import parse
            parse(source)
        elif expr or not pattern:
            validate(expr)
        candidates[f'challenger_{100000000+i}'] = source
    root = run.HERE.parent
    from fetch import closed_tickers
    codes = closed_tickers(root)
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
        if report:
            result['stocks'] = sample.groupby('method').code.nunique()
        return json.loads(result.to_json(orient='index'))
    full, stressed = table(done), table(done[subset])
    if report:
        report.mkdir(parents=True,exist_ok=True)
        labels = dict(zip(candidates,sources))
        for name,table_data in [('all',full),('stress',stressed)]:
            pd.DataFrame.from_dict(table_data,orient='index').reindex([*run.BASE_NAMES,*candidates]).rename(index=labels).to_csv(report/(name+'.csv'),index_label='method')
        per_stock = run.stats(done[done.method.isin(candidates)],['code','method'])
        per_stock.rename(index=labels,level='method').to_csv(report/'stocks.csv')
        current = rows[rows.date==days[-1]][['date','code','method','close','target']].copy()
        current['method'] = current.method.replace(labels)
        current.to_csv(report/'research_only.csv',index=False)
    def select(t,name):
        data = {k:t[k] for k in run.BASE_NAMES if k in t}
        if name in t:
            data[KEY] = t[name]
        return data
    return [dict(asof=days[-1],stocks=len(frames),full=select(full,name),stress=select(stressed,name),
                 ticker_support=run.ticker_support(done[done.method==name],days[-1]),
                 failures=done[done.method==name].status.value_counts().to_dict()) for name in candidates]


def candle_screen(filters,stress,report):
    raw = [PREFIX+name+':' for name in PATTERNS]
    combined = [src+filters[i%len(filters)] for i,src in enumerate(raw)]
    sources = raw+combined+filters
    results = measure_many(sources,stress,report=report)
    n = len(raw)
    best = shortlist(sources[:2*n],results[:2*n])
    pos = sources.index(best['engineer'])%n
    best['controls'] = dict(pattern=raw[pos],filter=combined[pos][len(raw[pos]):],
                            standalone=results[pos]['full'].get(KEY),
                            filter_only=results[2*n+pos%len(filters)]['full'].get(KEY),
                            combined=results[pos+n]['full'].get(KEY))
    return best


def screen(sources,stress):
    return shortlist(sources,measure_many(sources,stress))


def shortlist(sources,results):
    def rank(i):
        r = results[i]
        examples = r.get('ticker_support',{}).get('examples',[])
        return passed(r), examples[0]['lower95'] if examples else -1, r['full'].get(KEY,{}).get('lower95',-1)
    best = max(range(len(results)),key=rank)
    return dict(engineer=sources[best],results=results[best],
                trials=[dict(source=s,full=r['full'].get(KEY),stress=r['stress'].get(KEY),
                             ticker_support=r.get('ticker_support',{}))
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
