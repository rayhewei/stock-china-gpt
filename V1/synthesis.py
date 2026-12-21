"""Daily cross-research synthesis. Record the design before scoring outcomes."""
import json


TASKS = {
 'research_synthesis': """Synthesize quantitative, candle and discovery lessons into one falsifiable hypothesis. Use only these four binary votes, no extra eligibility tests. Fixed order: breakout B, quantitative Q, candle C and discovery D. Note common upstream signals. Return JSON only {"hypothesis":"...","redundancy":"...","falsifier":"..."}.""",
 'ensemble_learning': """Pre-register a positive weighted consensus. B,Q,C,D weights are integers 1-4. Threshold must exceed the largest single weight and not exceed their sum. Pick primary weighted, stack (online logistic), or adaptive (stock and trend conditioned voting). Return JSON only {"weights":[1,1,1,1],"threshold":2,"primary":"weighted","reason":"..."} with your values.""",
 'contradiction_analysis': """Use agreement and disagreement outcomes, pair overlaps, stock trends and later-period results. Which conflicts signal failure or redundancy? Quantify one example, flag sparse evidence and propose one falsifiable follow-up. Return JSON only {"finding":"...","warning":"...","next":"..."}.""",
 'meta_learning': """Compare predeclared weighted, online stacking and stock/trend-conditioned methods with their components, including coverage, failure modes and later precision. State whether to abstain or nominate ONLY the predeclared primary for prospective testing. Return JSON only {"nominate":false,"lesson":"...","next":"..."}.""",
 'reviewer': """Independently audit primary for leakage, abstention, correlated signals, multiple comparisons and improvement over each control. JSON only {"approve":false,"reason":"..."}. True only to authorize prospective testing.""",
 'evolution': """Assess the primary, reviewer and meta-learning evidence. Only allow forward research if supported. JSON only {"advance":false,"lesson":"..."}."""
}


def load(path):
    return json.loads(path.read_text(encoding='utf8'))


def inputs(mem):
    pool = {}
    lessons = {}
    for name,base in [('quant',mem),('candles',mem/'candles'),('discovery',mem/'discovery')]:
        for f in sorted(base.glob('????-??-??*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
            r = load(f)
            if r.get('complete') and r.get('engineer') and r.get('results'):
                pool[name] = r['engineer']
                lessons[name] = dict(date=r['date'],decision=r['decision'],review=r.get('evolution'),
                    performance=r['results']['full'].get('challenger_100000000'))
                break
    return pool,lessons


def invoke(api,role,state):
    task = TASKS[role]+' Use supplied data only. All historical results including H2 are exploratory. D may itself require B. No market orders.'
    reply = json.loads(api.ask(role,task,json.dumps(state,ensure_ascii=False)))
    if not isinstance(reply,dict):
        raise ValueError(role)
    return reply


def prepare(api):
    folder = api.MEM/'synthesis'
    folder.mkdir(parents=True,exist_ok=True)
    path = folder/(api.TODAY+'.json')
    state = load(path) if path.exists() else {}
    from snapshots import current
    state = current(api,path,state)
    if not state:
        pool,lessons = inputs(api.MEM)
        if len(pool)<3:
            raise RuntimeError('missing completed quantitative, candle or discovery input')
        past = [load(p) for p in sorted(folder.glob('????-??-??.json'))[-5:]]
        state = dict(date=api.TODAY,slot=api.SLOT.hour,model=api.MODEL,components=pool,lessons=lessons,
                     prior=[r.get('meta_learning') for r in past],snapshot=load(api.HERE/'out'/'summary.json'))
        api.save(path,state)
    for role in ('research_synthesis','ensemble_learning'):
        if role in state:
            continue
        reply = invoke(api,role,state)
        if role=='ensemble_learning':
            check_plan(reply)
        state[role] = reply
        api.save(path,state)
    return path,state


def check_plan(plan):
    weights = plan['weights']
    if (not isinstance(weights,list) or len(weights)!=4 or
            any(type(w) is not int or not 1<=w<=4 for w in weights) or
            type(plan['threshold']) is not int or not max(weights)<plan['threshold']<=sum(weights) or
            plan['primary'] not in ('weighted','stack','adaptive')):
        raise ValueError('invalid ensemble plan')


def replay(state,folder):
    import run,blend
    import pandas as pd
    root = run.HERE.parent
    codes = (root/'StockTicker.txt').read_text(encoding='utf-8-sig').split()
    frames = {c:pd.read_csv(root/'StockData'/(c+'.csv')) for c in codes}
    calendar = pd.Index(sorted(set().union(*(set(d.date) for d in frames.values()))))
    if calendar[-1]!=state['snapshot']['asof'] or sum(d.date.iloc[-1]==calendar[-1] for d in frames.values())<.95*len(codes):
        raise ValueError('inconsistent snapshot')
    rows = run.evaluate_market(frames,calendar,candidates={'synthesis_plan':blend.encode(state)})
    folder.mkdir(parents=True,exist_ok=True)
    done = rows.dropna(subset=['hit']).copy()
    union = done[done.method=='union']
    sample = done[done.method!='union']
    primary = state['ensemble_learning']['primary']
    rows[rows.date==calendar[-1]].to_csv(folder/'latest_research.csv',index=False)
    sample.to_csv(folder/'outcomes.csv.gz',index=False)
    def summarize(data,keys,name):
        t = run.stats(data,keys)
        t['stocks'] = data.groupby(keys).code.nunique()
        t.to_csv(folder/(name+'.csv'))
        return json.loads(t.to_json(orient='index'))
    full = summarize(sample,['method'],'full')
    late = summarize(sample[sample.date>=str(pd.Timestamp(calendar[-1]).date()-pd.Timedelta(days=180))],['method'],'later')
    regimes = summarize(sample,['method','trend'],'trends')
    patterns = summarize(union,['votes'],'disagreements')
    run.stats(sample,['code','method']).to_csv(folder/'stocks.csv')
    coverage = {method:int(union.accepted.str[i].eq('1').sum()) for i,method in enumerate(blend.METHODS)}
    intervals = block_intervals(sample,primary,folder)
    return dict(full=full,stress=late,regimes=regimes,patterns=patterns,opportunities=len(union),
                block_intervals=intervals,
                accepted_before_spacing=coverage,primary=primary,
                definitions='B,Q,C,D bit order. Pattern rows are all mature stock-date opportunities before spacing, overlapping and descriptive only. Each method has independent five-session spacing. Stress is last 180 calendar days. Up means stock above its close 20 sessions ago. Weighted votes implement the frozen plan only. Stacking is per-stock online logistic regression. Adaptive voting uses stock and trend-specific smoothed hit rates.')


def qualifies(state):
    import experiment, blend, run
    comparison = state['comparison']
    primary = state['ensemble_learning']['primary']
    checks = {}
    for period in ('full','stress'):
        table = comparison[period]
        if any(k not in table for k in (*blend.NAMES,*run.BASE_NAMES,primary)):
            return False
        pick = table[primary]
        if pick['precision']<=max(table[k]['precision'] for k in blend.NAMES):
            return False
        checks[period] = dict(table,**{experiment.KEY:pick})
    bounds = comparison.get('block_intervals',{})
    if not all(bounds.get(name,{}).get('low',0)>0 for name in blend.NAMES):
        return False
    return (experiment.passed(checks) and state['meta_learning']['nominate'] is True
            and state['reviewer']['approve'] is True and state['evolution']['advance'] is True)


def daily(api):
    import blend, inspect, run
    path,state = prepare(api)
    if state.get('complete'):
        return
    if 'comparison' not in state:
        state['comparison'] = replay(state,path.with_suffix(''))
        api.save(path,state)
    for role in ('contradiction_analysis','meta_learning','reviewer','evolution'):
        if role in state:
            continue
        context = dict(state)
        if role=='reviewer':
            context['code'] = inspect.getsource(blend)+inspect.getsource(run.evaluate_masks)
        reply = invoke(api,role,context)
        field = {'meta_learning':'nominate','reviewer':'approve','evolution':'advance'}.get(role)
        if field and type(reply.get(field)) is not bool:
            raise ValueError('missing boolean '+field)
        state[role] = reply
        api.save(path,state)
    if qualifies(state):
        from publish import submit
        submit(state['date'],blend.encode(state),state['slot'])
        state['decision'] = 'submitted for forward shadow evaluation'
    else:
        state['decision'] = 'reject'
    state['complete'] = True
    api.save(path,state)
    print('synthesis',state['decision'])


def block_intervals(sample,primary,folder):
    """Paired resampling of five consecutive signal dates, retaining all tickers."""
    import numpy as np
    import pandas as pd
    import blend
    names = [primary,*blend.NAMES]
    days = sorted(sample.date.unique())
    if len(days)<5:
        return {}
    rng = np.random.default_rng(351)
    starts = rng.integers(0,len(days),size=(2000,(len(days)+4)//5))
    idx = ((starts[:,:,None]+np.arange(5))%len(days)).reshape(2000,-1)[:,:len(days)]
    ratios = {}
    for name in names:
        agg = sample[sample.method==name].groupby('date').hit.agg(['sum','size']).reindex(days,fill_value=0)
        totals = agg.to_numpy()[idx].sum(axis=1)
        ratios[name] = totals[:,0]/np.where(totals[:,1]>0,totals[:,1],np.nan)
    result = {}
    for name in blend.NAMES:
        delta = ratios[primary]-ratios[name]
        if np.isfinite(delta).all():
            lo,hi = np.quantile(delta,[.025,.975])
            result[name] = dict(low=float(lo),high=float(hi))
    pd.DataFrame.from_dict(result,orient='index').to_csv(folder/'precision_deltas.csv',index_label='control')
    return result
