"""CPU experiments on a single ticker and target. No production alert authority."""
import datetime as dt
import math

import numpy as np
import pandas as pd

if __package__:
    from . import ticker_models
    from .alert_policy import sample_gate
    from .market_data import features, targets
else:
    import ticker_models
    from alert_policy import sample_gate
    from market_data import features, targets


FAMILIES = ticker_models.FAMILIES
QUANTILES = (.80,.90,.95,.98)
MIN_CALLS = 10  # Development support for ranking, not a historical Slack gate.


def _features(frame):
    """Five trailing OHLCV feature vectors, oldest to most recent."""
    candles,_ = features(frame)
    c,v = frame.close,frame.volume
    extras = np.column_stack([
        c.pct_change(5,fill_method=None)*10,
        c.pct_change(fill_method=None).rolling(20).std()*30,
        np.log1p(v)-np.log1p(v.shift().rolling(20).mean()),
        (c/frame.high.shift().rolling(20).max()-1)*10,
    ])
    x = np.column_stack([candles,np.clip(extras,-5,5)]).astype(np.float32)
    x[v.to_numpy()<=0] = np.nan
    padded = np.pad(x,((4,0),(0,0)),constant_values=np.nan)
    return np.hstack([padded[i:i+len(x)] for i in range(5)])


def _split(calendar,ix,usable,h):
    """Every supervised outcome must mature strictly before the next block."""
    end = calendar.searchsorted('2026-01-01')
    a,b = calendar.searchsorted(['2023-01-01','2024-01-01'])
    before = ix[usable & (ix<end)]
    mode = 'fixed'
    if len(before) and (before<a).sum()<200:
        # Short IPO history. Never use 2026 or later to rescue a short split.
        a,b = before[int(.60*len(before))],before[int(.80*len(before))]
        mode = 'short_ipo'
    train = usable & (ix+h<a)
    cal = usable & (ix>=a) & (ix+h<b)
    val = usable & (ix>=b) & (ix+h<end)
    test = usable & (ix>=end)
    meta = dict(mode=mode,train=int(train.sum()),calibration=int(cal.sum()),
                validation=int(val.sum()),test=int(test.sum()),
                calibration_start=str(calendar[a]) if a<len(calendar) else None,
                validation_start=str(calendar[b]) if b<len(calendar) else None,
                test_start='2026-01-01')
    return train,cal,val,test,meta


def _calibrate(raw,fit_mask,y):
    """Calibrate a base-rate shift on the dedicated block, preserving score order."""
    p = np.clip(raw,1e-7,1-1e-7)
    logits = np.log(p/(1-p))
    offset = 0.
    for _ in range(24):
        prob = 1/(1+np.exp(-logits[fit_mask]-offset))
        gradient = (prob-y[fit_mask]).sum()+offset
        step = gradient/(1+(prob*(1-prob)).sum())
        offset -= float(np.clip(step,-1,1))
        if abs(step)<1e-8:
            break
    return 1/(1+np.exp(-logits-offset)),offset


def _calls(ix,flags,h):
    """Thin by exchange session, not by the number of bars present for this stock."""
    result = np.zeros(len(ix),dtype=bool)
    next_allowed = 0
    for i in np.flatnonzero(flags):
        if ix[i]>=next_allowed:
            result[i] = True
            next_allowed = ix[i]+h
    return result


def _metrics(y,mask):
    n = int(mask.sum())
    wins = int(y[mask].sum())
    if not n:
        return dict(n=0,wins=0,precision=None,lower95=None)
    p = wins/n
    z = 1.96
    low = (wins+z*z/2-z*math.sqrt(wins*(1-p)+z*z/4))/(n+z*z)
    return dict(n=n,wins=wins,precision=p,lower95=max(0.,low))


def _rank(row):
    # Descriptive uncertainty only. This interval is not corrected for AutoML selection.
    valid = row['validation']
    return valid['lower95'],valid['n'],-row['brier']


def _trial(family,variant,x,y,ix,h,train,cal,val,test):
    predict = cal | val | test
    values = np.asarray(ticker_models.fit_predict(family,x[train],y[train],
                                                   x[predict],variant=variant),dtype=float)
    if (values.shape!=(int(predict.sum()),) or not np.isfinite(values).all()
            or not ((values>=0)&(values<=1)).all()):
        raise ValueError('Model returned invalid probabilities')
    raw = np.full(len(ix),np.nan)
    raw[predict] = values
    scores,offset = _calibrate(raw,cal,y)
    diagnostics = dict(variant=variant,logit_offset=offset,
        raw_brier=float(np.square(raw[val]-y[val]).mean()),
        brier=float(np.square(scores[val]-y[val]).mean()))
    choices = []
    for threshold in np.unique(np.quantile(scores[cal],QUANTILES)):
        chosen = _calls(ix,val & (scores>=threshold),h)
        metrics = _metrics(y,chosen)
        if metrics['n']>=MIN_CALLS and metrics['wins'] and (scores[val]<threshold).any():
            choices.append(dict(diagnostics,threshold=float(threshold),
                                validation=metrics,status='ok'))
    if not choices:
        return dict(diagnostics,status='insufficient_support'),None
    return max(choices,key=_rank),scores


def _replay(row,scores,calendar,ix,y,test,h):
    above = test & (scores>=row['threshold'])
    picks = _calls(ix,above,h)
    mature = picks & (ix+h<len(calendar))
    since = str(dt.date.fromisoformat(str(calendar[-1]))-dt.timedelta(days=365))
    rolling = _metrics(y,mature & (ix>=calendar.searchsorted(since)))
    rolling['passes_sample_screen'] = sample_gate(rolling['wins'],rolling['n'])
    current = ix[-1]==len(calendar)-1 and test[-1]
    signal = bool(current and picks[-1])
    reason = ('missing_latest_features' if not current else 'below_threshold' if not above[-1]
              else 'overlap' if not signal else None)
    return dict(row,historical=_metrics(y,mature),rolling=rolling,
                pending=int(picks.sum()-mature.sum()),signal=signal,abstention=reason,
                score=float(scores[-1]) if current else None)


def evaluate(frame,calendar,horizon,families,variants=(0,1)):
    """Select by purged pre-2026 validation only. All later history is exploratory."""
    families = tuple(dict.fromkeys(families))
    variants = tuple(dict.fromkeys(variants))
    if horizon not in (5,10) or not families or not set(families)<=set(FAMILIES):
        raise ValueError('Unsupported ticker experiment')
    if not variants or any(type(v) is not int or v not in ticker_models.VARIANTS for v in variants):
        raise ValueError('Unsupported variant')
    calendar = pd.Index(calendar)
    if calendar.empty or not calendar.is_unique or not calendar.is_monotonic_increasing:
        raise ValueError('Expected ascending market sessions')
    if (not frame.date.is_monotonic_increasing or not frame.date.is_unique
            or not frame.date.isin(calendar).all()):
        raise ValueError('Expected unique chronological bars on the supplied calendar')
    d = frame.loc[frame.date>='2015-01-01'].reset_index(drop=True)
    result = dict(asof=str(calendar[-1]),horizon=horizon,research_only=True,
                  selected=None,status='insufficient_history',split={},families={},errors={})
    if d.empty:
        return result
    ix = calendar.get_indexer(d.date)
    x = _features(d)
    train,cal,val,test,split = _split(calendar,ix,np.isfinite(x).all(axis=1),horizon)
    result['split'] = split
    if train.sum()<150 or cal.sum()<50 or val.sum()<50 or calendar[-1]<'2026-01-01':
        return result
    # Shared V1 outcomes include locked/missing entries as misses and require
    # positive-volume highs strictly over entry × target on sessions 2..h.
    y = targets(d,calendar,horizon).astype(np.int8)
    if any(np.unique(y[m]).size<2 for m in (train,cal)):
        result['status'] = 'no_supported_model'
        result['reason'] = 'single_class_training_or_calibration'
        return result
    choices = {}
    for family in families:
        trials = []
        for variant in variants:
            try:
                trial,scores = _trial(family,variant,x,y,ix,horizon,train,cal,val,test)
            except (ImportError,RuntimeError,ValueError,OSError,ArithmeticError) as exc:
                error = type(exc).__name__+': '+str(exc)[:180]
                result['errors'][family] = error
                trial = dict(status='error',variant=variant,error=error)
            trials.append(trial)
            if trial['status']=='ok' and (family not in choices or _rank(trial)>_rank(choices[family][0])):
                choices[family] = trial,scores
        failed = all(t['status']=='error' for t in trials)
        result['families'][family] = dict(trials=trials,signal=False,score=None,
            status='error' if failed else 'insufficient_support')
    if not choices:
        result['status'] = ('error' if all(r['status']=='error' for r in result['families'].values())
                            else 'no_supported_model')
        return result
    result.update(status='ok',selected=max(choices,key=lambda f:_rank(choices[f][0])))
    for family,(trial,scores) in choices.items():
        result['families'][family].update(_replay(trial,scores,calendar,ix,y,test,horizon))
    return result
