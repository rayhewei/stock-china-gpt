"""Daily research discovery with durable checkpoints and independent vetoes."""
import json
import re


GRAMMAR = """Design high-is-good single-stock numerical time series from raw open, high, low, close, volume.
Use only + - * /, unary minus, positive constants up to 250 and calls abs(x), lag(x,n), mean(x,n),
std(x,n), highest(x,n), lowest(x,n), rank(x,n), corr(x,y,n). n is a literal integer 2..120 or 1 for lag.
rank gives trailing percentile. Every expression needs a rolling operation. Max 220 characters,
12 calls, no assignments, other names, comparisons, or code. Division by zero produces missing."""
TASKS = {
'gap_analyst': """Act as Knowledge Gap Analyst. Consider your assigned management specialty. Examine failures and past experiments. Identify a genuinely untested mechanism beyond candle patterns and existing static indicators. On monthly reviews also audit structural limitations. Return JSON only {"gap":"...","falsification":"...","missing_data":"..."}.""",
'research_explorer': """Act as Research Explorer. Use public web search for original research addressing the gap. Never search private data. Invent a new category with a causal OHLCV hypothesis testable locally. Propose another unconstrained idea requiring new data or tools for the backlog. Return JSON only {"category":"short_lower_snake_case","hypothesis":"...","source":"public URL or unverified","limits":"...","backlog":"..."}.""",
'feature_engineer': """Act as Feature Engineer. Write three distinct executable time-series expressions for the proposed category, including one ablation. Preserve direction. Ignore the word limit for code. Return JSON only {"expressions":["...","...","..."],"explanation":"..."}.""",
'research_architect': """Act as Research Architect. Before seeing outcomes, audit novelty, feasibility and alignment with the proposal. Choose scope breakout for training top quintile within frozen breakouts or standalone for ordinary fitted cutoffs. First expression is primary. Choose one common stress period (recent=90 days, early=H1 2026, late=H2 2026). Reject duplicate categories or invalid proxies. Return JSON only {"admit":true or false,"scope":"standalone" or "breakout","stress":"recent","reason":"...","next":"..."}.""",
'reviewer': """Independently audit exploratory evidence, causal code, overlap, controls, multiple testing, and whether the best expression supports the stated mechanism. Return JSON only {"approve":false,"reason":"..."} with approval true only for credible forward testing.""",
'evolution': """Assess the reviewed evidence. Decide whether to register this category for prospective testing. Never bypass rejection. Return JSON only {"advance":false,"lesson":"..."} with advance true only if justified."""
}


def read(path):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else {}


def prepare(api,folder):
    folder.mkdir(parents=True,exist_ok=True)
    path = folder/(api.TODAY+'.json')
    state = read(path)
    from snapshots import current
    state = current(api,path,state)
    if not state:
        past = [read(f) for f in sorted(folder.glob('????-??-??.json'))]
        latest = {}
        for label,base in [('quant',api.MEM),('candles',api.MEM/'candles')]:
            files = sorted(base.glob('*.json'),key=lambda p:p.stat().st_mtime)
            if files:
                previous = read(files[-1])
                latest[label] = [previous.get('engineer'),previous.get('evolution')]
        state = dict(management=api.assignment(),date=api.TODAY,model=api.MODEL,slot=api.SLOT.hour,latest=latest,
                     monthly_audit=not any(r['date'][:7]==api.TODAY[:7] for r in past),
                     categories=sorted({r.get('research_explorer',{}).get('category','') for r in past})[-100:],
                     prior=[(r.get('research_explorer',{}).get('category'),r.get('decision'),r.get('evolution')) for r in past[-12:]],
                     metrics={k:(api.HERE/'out'/k).read_text() for k in ('summary.json','failures.csv','rolling_methods.csv')})
        api.save(path,state)
    if state.get('complete'):
        return path,state
    for role in ('gap_analyst','research_explorer','feature_engineer','research_architect'):
        if role in state:
            continue
        evidence = dict(state)
        if role=='research_explorer':
            evidence['unexplored'] = read(folder/'catalog.json').get('backlog',[])[-10:]
        answer = json.loads(api.ask(role,GRAMMAR+' '+TASKS[role],json.dumps(evidence)))
        if not isinstance(answer,dict):
            raise ValueError(role)
        if role=='research_explorer' and not re.fullmatch('[a-z][a-z0-9_]{2,60}',answer.get('category','')):
            raise ValueError('category identifier')
        if role=='research_architect' and (answer.get('scope') not in ('standalone','breakout') or type(answer.get('admit')) is not bool or answer.get('stress') not in ('recent','early','late')):
            raise ValueError('invalid preregistration')
        if role=='feature_engineer' and not isinstance(answer.get('expressions'),list):
            raise ValueError('missing expressions')
        state[role] = answer
        api.save(path,state)
    return path,state


def sources_for(state,history):
    from features import fingerprint
    plan = state['research_architect']
    category = state['research_explorer']['category']
    prior = {fingerprint(s) for old in history for s in old.get('sources',[])}
    sources = []
    scope = 'breakout|' if plan.get('scope')=='breakout' else ''
    expressions = state['feature_engineer']['expressions']
    if not isinstance(expressions,list) or not 1<=len(expressions)<=3:
        raise ValueError('expected one to three expressions')
    for expr in expressions:
        if not isinstance(expr,str) or '|' in expr:
            raise ValueError('invalid score')
        source = f'discover:{category}:{scope}{expr.strip()}'
        key = fingerprint(source)
        if key in prior:
            raise ValueError('duplicate expression')
        prior.add(key)
        sources.append(source)
    return sources


def discover(api):
    folder = api.MEM/'discovery'
    path,state = prepare(api,folder)
    if state.get('complete'):
        return
    plan = state['research_architect']
    history = [read(f) for f in folder.glob('????-??-??.json') if f!=path]
    if any(old.get('research_explorer',{}).get('category')==state['research_explorer']['category']
           and old.get('sources') for old in history):
        state['decision'] = 'deferred: category already explored'
    elif not plan['admit']:
        state['decision'] = 'deferred by architect'
    elif 'sources' not in state:
        try:
            state['sources'] = sources_for(state,history)
        except (ValueError,SyntaxError,TypeError,KeyError) as error:
            state['decision'] = 'deferred: '+str(error)[:120]
        api.save(path,state)
    if 'decision' not in state:
        from experiment import measure_many, decide, KEY
        if 'results' not in state:
            results = measure_many(state['sources'],plan['stress'])
            if results[0]['asof']!=json.loads(state['metrics']['summary.json'])['asof']:
                raise ValueError('market snapshot changed during discovery')
            state.update(engineer=state['sources'][0],results=results[0],
                         trials=[dict(source=s,full=r['full'].get(KEY),stress=r['stress'].get(KEY))
                                 for s,r in zip(state['sources'],results)])
            api.save(path,state)
        import inspect, features, models, run
        for role,field in [('reviewer','approve'),('evolution','advance')]:
            if role in state:
                continue
            context = dict(state)
            if role=='reviewer':
                context['code'] = inspect.getsource(features)+inspect.getsource(models)+inspect.getsource(run.evaluate)
            answer = json.loads(api.ask(role, TASKS[role]+' Only expression one can advance. Historical data is exploratory. price_hits refers to signal close, wins to next open. Locked entries are counted as misses. ',json.dumps(context)))
            if type(answer.get(field)) is not bool:
                raise ValueError('bad discovery verdict')
            state[role] = answer
            api.save(path,state)
        state['decision'] = decide(state)
    state['complete'] = True
    api.save(path,state)
    print('discovery',state['decision'])


def daily(api):
    """One discovery per local date. Aggregate historical trials without mutating them."""
    try:
        discover(api)
    finally:
        folder = api.MEM/'discovery'
        records = [read(p) for p in sorted(folder.glob('????-??-??.json'))]
        catalog = dict(experiments=[],backlog=[])
        for r in records:
            idea = r.get('research_explorer',{})
            if idea.get('backlog'):
                catalog['backlog'].append(dict(date=r['date'],idea=idea['backlog']))
            catalog['experiments'].append(dict(date=r['date'],category=idea.get('category'),
                decision=r.get('decision','incomplete'),hypothesis=idea.get('hypothesis'),
                primary=r.get('engineer'),lesson=r.get('evolution',{}).get('lesson')))
        api.save(folder/'catalog.json',catalog)
