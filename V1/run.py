"""Evaluate close-time signals against a common exchange calendar."""
from pathlib import Path
import json, sys, os
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd
from models import signals, BASE_NAMES
from audit import audit
from alert_policy import alert_mask, eligible_methods, sample_gate

HERE = Path(__file__).resolve().parent
OUT = HERE / 'out'
REG = HERE / 'registry.json'
NOW = datetime.now(timezone(timedelta(hours=8))).date()
MODE = sys.argv[1] if len(sys.argv)>1 else 'check'


def stats(events, keys):
    s = events.groupby(keys).agg(n=('hit','size'),wins=('hit','sum'),dates=('date','nunique'),price_hits=('price_hit','sum'))
    n = s.n
    p = s.wins / n
    s['precision'] = p
    s['price_precision'] = s.price_hits / n
    s['lower95'] = (p + 1.96**2/(2*n) - 1.96*np.sqrt((p*(1-p)+1.96**2/(4*n))/n))/(1+1.96**2/n)
    return s.sort_values(['lower95','n'],ascending=False)


def ticker_support(events, asof):
    """Exploratory support for one candidate on mature, non-overlapping calls."""
    since = str(pd.Timestamp(asof).date()-timedelta(days=365))
    sample = events[events.hit.notna() & events.date.between(since,asof)]
    if sample.empty:
        return dict(tested=0,matched=0,examples=[])
    if sample.method.nunique()!=1 or sample.duplicated(['code','date']).any():
        raise ValueError('Expected one method and distinct ticker dates')
    records = stats(sample,['code'])
    strong = records[sample_gate(records.wins,records.n)]
    examples = strong.head(5).reset_index()[['code','n','wins','precision','lower95']]
    return dict(tested=len(records),matched=len(strong),
                examples=json.loads(examples.to_json(orient='records')))


PROPOSALS = HERE/'proposals.json'
FORMULAS = json.loads(PROPOSALS.read_text()) if PROPOSALS.exists() else {}


def predict(d,seed):
    if seed is not None and int(seed)>=100000000:
        return signals(d,seed,FORMULAS[str(seed)])
    return signals(d,seed)


def evaluate(code,d,calendar,seeds,*,candidates=None):
    from blend import PREFIX, compute, decode
    if candidates and 'synthesis_plan' in candidates:
        maps,votes,trend,out = compute(d,calendar,candidates['synthesis_plan'])
        maps['union'] = pd.Series(votes.any(axis=1)[calendar.get_indexer(d.date)],index=d.index)
        for row in evaluate_masks(code,d,calendar,maps):
            i = calendar.get_loc(row['date'])
            row.update(votes=''.join(map(str,votes[i])),trend='up' if trend[i] else 'other',
                       accepted=''.join(map(str,out[i].astype(int))))
            yield row
        return
    blends = {s:FORMULAS.get(str(s),'') for s in seeds if FORMULAS.get(str(s),'').startswith(PREFIX)}
    seeds = [s for s in seeds if s not in blends]
    maps = signals(d,candidates=candidates) if candidates else predict(d,seeds[0] if seeds else None)
    for key,src in blends.items():
        maps[f'challenger_{key}'] = compute(d,calendar,src)[0][decode(src)['primary']]
    for seed in seeds[1:]:
        name = f'challenger_{seed}'
        maps[name] = predict(d,seed)[name]
    yield from evaluate_masks(code,d,calendar,maps)


def evaluate_masks(code,d,calendar,maps,horizon=5):
    factor = {5:110,10:115}[horizon]
    days = d.date.to_numpy()
    ix = calendar.get_indexer(days)
    data = d.set_index('date').reindex(calendar)
    op,hi,lo,cl,vol = (data[k].to_numpy() for k in ['open','high','low','close','volume'])
    for name,mask in maps.items():
        last = -horizon
        for i in ix[mask.to_numpy()]:
            if name!='union' and i-last < horizon:
                continue
            last = i
            row = dict(code=code,method=name,date=calendar[i],close=cl[i],target=(round(cl[i]*100)*factor//100+1)/100)
            if i+horizon >= len(calendar):
                yield dict(row,status='pending')
                continue
            entry = op[i+1]
            ok = vol[i+1]>0 and hi[i+1]>lo[i+1]
            window = hi[i+1:i+horizon+1]
            price_hit = bool((np.rint(window*1000)*100 > round(cl[i]*1000)*factor).any())
            sellable = np.flatnonzero((np.rint(window[1:]*1000)*100 > np.rint(entry*1000)*factor) & (vol[i+2:i+horizon+1]>0))
            hit = bool(ok and len(sellable))
            peak = np.nanmax(window[1:],initial=0)
            reason = ('hit' if hit else 'no_entry' if not ok else 'missing_bar' if np.isnan(window).any()
                      else 'flat_or_down' if peak<=entry else 'below_threshold')
            yield dict(row,status=reason,entry=entry,end=calendar[i+horizon],hit=int(hit),price_hit=int(price_hit),
                       first_hit=calendar[i+2+sellable[0]] if hit else '',peak_return=peak/entry-1 if ok and peak else None)


def research(reg,events,asof,horizon=5):
    # A nightly candidate gets one historical screen. Weekly winners enter shadow testing.
    week = NOW.strftime('%G-%V')
    month = NOW.strftime('%Y-%m')
    if MODE=='nightly':
        seed = int(NOW.strftime('%Y%m%d'))
        name = f'challenger_{seed}'
        # Rank a new research candidate by its strongest supported ticker.
        # This determines research order only. It never releases a model.
        candidate = events[events.method==name]
        if not candidate.empty:
            examples = ticker_support(candidate,asof)['examples']
            reg['pool'][str(seed)] = examples[0]['lower95'] if examples else 0.
        if reg.get('week',week)!=week and reg['pool']:
            choices = [s for s in reg['pool'] if s<str(seed)]
            if choices:
                winner = max(choices,key=reg['pool'].get)
                reg['shadow'][winner] = asof
                reg['pool'] = {k:v for k,v in reg['pool'].items() if k not in choices}
            for key,start in list(reg['shadow'].items()):
                recent = events[events.date>start]
                if recent.date.nunique()<20:
                    continue
                test = stats(recent,['method'])
                name = 'challenger_'+key
                baseline = test.reindex(list(BASE_NAMES)+['challenger_'+s for s in reg['active']]).lower95.max()
                if FORMULAS.get(key,'').startswith(('discover:','blend:')):
                    # Count only the candidate's own prospective dates, not market-wide dates.
                    if name not in test.index or test.loc[name,'dates']<20 or test.loc[name,'n']<100:
                        if (NOW-datetime.fromisoformat(start).date()).days<90:
                            continue
                        del reg['shadow'][key]
                        continue
                if name in test.index and test.loc[name,'n']>=100 and test.loc[name,'lower95']>baseline:
                    from promotion import authorized
                    source = FORMULAS.get(key,'') if horizon==5 else ''
                    if not authorized(horizon,key,start,source,asof):
                        if (NOW-datetime.fromisoformat(start).date()).days<90:
                            continue
                    else:
                        reg['active'][key] = asof
                del reg['shadow'][key]
        reg['week'] = week
        if reg.get('month')!=month:
            recent = events[events.date>=str(NOW-timedelta(days=90))]
            # Performance is rechecked for each pair on every close. Only an
            # explicit administrative stop can pause a released method globally.
            stats(recent,['code','method']).to_csv(OUT/'monthly.csv')
            reg['month']=month
        REG.write_text(json.dumps(reg,indent=2,sort_keys=True)+'\n')


def _ticker(args):
    code,frame,days,seeds,candidates,horizon = args
    if horizon==10:
        from models import _signals
        maps = _signals(frame,horizon=10)
        for seed in seeds:
            name = f'challenger_{seed}'
            maps[name] = _signals(frame,seed,horizon=10)[name]
        return list(evaluate_masks(code,frame,days,maps,10))
    return list(evaluate(code,frame,days,seeds,candidates=candidates))


def worker_registry(formulas):
    # Windows spawn workers must use the same frozen proposal list as the parent.
    global FORMULAS
    FORMULAS = formulas


def evaluate_market(frames,days,seeds=(),candidates=None,workers=None,horizon=5):
    jobs = ((code,frame,days,seeds,candidates,horizon) for code,frame in frames.items())
    workers = workers or min(4,os.cpu_count() or 1,max(1,int(os.environ.get('V1_WORKERS',4))))
    if workers==1:
        return pd.DataFrame(r for job in jobs for r in _ticker(job))
    with ProcessPoolExecutor(workers,initializer=worker_registry,initargs=(FORMULAS,)) as pool:
        return pd.DataFrame(r for batch in pool.map(_ticker,jobs,chunksize=12) for r in batch)


def screen(rows, pairs, asof, reg):
    """Apply one horizon's completed history to signals on that close only."""
    live = rows.loc[rows.date==asof,['code','method','date','close','target']]
    if live.duplicated(['code','method']).any():
        raise ValueError('Duplicate ticker and method at close')
    live = live.join(pairs,on=['code','method'],validate='many_to_one')
    live['alert'] = alert_mask(live, eligible_methods(BASE_NAMES,reg))
    live['qualifying_methods'] = live.groupby('code').alert.transform('sum').astype(int)
    return live


def write_screen(out, rows, pairs, reg, asof, horizon, coverage, total):
    live = screen(rows,pairs,asof,reg)
    alerts = live[live.alert]
    live.to_csv(out/'latest.csv',index=False)
    alerts.to_csv(out/'alerts.csv',index=False)
    # Keep individual wins and uncertainty even if several methods agree.
    ranked = alerts.sort_values(['qualifying_methods','lower95','code','method'],
                                ascending=[False,False,True,True])
    cols = ['code','method','n','wins','precision','lower95','qualifying_methods']
    samples = ranked[cols].head(12).astype({'n':int,'wins':int})
    summary = dict(asof=asof,coverage=coverage,total=total,horizon=horizon,threshold_pct=horizon+5,
                   alerts=int(alerts.code.nunique()),alert_pairs=len(alerts),
                   corroborated=int(alerts.loc[alerts.qualifying_methods>1,'code'].nunique()),
                   historical_examples=json.loads(samples.to_json(orient='records')))
    (out/'summary.json').write_text(json.dumps(summary,allow_nan=False))
    print('latest',len(live),'qualified tickers',summary['alerts'],'pairs',len(alerts))
    return summary


def main():
    global OUT, REG, FORMULAS
    ten = '--ten' in sys.argv
    if ten:
        OUT = HERE/'out'/'10d15'
        REG = HERE/'registry_10d15.json'
        FORMULAS = {}  # Five-day agent proposals have separate validation.
    OUT.mkdir(exist_ok=True,parents=True)
    reg = json.loads(REG.read_text()) if REG.exists() else dict(pool={},shadow={},active={},paused={})
    if MODE=='check' and os.environ.get('V1_RESEARCH_REVISION'):
        # Only data from the fetched branch. Never execute remote Python.
        import subprocess
        revision = os.environ['V1_RESEARCH_REVISION']
        if len(revision)!=40 or any(c not in '0123456789abcdef' for c in revision):
            raise ValueError('Invalid registry revision')
        def remote(file):
            return json.loads(subprocess.check_output(['git','show',revision+':V1/'+file],cwd=HERE))
        reg = remote(REG.name)
        if not ten:
            FORMULAS = remote('proposals.json')
    if MODE=='nightly':
        seen = reg.setdefault('reviewed_formulas',[])
        for key in FORMULAS:
            if key not in seen:
                reg['shadow'][key] = str(NOW)
                seen.append(key)
    seeds = sorted(map(int,set(reg['active'])|set(reg['shadow'])))
    if MODE=='nightly':
        seeds.append(int(NOW.strftime('%Y%m%d')))
    from fetch import closed_tickers
    codes = closed_tickers(HERE.parent)
    frames = {c:pd.read_csv(HERE.parent/'StockData'/(c+'.csv')) for c in codes}
    calendar = pd.Index(sorted(set().union(*(set(d.date) for d in frames.values()))))
    asof = calendar[-1]
    coverage = sum(d.date.iloc[-1]==asof for d in frames.values())
    if coverage < .95*len(frames):
        raise RuntimeError('partial market snapshot')
    rows = evaluate_market(frames,calendar,seeds,horizon=10 if ten else 5)
    rows.to_csv(OUT/'signals.csv',index=False)
    # Preserve the exact exchange sessions used to evaluate entries and exits.
    (OUT/'calendar.json').write_text(json.dumps(calendar.tolist()),encoding='utf8')
    done = rows.dropna(subset=['hit']).copy()
    done[['hit','price_hit']] = done[['hit','price_hit']].astype(int)
    horizon = 10 if ten else 5
    if MODE=='check':
        from promotion import identity
        starts = reg['shadow']
        sources = {k:FORMULAS.get(k,'') for k in starts}
        tokens = {k:identity(horizon,k,start,sources[k]) for k,start in starts.items() if start<asof}
        (OUT/'shadow.json').write_text(json.dumps(dict(asof=asof,horizon=horizon,
            identities=tokens,starts=starts,sources=sources)))
    research(reg,done,asof,horizon)
    categories = {}
    for key,source in FORMULAS.items():
        if source.startswith(('discover:','blend:')):
            status = ('active' if key in reg['active'] else 'shadow' if key in reg['shadow']
                      else 'retired' if key in reg.get('reviewed_formulas',[]) else 'pending')
            category = 'cross_research' if source.startswith('blend:') else source.split(':')[1]
            categories[key] = dict(category=category,status=status,method='challenger_'+key)
    (OUT/'discovery_categories.json').write_text(json.dumps(categories,indent=2))
    fixed = done[done.date.str.startswith('2026') & done.method.isin(BASE_NAMES) & done.end.str.startswith('2026')]
    audit(fixed,OUT)
    for label,sample in [('2026',fixed),('rolling',done[done.date>=str(pd.Timestamp(asof).date()-timedelta(days=365))])]:
        methods = stats(sample,['method'])
        pairs = stats(sample,['code','method'])
        methods.to_csv(OUT/(label+'_methods.csv'))
        pairs.to_csv(OUT/(label+'_pairs.csv'))
        pairs[pairs.price_precision>.9].to_csv(OUT/(label+'_price_over90.csv'))
        pairs[pairs.precision>.9].to_csv(OUT/(label+'_over90.csv'))
        print(label,asof,coverage,methods,sep='\n')
    pd.crosstab(done.method,done.status).to_csv(OUT/'failures.csv')
    write_screen(OUT,rows,pairs,reg,asof,horizon,coverage,len(frames))
    if MODE=='daily' and asof!=str(NOW):
        print('No fresh close. Notifications suppressed.')


if __name__=='__main__':
    main()
