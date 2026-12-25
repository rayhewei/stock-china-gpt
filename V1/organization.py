"""V1 organization. Individual journals and formal research decisions are stored separately."""
import datetime as dt
import hashlib
import json
import re

# The scheduler only needs the CPU worker's public action vocabulary.
ML_FAMILIES = ('logistic','xgboost','lightgbm','catboost','temporal')
ML_ROLES = {
    'ml_director': ML_FAMILIES,
    'xgboost_researcher': ('xgboost',),
    'lightgbm_researcher': ('lightgbm',),
    'catboost_researcher': ('catboost',),
    'time_series_researcher': ('temporal',),
    'automl_researcher': ML_FAMILIES,
    'ticker_model_selector': ML_FAMILIES,
    'probability_calibrator': ML_FAMILIES,
}
ML_TASKS = {
    'ml_director':'Prioritize one under-tested ticker and horizon. Specify a falsifiable CPU trial and follow up on previous requests.',
    'xgboost_researcher':'Test whether XGBoost improves on the same ticker’s simpler baseline across chronological splits. Check depth sensitivity.',
    'lightgbm_researcher':'Test whether LightGBM preserves precision on a later period for this ticker. Flag sparse leaves and coverage loss.',
    'catboost_researcher':'Test CatBoost against a simpler control for one ticker. Investigate sensitivity to model complexity and rare positives.',
    'time_series_researcher':'Test if the temporal model adds useful lag information on one ticker. Check label maturity and the chronological split.',
    'automl_researcher':'Choose the next bounded family and variant for one ticker. Track repeated trials and challenge selection bias on unseen outcomes.',
    'ticker_model_selector':'Compare methods separately on one ticker and horizon. Check matched dates, sample size and uncertainty. Never pool methods.',
    'probability_calibrator':'Assess whether forecast probabilities match outcomes for the same ticker, method and horizon. Flag missing calibration evidence and abstain on insufficient history.',
}

TEAMS = {
    'management':'chief_supervisor organization_architect operations_manager performance_auditor resource_manager',
    'five':'director market quant engineer',
    'ten':'ten_director ten_quant ten_engineer ten_evaluator',
    'alternative':'capital_flow fundamentals sector_network news_events microstructure',
    'vision':'chart_designer visual_pattern_analyst cnn_researcher vision_transformer_researcher multimodal_researcher vision_auditor',
    'ticker_ml':' '.join(ML_ROLES),
    'discovery':'gap_analyst research_explorer feature_engineer research_architect',
    'synthesis':'research_synthesis ensemble_learning contradiction_analysis meta_learning',
    'failure':'failure_analyst regime_analyst experiment',
    'validation':'reviewer leakage_auditor execution_auditor evolution forward_auditor'
}
TRACKS = {k:TEAMS[k] for k in ('alternative','failure','ten','validation')}
TASKS = {
    **ML_TASKS,
    'capital_flow':'Identify a test for institutional net inflows. Distinguish actual transactions from volume proxies. Flag absent feeds.',
    'fundamentals':'Assess earnings growth, ROE and reporting lag. Specify a causal test and the minimum disclosure history needed.',
    'sector_network':'Compare industry and correlated peers. Propose a sector divergence test with coverage requirements.',
    'news_events':'Review observed announcements and missing news. Specify timestamp, event window and an event-driven test. Never invent headlines.',
    'microstructure':'Examine locked next-open entries and missing bars. Propose a liquidity filter knowable at signal time.',
    'failure_analyst':'Compare failure counts by target. State a falsifiable remedy and which losses it can prevent.',
    'regime_analyst':'Find concentration by market regime. Quantify the coverage cost of a specific exclusion.',
    'experiment':'Predeclare a stress slice before the ten-day test. Return only JSON {"stress":"early","rationale":"reason"}. Allowed early (Jan-Jun 2026), late (Jul-Dec 2026), recent (trailing 90 calendar days).',
    'ten_director':'Own the ten-session target. Propose one novel selective breakout hypothesis based on failures and alternative-data gaps.',
    'ten_quant':'Translate the director hypothesis into an interaction among the allowed filters. Name a falsifier and confound.',
    'ten_engineer':'Implement the test. Return ONLY JSON {"filters":["peer_strength","relative_strength"]} with 2 to 4 distinct allowed filters to AND. Avoid previous combinations. No code.',
    'ten_evaluator':'Compare the intersection against breakout and each ablation, stress performance, coverage and uncertainty. Recommend only research or rejection.'
}
AUDITS = {
    'reviewer':'Statistical audit. Check counts, dates, precision, Wilson lower bounds and matched controls.',
    'leakage_auditor':'Data leakage audit. Check as-of availability, training split, target maturity, point-in-time membership and future fields.',
    'execution_auditor':'Execution audit. Check next open, locked entries as misses, tradable highs from session two, strict thresholds and non-overlap.',
    'evolution':'Overfitting audit. Check all trials, reused 2026, stress performance, multiplicity and selection bias.',
    'forward_auditor':'Forward validation audit. Require frozen predictions for the exact candidate with sufficient settled unseen outcomes. Never count retrospective calls.'
}
FILTERS = ('peer_strength','relative_strength','expansion','selective','industry','fundamental',
           'confirmed','strong_breadth','weak_breadth','nonstress','top_decile','high_peer')


def read(p):
    return json.loads(p.read_text(encoding='utf8')) if p.exists() else {}


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,allow_nan=False).encode()).hexdigest()


def rules(role,base):
    if role in TEAMS['ten'].split():
        return base.replace('>10% over entry\non sessions 2-5','>15% over entry on sessions 2-10')
    if role in ML_ROLES or role in ('capital_flow','fundamentals','sector_network','news_events','microstructure',
                'failure_analyst','regime_analyst','leakage_auditor','execution_auditor','forward_auditor'):
        return dual(base)
    return base


def dual(base):
    return base.replace('>10% over entry\non sessions 2-5',
        '>10% on sessions 2-5 or separately >15% on sessions 2-10 over entry')


def snapshot(root):
    close = read(root/'summary.json')
    day = close['asof']
    for h,meta in [(5,close),(10,read(root/'10d15'/'summary.json'))]:
        if (meta.get('asof')!=day or meta.get('horizon')!=h or meta.get('total')!=close['total']
                or not meta['total'] or meta['coverage']<.95*meta['total']):
            raise RuntimeError('Mismatched or incomplete horizon results')
    if read(root/'context'/'summary.json').get('asof')!=day:
        raise RuntimeError('Regime study is stale')
    return day


def feed(path,day):
    """Optional ticker-day values. A late observation cannot enter an earlier close."""
    import pandas as pd
    if not path.exists():
        return dict(available=False)
    rows = pd.read_csv(path)
    for col in ('published_at','observed_at'):
        if not rows[col].astype(str).str.contains(r'(?:Z|[+-]\d\d:\d\d)$').all():
            raise ValueError('Timezone required')
        rows[col] = pd.to_datetime(rows[col],utc=True,errors='raise')
    cutoff = pd.Timestamp(day+'T15:00:00+08:00')
    rows = rows[(rows.published_at<=rows.observed_at)&(rows.observed_at<=cutoff)&
                (rows.published_at>cutoff-pd.Timedelta(days=7))]
    value = pd.to_numeric(rows.value,errors='raise')
    return dict(available=bool(len(rows)),stocks=int(rows.code.nunique()),positive=int((value>0).sum()),
                negative=int((value<0).sum()),records=len(rows))


def ticker_evidence(root,day,horizon):
    """Expose only the requested close and target. Never substitute pooled precision."""
    dest = root if horizon==5 else root/'10d15'
    meta = read(dest/'summary.json')
    if (not day or meta.get('asof')!=day or meta.get('horizon')!=horizon
            or 'historical_examples' not in meta or not meta.get('total')
            or meta.get('coverage',0)<.95*meta['total']):
        return {}
    data = {k:meta[k] for k in ('asof','horizon','alerts','alert_pairs','corroborated','historical_examples')}
    fwd = read(root/'forward'/'summary.json')
    if fwd.get('asof')==day:
        data['prospective'] = fwd.get('tickers',{}).get(str(horizon),{})
    return data


def valid_ml_trial(role,action):
    return (role in ML_ROLES and isinstance(action,dict)
            and set(action)=={'tool','horizon','code','family','variant'}
            and action['tool']=='ml_trial' and action['family'] in ML_ROLES[role]
            and type(action['horizon']) is int and action['horizon'] in (5,10)
            and type(action['variant']) is int and action['variant'] in (0,1)
            and isinstance(action['code'],str)
            and re.fullmatch(r'(?:SH|SZ|BJ)[0-9]{6}',action['code']) is not None)


def ml_evidence(root,day,horizon):
    """Read only the current per-target CPU worker brief, without training a model."""
    import ticker_ml
    data = ticker_ml.brief(root,day,horizon)
    if (not day or not isinstance(data,dict) or data.get('asof')!=day
            or data.get('horizon')!=horizon or not isinstance(data.get('codes'),list)):
        return {}
    return data


def evidence(api,day):
    root = api.HERE/'out'
    ctx = read(root/'context'/'summary.json')
    result = dict(asof=day,regime=ctx['regime'],sector_coverage=ctx['sector_coverage'],
                  allowed=FILTERS,definitions='strong_breadth >=55%, weak_breadth <40%, nonstress excludes stress, top_decile strength >=.9, high_peer peer_excess >=.03. Missing data means abstain.',
                  feeds={k:feed(api.ROOT/'StockData'/'alternative'/(k+'.csv'),day)
                         for k in ('capital_flow','news_events')})
    for h,label,dest in [(5,'5d10',root),(10,'10d15',root/'10d15')]:
        result[str(h)] = dict(tickers=ticker_evidence(root,day,h),
            failures=(dest/'failures.csv').read_text()[:1400],
            regimes=(root/'context'/label/'regimes.csv').read_text(),policies=ctx[label],
            methods=(dest/'rolling_methods.csv').read_text()[:1400])
    fwd = read(root/'forward'/'summary.json')
    result['forward'] = fwd if fwd.get('asof')==day else {}
    for h in (5,10):
        incumbent = read(root/'vision'/f'incumbent_{h}.json')
        if incumbent.get('asof')==day:
            result[str(h)]['vision_vs_incumbent'] = incumbent
    return result


def choose(value):
    items = value.get('filters')
    if not isinstance(items,list) or not 2<=len(items)<=4 or any(i not in FILTERS for i in items) or len(set(items))!=len(items):
        raise ValueError('Invalid ten-day filter plan')
    return sorted(items)


def masks(d,filters):
    extras = dict(strong_breadth=d.breadth.ge(.55),weak_breadth=d.breadth.lt(.40),
                  nonstress=d.regime.isin(['mixed','contraction','expansion']),
                  top_decile=d.strength.ge(.90),high_peer=d.peer_excess.ge(.03))
    result = d.breakout.eq(True)
    for k in filters:
        result = result & (extras[k] if k in extras else d[k].eq(True))
    return result


def replay(root,day,filters,stress,horizon=10):
    import pandas as pd
    from run import stats
    folder = {5:'5d10',10:'10d15'}[horizon]
    rows = pd.read_csv(root/'context'/folder/'decisions.csv',low_memory=False)
    disclosed = rows.observed.notna()
    if ((rows.date>day).any() or (rows.loc[disclosed,'observed']>rows.loc[disclosed,'date']).any()
            or (rows.loc[disclosed,'NOTICE_DATE'].astype(str).str[:10]>rows.loc[disclosed,'date']).any()):
        raise ValueError('Future observations')
    current = rows[rows.date==day]
    d = rows[rows.hit.notna() & rows.end.le(day) & rows.date.ge('2026-01-01')].copy()
    stress_mask = dict(early=d.date.le('2026-06-30'),late=d.date.between('2026-07-01','2026-12-31'),
                       recent=d.date.ge(str(pd.Timestamp(day).date()-dt.timedelta(days=90))))[stress]
    def metric(frame):
        if frame.empty:
            return dict(n=0,dates=0,wins=0,precision=None,lower95=None)
        return json.loads(stats(frame,['method']).to_json(orient='records'))[0]
    trials = {}
    for subset in [[],*[[i] for i in filters],*[filters[:i]+filters[i+1:] for i in range(len(filters))],filters]:
        key = '+'.join(subset) or 'breakout'
        mask = masks(d,subset)
        trials[key] = dict(full=metric(d[mask]),stress=metric(d[mask & stress_mask]),
                           coverage=float(mask.mean()) if len(d) else 0)
    return dict(asof=day,horizon=horizon,stress_period=stress,primary='+'.join(filters),trials=trials,
                latest=int(masks(current,filters).sum()),exploratory=True)


def response(api,role,task,context):
    text = api.ask(role,task,json.dumps(context,ensure_ascii=False))
    if role in ('experiment','ten_engineer'):
        value = json.loads(text)
        if role=='experiment':
            if value.get('stress') not in ('early','late','recent'):
                raise ValueError('Invalid stress period')
            return value
        filters = choose(value)
        if any(old and old.get('filters')==filters for old in context.get('past',[])):
            raise ValueError('Duplicate ten-session experiment')
        return dict(filters=filters)
    return text


def vote(api,role,context):
    prompt = AUDITS[role]+' Independent veto. Only approve promotion with adequate prospective evidence for the exact candidate. Return JSON only {"approve":false,"reason":"specific evidence"}.'
    answer = json.loads(api.ask(role,prompt,json.dumps(context,ensure_ascii=False)))
    if type(answer.get('approve')) is not bool or not isinstance(answer.get('reason'),str) or not answer['reason'].strip():
        raise ValueError('Invalid independent verdict')
    return dict(approve=answer['approve'],reason=answer['reason'][:1000])


def notes(mem,day):
    result = {}
    for track in TRACKS:
        r = read(mem/track/(day+'.json'))
        if r.get('complete'):
            result[track] = (dict(decision=r['decision']) if track=='validation'
                             else {k:r[k] for k in TRACKS[track].split()})
    return result


def daily(api,only=None):
    root = api.HERE/'out'
    day = snapshot(root)
    selected = TRACKS if only is None else {only:TRACKS[only]}
    if all(read(api.MEM/k/(day+'.json')).get('complete') for k in selected):
        return
    common = evidence(api,day)
    if 'allowed' in common:
        from research_policy import readiness
        visible = readiness(api.HERE,day)
        common['readiness'] = visible
        common['allowed'] = [k for k in common['allowed'] if visible['horizons']['10']['filters'].get(k)]
    previous = sorted((api.MEM/'ten').glob('????-??-??.json'))
    common['past'] = [read(p).get('ten_engineer') for p in previous[-12:] if p.stem<day]
    errors = []
    for track,roles in selected.items():
        path = api.MEM/track/(day+'.json')
        path.parent.mkdir(parents=True,exist_ok=True)
        state = read(path) or dict(date=day,model=api.MODEL,track=track)
        if state.get('complete'):
            continue
        for role in roles.split():
            if role in state:
                continue
            try:
                ctx = dict(common)
                if track=='validation':
                    ten = read(api.MEM/'ten'/(day+'.json'))
                    if 'results' not in ten:
                        raise RuntimeError('Waiting for ten-session trial')
                    ctx['ten_trial'] = ten['results']
                    ctx['scope'] = 'Review this close and trial only. No promotion certificate.'
                    state[role] = vote(api,role,ctx)
                else:
                    if track=='ten':
                        parent = notes(api.MEM,day)
                        if 'failure' not in parent:
                            raise RuntimeError('Waiting for stress plan')
                        ctx['teams'] = parent
                        if role=='ten_evaluator' and 'results' not in state:
                            state['results'] = replay(root,day,state['ten_engineer']['filters'],parent['failure']['experiment']['stress'])
                            api.save(path,state)
                    ctx['work'] = state
                    answer = response(api,role,TASKS[role],ctx)
                    if role=='ten_engineer':
                        from research_policy import filter_check
                        gate = filter_check(api.HERE,day,10,answer['filters'])
                        if not gate['allowed']:
                            raise ValueError('No joint point-in-time coverage for ten-session proposal')
                        state['eligibility'] = gate
                    state[role] = answer
                api.save(path,state)
            except Exception as exc:
                errors.append((role,str(exc)[-250:]))
                if 'usage limit' in str(exc):
                    raise
                if track=='ten':
                    break
        if all(k in state for k in roles.split()):
            state.update(complete=True,decision='research_only')
            if track=='validation' and not all(state[k]['approve'] for k in roles.split()):
                state['decision'] = 'veto'
        api.save(path,state)
    if errors:
        raise RuntimeError(str(errors))
