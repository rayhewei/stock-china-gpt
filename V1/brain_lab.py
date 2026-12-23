"""Run bounded, agent-designed experiments on frozen breakout observations."""
import datetime as dt
import math

import organization as org
from collaboration.experiments import snapshot


# All inputs must be knowable at the signal close. No outcome, execution or free-form code.
FIELDS = {
    'breadth': (0, 1, 'fraction advancing'),
    'trend': (-1, 1, '20-session sum of market returns'),
    'risk': (0, 1, '10-session market return standard deviation'),
    'strength': (0, 1, '5-session stock return percentile'),
    'peer_excess': (-1, 1, '5-session pre-2026 fitted peer excess return'),
    'close': (0, 10000, 'signal close in yuan'),
    'industry_excess': (-1, 1, '5-session industry excess excluding stock'),
    'WEIGHTAVG_ROE': (-100, 100, 'reported weighted ROE in percent'),
    'YSTZ': (-1000, 1000, 'reported revenue growth in percent'),
    'SJLTZ': (-1000, 1000, 'reported earnings growth in percent'),
}
DISCLOSED = {'industry_excess','WEIGHTAVG_ROE','YSTZ','SJLTZ'}
NEEDS = {
    'peer_strength': ['peer_excess'], 'high_peer': ['peer_excess'],
    'relative_strength': ['strength'], 'top_decile': ['strength'],
    'strong_breadth': ['breadth'], 'weak_breadth': ['breadth'],
    'expansion': ['regime'], 'nonstress': ['regime'],
    'selective': ['regime','peer_excess','strength'],
    'industry': ['regime','industry_excess'],
    'fundamental': ['regime','WEIGHTAVG_ROE','YSTZ','SJLTZ'],
    'confirmed': ['regime','peer_excess','strength',*sorted(DISCLOSED)],
}
STRESS = {'early':'Jan-Jun 2026','late':'Jul-Dec 2026','recent':'since close minus 90 calendar days'}
HORIZONS = {5:'5d10',10:'10d15'}


def _freeze(root,day):
    if type(day) is not str or dt.date.fromisoformat(day).isoformat()!=day:
        raise ValueError('Expected an ISO close date')
    frozen = snapshot(root/'out',day,state=root/'state'/'collaboration')
    for folder,target in [(frozen,10),(frozen/'10d15',15)]:
        if org.read(folder/'summary.json').get('threshold_pct')!=target:
            raise ValueError('Unexpected horizon target')
    return frozen


def catalog(root,day):
    """Keep the planner on the same immutable close as the subsequent replay."""
    frozen = _freeze(root,day)
    ctx = org.read(frozen/'context'/'summary.json')
    return dict(asof=day,regime=ctx.get('regime'),
        horizon=[5,10],stress=STRESS,filters=list(org.FILTERS),
        fields_min_max_units=FIELDS,
        disclosed_mature={str(h):next((p['eligible'] for p in ctx.get(label,[])
                                      if p['policy']=='industry'),None) for h,label in HORIZONS.items()},
        definitions='strong_breadth >=.55, weak_breadth <.40, nonstress excludes unknown and stress, '
                    'relative_strength >=.8, top_decile >=.9, peer_strength >0, high_peer >=.03. '
                    'selective = expansion + relative_strength + peer_strength. '
                    'confirmed adds positive industry excess and positive ROE and both growth rates.',
        schema='Use horizon and stress. AND 1-4 total filters and/or numeric conditions. '
               'Use >= or < with up to six decimal places. Missing fields abstain. Industry and earnings '
               'require archived disclosures. Avoid industry, fundamental and confirmed if disclosed_mature is 0.',
        example=dict(horizon=5,stress='recent',filters=['nonstress'],
                     conditions=[dict(field='breadth',op='>=',value=.6)]))


def validate(action):
    """Accept a small JSON experiment, canonicalizing clause order for deduplication."""
    if (type(action) is not dict or set(action)-{'horizon','stress','filters','conditions'}
            or type(action.get('horizon')) is not int or action['horizon'] not in HORIZONS
            or type(action.get('stress')) is not str or action['stress'] not in STRESS):
        raise ValueError('Invalid horizon, stress or experiment keys')
    names = action.get('filters',[])
    terms = action.get('conditions',[])
    if (type(names) is not list or type(terms) is not list or not 1<=len(names)+len(terms)<=4
            or any(type(k) is not str or k not in NEEDS for k in names) or len(set(names))!=len(names)):
        raise ValueError('Use 1-4 distinct allowed filters or conditions')
    bounds = {}
    for c in terms:
        if type(c) is not dict or set(c)!={'field','op','value'}:
            raise ValueError('Invalid condition')
        field,op,value = c['field'],c['op'],c['value']
        if (type(field) is not str or field not in FIELDS or op not in ('>=','<')
                or type(value) not in (int,float) or not FIELDS[field][0]<=value<=FIELDS[field][1]
                or not math.isfinite(value) or (field,op) in bounds):
            raise ValueError('Invalid field, comparison or numeric threshold')
        bounds[field,op] = round(float(value),6) or 0.0
    if (any(value>=bounds.get((field,'<'),math.inf) for (field,op),value in bounds.items() if op=='>=')
            or ('weak_breadth' in names and {'strong_breadth','expansion','selective','confirmed'}.intersection(names))):
        raise ValueError('Contradictory conditions')
    return dict(horizon=action['horizon'],stress=action['stress'],filters=sorted(names),
                conditions=[dict(field=f,op=op,value=v) for (f,op),v in sorted(bounds.items())])


def _mature(frozen,day,horizon):
    import pandas as pd
    path = frozen/'context'/HORIZONS[horizon]/'decisions.csv'
    d = pd.read_csv(path,low_memory=False,dtype={'date':'string','end':'string','observed':'string'})
    seen = d.observed.notna()
    notice = d.loc[seen,'NOTICE_DATE'].astype(str).str[:10]
    if (pd.to_datetime(d.date,format='%Y-%m-%d',errors='coerce').isna().any()
            or d.date.gt(day).any() or d.duplicated(['code','date']).any()
            or not d.method.eq('breakout').all() or not d.breakout.eq(True).all()
            or d.loc[seen,'observed'].gt(d.loc[seen,'date']).any()
            or not notice.le(d.loc[seen,'date']).all() or pd.to_datetime(notice,errors='coerce').isna().any()):
        raise ValueError('Invalid breakout panel or future information')
    d = d[d.hit.notna() & d.end.le(day) & d.date.ge('2026-01-01')].copy()
    if (not d.hit.isin([0,1]).all() or not d.end.gt(d.date).all()
            or pd.to_datetime(d.end,format='%Y-%m-%d',errors='coerce').isna().any()
            or not d.status.isin(['hit','no_entry','missing_bar','flat_or_down','below_threshold']).all()
            or d.status.eq('hit').ne(d.hit.eq(1)).any()):
        raise ValueError('Invalid settled outcome')
    return d


def _metric(rows):
    from run import stats
    if rows.empty:
        return dict(n=0,wins=0,dates=0,precision=None,lower95=None)
    s = stats(rows,['method']).iloc[0]
    return dict(n=int(s.n),wins=int(s.wins),dates=int(s.dates),
                precision=round(float(s.precision),6),lower95=round(float(s.lower95),6))


def selection(d,plan):
    """Use identical causal clauses and observability rules on historical and future rows."""
    import numpy as np
    import pandas as pd
    fields = {k for name in plan['filters'] for k in NEEDS[name]}
    fields.update(c['field'] for c in plan['conditions'])
    available = d.breakout.eq(True)
    if fields.intersection(DISCLOSED):
        available &= d.observed.notna()
    if 'regime' in fields:
        available &= d.regime.isin(['expansion','mixed','contraction','stress'])
    for field in fields-{'regime'}:
        available &= np.isfinite(d[field])
    base = d[available]
    clauses = {k:org.masks(base,[k]) for k in plan['filters']}
    for term in plan['conditions']:
        k,op,v = term['field'],term['op'],term['value']
        clauses[k+op+str(v)] = base[k].ge(v) if op=='>=' else base[k].lt(v)
    return base,pd.DataFrame(clauses,index=base.index)


def run(root,day,action):
    """Match all comparisons on feature availability. Count locked entries as misses."""
    from context_study import paired_interval
    plan = validate(action)
    d = _mature(_freeze(root,day),day,plan['horizon'])
    base,matrix = selection(d,plan)
    clauses = list(matrix.columns)
    selected = matrix.all(axis=1)
    stress = {'early':base.date.le('2026-06-30'),
              'late':base.date.between('2026-07-01','2026-12-31'),
              'recent':base.date.ge(str(dt.date.fromisoformat(day)-dt.timedelta(days=90)))}[plan['stress']]
    sample = base[selected]
    ci = paired_interval(base,selected)
    ablations = {}
    stress_ablations = {}
    for key in clauses:
        if len(clauses)==1:
            break
        subset = matrix.drop(columns=key).all(axis=1)
        ablations[key] = _metric(base[subset])
        stress_ablations[key] = _metric(base[subset & stress])
    stress_count = int((selected & stress).sum())
    retention = {k:round(stress_count/m['n'],6) if m['n'] else None for k,m in stress_ablations.items()}
    from run import ticker_support
    return dict(action=plan,asof=day,exploratory=True,mature=len(d),
        ticker_support=ticker_support(sample,day),
        full=_metric(sample),control=_metric(base),stress=_metric(base[selected & stress]),
        stress_control=_metric(base[stress]),coverage=round(len(sample)/len(d),6) if len(d) else None,
        delta95=[round(float(x),6) if x is not None else None for x in ci],
        ablations=ablations,stress_ablations=stress_ablations,stress_retention_vs_ablation=retention,
        misses={k:int(sample.status.eq(k).sum()) for k in ('no_entry','missing_bar','flat_or_down','below_threshold')},
        caveat='Reused 2026+ breakout history only. Control requires observable inputs. Coverage uses all mature '
               'breakouts. Ablations drop the named clause. Stress retention is relative to each ablation. '
               'Wilson lower95 and paired 10-date block delta95 are '
               'descriptive, unadjusted for repeated trials. No forward proof or promotion.')
