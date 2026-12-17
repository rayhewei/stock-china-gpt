"""Replay time-aligned component votes and causal per-stock learners."""
import json
import numpy as np
import pandas as pd
from models import signals

NAMES = ('breakout','quant','candles','discovery')
METHODS = ('weighted','stack','adaptive')
PREFIX = 'blend:'


def encode(state):
    plan = state['ensemble_learning']
    payload = {k:plan[k] for k in ('weights','threshold','primary')}
    payload['components'] = state['components']
    src = PREFIX+json.dumps(payload,sort_keys=True,separators=(',',':'))
    decode(src)
    return src


def decode(src):
    from synthesis import check_plan
    from formula import validate
    from candles import split
    from features import parse
    if not src.startswith(PREFIX) or len(src)>1500:
        raise ValueError('invalid ensemble')
    spec = json.loads(src[len(PREFIX):])
    check_plan(spec)
    parts = spec['components']
    if set(parts)!=set(NAMES[1:]) or set(spec)!={'weights','threshold','components','primary'}:
        raise ValueError('invalid components')
    validate(parts['quant'])
    name,expr = split(parts['candles'])
    if not name:
        raise ValueError('candle required')
    if expr:
        validate(expr)
    parse(parts['discovery'])
    return spec


def learn(votes,trend,labels,plan):
    """Process only known outcomes. Each admitted training example owns five sessions."""
    n = len(votes)
    out = np.zeros((n,3),dtype=bool)
    out[:,0] = votes @ np.array(plan['weights']) >= plan['threshold']
    beta = np.zeros(6)
    beta[0] = -.85
    counts = np.zeros((2,4))
    wins = counts.copy()
    pending = None
    samples = 0
    for i in np.flatnonzero(votes.any(axis=1)):
        if pending is not None and i>=pending+5:
            j = pending
            x = np.r_[1.,votes[j],trend[j]]
            y = int(labels[j])
            beta += .35*(y-1/(1+np.exp(-np.clip(x@beta,-30,30))))*x
            counts[trend[j]] += votes[j]
            wins[trend[j]] += votes[j]*y
            samples += 1
            pending = None
        if pending is None:
            pending = i
        if samples<8:
            continue
        v = votes[i]
        logit = np.r_[1.,v,trend[i]] @ beta
        out[i,1] = logit>=np.log(.4/.6)
        # Shrink sparse stock/trend results toward a fixed 30% prior.
        rates = (wins[trend[i]]+1.5)/(counts[trend[i]]+5)
        out[i,2] = v.sum()>=2 and (v@rates)>=.4*v.sum()
    return out


def compute(d,calendar,src):
    plan = decode(src)
    maps = signals(d,candidates=plan['components'])
    pos = calendar.get_indexer(d.date)
    if (pos<0).any():
        raise ValueError('missing exchange sessions')
    votes = np.zeros((len(calendar),4),dtype=int)
    votes[pos] = np.column_stack([maps[name] for name in NAMES])
    prices = d.set_index('date').reindex(calendar)
    entry = (prices.open*1000).round().shift(-1)
    peak = (prices.high.where(prices.volume>0)*1000).round().rolling(4,min_periods=1).max().shift(-5)
    tradable = ((prices.high>prices.low)&(prices.volume>0)).shift(-1,fill_value=False)
    labels = (tradable & (peak*10>entry*11)).to_numpy()
    trend = (prices.close>prices.close.shift(20)).astype(int).to_numpy()
    out = learn(votes,trend,labels,plan)
    for k,name in enumerate(METHODS):
        maps[name] = pd.Series(out[pos,k],index=d.index)
    return maps,votes,trend,out
