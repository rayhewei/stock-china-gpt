"""Research-only readiness checks, duplicate detection and deterministic challenges."""
import csv
import datetime as dt
from functools import lru_cache
import json
import math
import sqlite3
from contextlib import closing

import brain_lab as lab
import brain_memory as memory
from collaboration import board
import organization as org


OWNERS = {'industry_excess':'sector_network', 'peer_excess':'sector_network',
          'WEIGHTAVG_ROE':'fundamentals', 'YSTZ':'fundamentals', 'SJLTZ':'fundamentals',
          'capital_flow':'capital_flow', 'news_events':'news_events', 'forward':'operations_manager'}
_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, csv.Error)


def _source(root,day):
    if type(day) is not str or dt.date.fromisoformat(day).isoformat()!=day:
        raise ValueError('Invalid close date')
    frozen = root/'state'/'collaboration'/'snapshots'/day
    base = frozen if frozen.exists() else root/'out'
    if org.snapshot(base)!=day:
        raise ValueError('Mismatched close')
    return base


@lru_cache(maxsize=4)
def _available(base,day,horizon,version):
    """Cache only feature availability. The lab uses the same maturity and disclosure checks."""
    import numpy as np
    import pandas as pd
    d = lab._mature(base,day,horizon)
    seen = d.observed.notna()
    if seen.any():
        observed = pd.to_datetime(d.loc[seen,'observed'],format='%Y-%m-%d',errors='raise')
        notice = pd.to_datetime(d.loc[seen,'NOTICE_DATE'].astype(str).str[:10],errors='raise')
        if (notice>observed).any():
            raise ValueError('Observation predates publication')
    available = {'regime':d.regime.isin(['expansion','mixed','contraction','stress'])}
    for field in lab.FIELDS:
        mask = pd.Series(False,index=d.index)
        if field in d and pd.api.types.is_numeric_dtype(d[field]):
            mask = np.isfinite(d[field])
        available[field] = (mask & seen) if field in lab.DISCLOSED else mask
    return pd.DataFrame(available)


def _matrix(root,day,horizon):
    base = _source(root,day)
    folder = base if horizon==5 else base/'10d15'
    if org.read(folder/'summary.json').get('threshold_pct')!=horizon+5:
        raise ValueError('Mismatched target')
    stat = (base/'context'/lab.HORIZONS[horizon]/'decisions.csv').stat()
    return _available(base,day,horizon,(stat.st_mtime_ns,stat.st_size))


def _eligible(matrix,fields):
    return int(matrix[sorted(fields)].all(axis=1).sum())


def workload_current(meta,day):
    """The management clock may be a later calendar day than the audited close."""
    return bool(day and meta.get('asof',meta.get('time','')[:10])==day)


def _reports(root,day,h):
    out = root/'out'
    management = root/'state'/'supervisor'
    flags = dict.fromkeys(['coverage','failures','forward','vision','workload','tickers','ticker_ml'],False)
    try:
        if org.snapshot(out)!=day:
            return flags
    except _ERRORS:
        return flags
    for name in flags:
        try:
            if name=='tickers':
                flags[name] = bool(org.ticker_evidence(out,day,h))
            elif name=='ticker_ml':
                flags[name] = bool(org.ml_evidence(root,day,h))
            elif name=='workload':
                flags[name] = (workload_current(org.read(management/'management.json'),day)
                    and bool(org.read(management/'audit.json').get('observed_roles_done_expected')))
            elif name=='failures':
                path = (out if h==5 else out/'10d15')/'failures.csv'
                with path.open(encoding='utf8') as f:
                    flags[name] = bool(next(csv.DictReader(f),{}).get('method'))
            else:
                folder,key = ('context',lab.HORIZONS[h]) if name=='coverage' else (name,str(h))
                report = org.read(out/folder/'summary.json')
                flags[name] = report.get('asof')==day and bool(report.get(key))
        except _ERRORS:
            pass
    return flags


def readiness(root,day):
    """Summarize observable mature rows, without examining which forecasts won."""
    info = dict(asof=day,horizons={},feeds={},owners=dict(OWNERS))
    for h in lab.HORIZONS:
        row = dict(ready=False,mature=0,fields={},filters={},reports=_reports(root,day,h),error=None)
        info['horizons'][str(h)] = row
        try:
            matrix = _matrix(root,day,h)
            row.update(ready=bool(len(matrix)),mature=len(matrix),
                       fields={k:int(matrix[k].sum()) for k in matrix},
                       filters={k:_eligible(matrix,fields) for k,fields in lab.NEEDS.items()})
            if not len(matrix):
                row['error'] = 'No settled breakout observations'
        except _ERRORS as exc:
            row['error'] = 'Missing or inconsistent point-in-time data ('+type(exc).__name__+')'
    for name in ('capital_flow','news_events'):
        try:
            info['feeds'][name] = org.feed(root.parent/'StockData'/'alternative'/(name+'.csv'),day)
        except _ERRORS:
            info['feeds'][name] = dict(available=False,error='Invalid or untimestamped feed')
    return info


def _visibility(root,day,spec):
    h = spec['horizon']
    fields = {field for name in spec['filters'] for field in lab.NEEDS[name]}
    fields.update(c['field'] for c in spec['conditions'])
    try:
        matrix = _matrix(root,day,h)
        eligible = _eligible(matrix,fields)
        missing = sorted(k for k in fields if not matrix[k].any())
    except _ERRORS:
        return dict(horizon=h,allowed=False,reason='invalid_panel',eligible=0)
    owners = sorted({OWNERS.get(k,'operations_manager') for k in (missing or fields)})
    return dict(horizon=h,allowed=bool(eligible),reason='ready' if eligible else 'unavailable',
                eligible=eligible,missing=missing,owners=owners if not eligible else [])


def filter_check(root,day,horizon,filters):
    """Also available to the existing named-filter replay pipeline."""
    try:
        spec = lab.validate(dict(horizon=horizon,filters=filters,stress='recent'))
    except ValueError:
        return dict(horizon=horizon,allowed=False,reason='invalid_filters',eligible=0)
    return _visibility(root,day,spec)


def signature(spec):
    """A new stress window or another spelling of the same filter is not a new primary."""
    spec = lab.validate(spec)
    names = set(spec['filters'])
    if 'confirmed' in names:
        names.remove('confirmed')
        names.update(('selective','industry','fundamental'))
    if 'selective' in names:
        names.remove('selective')
        names.update(('expansion','relative_strength','peer_strength'))
    terms = {(c['field'],c['op']):c['value'] for c in spec['conditions']}
    for k,field,op,value in [('strong_breadth','breadth','>=',.55),('weak_breadth','breadth','<',.4),
                             ('top_decile','strength','>=',.9),('relative_strength','strength','>=',.8),
                             ('high_peer','peer_excess','>=',.03)]:
        if k in names:
            names.remove(k)
            terms[field,op] = (max if op=='>=' else min)(value,terms.get((field,op),value))
    if 'expansion' in names:
        names.discard('nonstress')
        if terms.get(('breadth','>='),0)<=.55:
            terms.pop(('breadth','>='),None)
    if terms.get(('peer_excess','>='),0)>0:
        names.discard('peer_strength')
    return org.fingerprint([spec['horizon'],sorted(names),sorted(terms.items())])


def _history(root,day,role,same_close=False):
    """Never reveal a private researcher's plans or even a duplicate-match signal."""
    path = memory.home(root)/'research.db'
    if not path.exists():
        return []
    isolated = role in board.PRIVATE or role=='experiment'
    earliest = day if same_close else (dt.date.fromisoformat(day)-dt.timedelta(days=30)).isoformat()
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        rows = db.execute("""SELECT role,asof,plan,observation,reflection FROM sessions
            WHERE asof BETWEEN ? AND ? AND observation IS NOT NULL ORDER BY asof DESC,rowid DESC""",
            (earliest,day))
        history = []
        for name,close,plan,observation,reflection in rows:
            if name!=role and (isolated or name in board.PRIVATE or name=='experiment'):
                continue
            action = json.loads(plan)['action']
            measured = json.loads(observation)['summary']
            if action['tool']!='test' or 'full' not in measured:
                continue
            history.append((name,close,action['spec'],measured,json.loads(reflection or '{}')))
        return history


def context(root,day,role):
    if role not in board.ROLES:
        raise ValueError('Unknown role')
    failures = []
    for name,close,spec,metrics,note in _history(root,day,role):
        if note.get('decision') in ('retire','revise','abstain'):
            failures.append(dict(role=name,asof=close,spec=spec,decision=note['decision'],
                                 full=metrics['full'],lesson=note.get('lesson','')[:240]))
            if len(failures)>=3:
                break
    return dict(readiness=readiness(root,day),prior_failures=failures)


def check(root,day,role,plan):
    """Reject same-close repetitions and pause previously retired rules for 30 calendar days."""
    if role not in board.ROLES:
        raise ValueError('Unknown role')
    action = plan['action']
    if action['tool']=='inspect':
        h = action['horizon']
        ready = _reports(root,day,h).get(action['source'],False)
        return dict(allowed=ready,horizon=h,reason='ready' if ready else 'stale_or_missing_report')
    if action['tool']=='ml_trial':
        if not org.valid_ml_trial(role,action):
            raise ValueError('Invalid ticker ML trial')
        h = action['horizon']
        try:
            brief = org.ml_evidence(root,day,h) if org.snapshot(root/'out')==day else {}
        except _ERRORS:
            brief = {}
        if not brief:
            return dict(allowed=False,horizon=h,reason='stale_or_missing_report')
        # The worker can rotate displayed codes while the model writes its plan.
        # The frozen selection was checked against its original planning context.
        import ticker_ml
        allowed = action['code'] in brief['codes'] or action['code'] in ticker_ml.universe(root,day)
        return dict(allowed=allowed,horizon=h,reason='ready' if allowed else 'ticker_unavailable')
    if action['tool']!='test':
        raise ValueError('Unknown research tool')
    spec = lab.validate(action['spec'])
    gate = _visibility(root,day,spec)
    if gate['allowed']:
        gate['signature'] = signature(spec)
        for name,close,prior,_,note in _history(root,day,role):
            if (close==day or note.get('decision')=='retire') and gate['signature']==signature(prior):
                gate.update(allowed=False,reason='duplicate' if close==day else 'retired',
                            previous=dict(role=name,asof=close))
                break
    return gate


def blocked(gate):
    summary = dict(available=False,source='policy',reason=gate['reason'],horizon=gate['horizon'])
    return dict(summary=summary,result=dict(summary,policy=gate))


def challenge(result):
    """Compare the rule to all reported competing controls without granting promotion."""
    primary,stress = result.get('full',{}),result.get('stress',{})
    baselines = {'eligible':result.get('control',{}), **result.get('ablations',{})}
    stress_bases = {'eligible':result.get('stress_control',{}), **result.get('stress_ablations',{})}
    def delta(a,b):
        if a.get('precision') is not None and b.get('precision') is not None:
            return round(a['precision']-b['precision'],6)
    comparisons = {}
    for key,base in baselines.items():
        comparisons[key] = dict(delta=delta(primary,base),stress_delta=delta(stress,stress_bases.get(key,{})),
            retention=round(primary['n']/base['n'],6) if base.get('n') and primary.get('n') is not None else None)
    best = min((k for k in comparisons if comparisons[k]['delta'] is not None),
               key=lambda k:comparisons[k]['delta'],default=None)
    minimum = comparisons[best]['delta'] if best else None
    stress_min = min((v['stress_delta'] for v in comparisons.values() if v['stress_delta'] is not None),default=None)
    interval = result.get('delta95') or [None,None]
    status = 'insufficient'
    if all(v['delta'] is not None and v['stress_delta'] is not None for v in comparisons.values()):
        if minimum<=0 or stress_min<=0:
            status = 'contradicted'
        elif len(interval)==2 and all(type(x) in (int,float) and math.isfinite(x) for x in interval):
            status = 'replicate_only' if interval[0]>0 else 'uncertain'
    return dict(status=status,best_control=best,delta=minimum,stress_delta=stress_min,
                comparisons=comparisons,exploratory=True)
