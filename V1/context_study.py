"""Research-only, paired filtering of the original non-overlapping breakout signals."""
import json
import numpy as np
import pandas as pd
from industries import STORE,refresh
from market_data import HERE
from run import stats

OUT = HERE/'out'/'context'
START = '2026-01-01'


def market(close):
    r = close.pct_change(fill_method=None)
    valid = r.count(axis=1)>=.95*len(close.columns)
    index = r.mean(axis=1).where(valid)
    breadth = r.gt(0).sum(axis=1).div(r.count(axis=1)).where(valid)
    trend = index.rolling(20).sum()
    risk = index.rolling(10).std()
    high = risk.rolling(252,min_periods=120).quantile(.8).shift()
    state = pd.Series(np.select([risk>high,(trend>0)&(breadth>=.55),
                       (trend<0)&(breadth<=.45)],['stress','expansion','contraction'],
                       default='mixed'),index=index.index).where(high.notna()&trend.notna(),'unknown')
    # Freeze five peers per stock using pre-2026 residual returns only.
    residual = r.sub(index,axis=0)
    history = residual.loc[(r.index<START)&(r.index>='2023-01-01')]
    corr = history.corr(min_periods=200)
    links = {c:corr[c].drop(c).dropna().nlargest(5).index.tolist() for c in r}
    week = close.pct_change(5,fill_method=None)
    relative = week.sub(week.mean(axis=1),axis=0)
    peers = {}
    for c,names in links.items():
        sample = relative[names]
        peers[c] = sample.mean(axis=1).where(sample.count(axis=1)>=3)
    return pd.DataFrame(dict(regime=state,breadth=breadth,trend=trend,risk=risk)),pd.DataFrame(peers),week,links



def sectors(day,week,observations):
    frame = pd.DataFrame.from_dict(observations,orient='index').reindex(week.index)
    frame = frame[frame.NOTICE_DATE.str[:10]<=day].copy()
    frame['relative'] = week
    group = frame.groupby('BOARD_NAME').relative
    n = group.transform('count')-frame.relative.notna().astype(int)
    frame['industry_excess'] = ((group.transform('sum')-frame.relative.fillna(0))/n.clip(lower=1)).where(n>=2)
    benchmark = (week.sum()-week.fillna(0))/(week.count()-week.notna().astype(int)).clip(lower=1)
    frame['industry_excess'] -= benchmark
    frame['peers'] = n
    return frame[['BOARD_NAME','REPORTDATE','NOTICE_DATE','WEIGHTAVG_ROE','YSTZ','SJLTZ','industry_excess','peers']]


def filters(rows):
    known = rows.regime!='unknown'
    regime = rows.regime=='expansion'
    peer = rows.peer_excess>0
    momentum = rows.strength>=.8
    group = rows.industry_excess>0
    earnings = (rows.WEIGHTAVG_ROE>0)&(rows.YSTZ>0)&(rows.SJLTZ>0)
    return dict(breakout=pd.Series(True,index=rows.index),expansion=regime,
                peer_strength=peer,relative_strength=momentum,
                selective=regime&peer&momentum,
                industry=known&group,fundamental=known&earnings,
                confirmed=regime&peer&momentum&group&earnings)


def paired_interval(base,mask):
    # Resample the same contiguous ten-date blocks for both policies.
    if base.date.nunique()<30 or base[mask.loc[base.index]].date.nunique()<20:
        return None,None
    daily = base.assign(selected=base.hit.where(mask)).groupby('date')[['hit','selected']].agg(['sum','count'])
    n = len(daily)
    starts = np.random.default_rng(351).integers(n,size=(2000,(n+9)//10,1))
    ix = ((starts+np.arange(10))%n).reshape(2000,-1)[:,:n]
    wins,count,accepted,total = daily.to_numpy()[ix].sum(axis=1).T
    if (total==0).any():
        return None,None
    return np.quantile(accepted/total-wins/count,[.025,.975])


def report(rows,dest,asof):
    dest.mkdir(exist_ok=True,parents=True)
    done = rows.hit.notna()
    table = []
    for name,mask in filters(rows).items():
        rows[name] = mask
        base = done.copy()
        if name in ('industry','fundamental','confirmed'):
            base &= rows.observed.notna()
        sample = rows[base&mask]
        n = len(sample)
        lower = float(stats(sample,['method']).lower95.iloc[0]) if n else None
        lo,hi = paired_interval(rows[base],mask)
        table.append(dict(policy=name,delta_low=lo,delta_high=hi,eligible=int(base.sum()),accepted=n,days=sample.date.nunique(),
                          hits=int(sample.hit.sum()),coverage=n/base.sum() if base.any() else None,
                          precision=sample.hit.mean(),lower95=lower,baseline=rows.loc[base,'hit'].mean(),
                          rejected_precision=rows.loc[base&~mask,'hit'].mean(),
                          latest=int(((rows.date==asof)&mask).sum())))
    summary = pd.DataFrame(table)
    summary.to_csv(dest/'comparison.csv',index=False)
    stats(rows[done],['regime']).to_csv(dest/'regimes.csv')
    rows.to_csv(dest/'decisions.csv',index=False)
    rows.loc[rows.date==asof,['date','code','close','regime','breadth','strength','peer_excess',
        'observed','BOARD_NAME','industry_excess','peers','REPORTDATE','NOTICE_DATE','WEIGHTAVG_ROE',
        'YSTZ','SJLTZ',*filters(rows)]].to_csv(dest/'latest_research.csv',index=False)
    return json.loads(summary.to_json(orient='records'))


def main():
    try:
        refresh()
    except Exception as error:
        print('Industry data unavailable',type(error).__name__)
    from fetch import closed_tickers
    # Keep the 2023 peer fit and a full year of preceding warm-up in memory.
    codes = closed_tickers(HERE.parent)
    series = {}
    for code in codes:
        d = pd.read_csv(HERE.parent/'StockData'/(code+'.csv'),usecols=['date','close','volume'])
        d = d[d.date>='2022-01-01'].set_index('date')
        series[code] = d.close.where(d.volume>0)
    close = pd.DataFrame(series).sort_index()
    del series
    days = close.index.rename(None)
    asof = days[-1]
    if close.iloc[-1].count()<.95*len(codes):
        raise RuntimeError('Incomplete market close')
    conditions,peers,week,links = market(close)
    OUT.mkdir(exist_ok=True,parents=True)
    conditions.loc[START:].to_csv(OUT/'regimes.csv',index_label='date')
    (OUT/'peer_map.json').write_text(json.dumps(links))
    strength = week.rank(axis=1,pct=True)
    snapshots = {}
    for path in sorted(STORE.glob('????-??-??.json')):
        if path.stem in days and START<=path.stem<=asof:
            snapshots[path.stem] = sectors(path.stem,week.loc[path.stem],json.loads(path.read_text()))
    summary = dict(asof=asof,research_only=True,regime=conditions.regime.iloc[-1],
                   sector_coverage=len(snapshots.get(asof,[])))
    for name,base in [('5d10',HERE/'out'),('10d15',HERE/'out'/'10d15')]:
        if json.loads((base/'summary.json').read_text())['asof']!=asof:
            raise RuntimeError('Mismatched close')
        signals = pd.read_csv(base/'signals.csv')
        rows = signals[signals.method=='breakout'].copy().join(conditions,on='date')
        i,j = days.get_indexer(rows.date),close.columns.get_indexer(rows.code)
        if min(i.min(),j.min())<0:
            raise ValueError('Unknown signal')
        rows['peer_excess'] = peers.to_numpy()[i,j]
        rows['strength'] = strength.to_numpy()[i,j]
        if snapshots:
            info = pd.concat(snapshots,names=['date','code'])
            rows = rows.join(info,on=['date','code'])
        else:
            for col in ('BOARD_NAME','REPORTDATE','NOTICE_DATE','WEIGHTAVG_ROE','YSTZ','SJLTZ','industry_excess','peers'):
                rows[col] = np.nan
        rows['observed'] = rows.date.where(rows.BOARD_NAME.notna())
        summary[name] = report(rows,OUT/name,asof)
    tmp = OUT/'summary.tmp'
    tmp.write_text(json.dumps(summary,indent=2))
    tmp.replace(OUT/'summary.json')
    print(asof,summary['regime'],summary['sector_coverage'])


if __name__=='__main__':
    main()
