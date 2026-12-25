"""Bounded allocation and operational diagnostics for V1. No prediction authority."""
import datetime as dt
import json
import sqlite3
from contextlib import closing

import dispatch
import organization as org


def read(path):
    try:
        obj = json.loads(path.read_text(encoding='utf8'))
        return obj if isinstance(obj,dict) else {}
    except (OSError,ValueError):
        return {}


def assignment(root,day,role):
    data = read(root/'state'/'supervisor'/'oversight.json')
    if data.get('asof')!=day:
        return {}
    item = data.get('assignments',{}).get(role,{})
    if role in OWNERS.values():
        plan = read(root/'state'/'supervisor'/'plan.json')
        if plan.get('coordination',{}).get('asof')==day and plan.get('test') and role in plan.get('leads',[]):
            item = dict(item,chief_test=plan['test'],horizon=5 if role=='director' else 10)
    return item


def prioritize(root,day,priority):
    data = read(root/'state'/'supervisor'/'oversight.json')
    if data.get('asof')!=day:
        return priority
    order = data.get('priority',[])
    return list(dict.fromkeys([r for r in order if r in priority]+list(priority)))


OWNERS = {5:'director',10:'ten_director'}
EXPERTS = {'lightgbm':'lightgbm_researcher','xgboost':'xgboost_researcher',
           'catboost':'catboost_researcher','temporal':'time_series_researcher',
           'logistic':'probability_calibrator'}


def _age(stamp,now):
    try:
        return (now-dt.datetime.fromisoformat(stamp)).total_seconds()
    except (ValueError,TypeError):
        return None


def worker_health(root,now,ready=False,previous=None):
    """Request bounded restarts of an idle task. Never kill a running or paused study."""
    from ticker_ml import state,universe
    previous = previous or {}
    day = read(root/'out'/'summary.json').get('asof')
    folder = state(root)
    attempts = previous.get('attempts',0) if previous.get('date')==now.date().isoformat() else 0
    last = previous.get('last_restart')
    report = dict(date=now.date().isoformat(),asof=day,attempts=attempts,last_restart=last,
                  updated=now.isoformat(),restart=False,ready=ready)
    if not folder.is_dir():
        return dict(report,state='uninstalled')
    if (folder/'PAUSE').exists():
        return dict(report,state='paused')
    if not universe(root,day) or day>(now-dt.timedelta(hours=15,minutes=15)).date().isoformat():
        return dict(report,state='waiting_for_close')
    batch = read(folder/'last_batch.json')
    summary = read(root/'out'/'ticker_ml'/'summary.json')
    age = _age(batch.get('updated'),now)
    report.update(stage=batch.get('stage'),last_update=batch.get('updated'))
    if not batch or age is None or age < -60:
        state = 'invalid_heartbeat'
    elif batch.get('state')=='error':
        state = 'error'
    elif batch.get('state')=='running':
        state = 'overdue' if age>15*60 else 'running'
    elif batch.get('asof')!=day or summary.get('asof')!=day:
        state = 'awaiting_update' if age<20*60 else 'stale_close'
    elif batch.get('state')=='complete' and all(
            summary.get('horizons',{}).get(h,{}).get('processed')==summary.get('total')
            for h in ('5','10')) and summary.get('total'):
        state = 'finished'
    elif age>25*60:
        state = 'overdue'
    else:
        state = batch.get('state','invalid_heartbeat')
    report['state'] = state
    if (ready and state in ('invalid_heartbeat','error','overdue','stale_close')
            and attempts<2 and (_age(last,now) is None or _age(last,now)>=1800)):
        report.update(attempts=attempts+1,last_restart=now.isoformat(),restart=True)
    return report


def journal(root,day,now):
    """Count real charged calls by Shanghai date and role turns by market close."""
    import brain_memory as memory
    from collaboration import board
    roles = set(board.ROLES)
    used = 0
    done = set()
    path = memory.home(root)/'research.db'
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            used = db.execute('SELECT COUNT(*) FROM calls WHERE day=? AND stamp<=?',
                              (now.date().isoformat(),now.timestamp())).fetchone()[0]
            done = {name for name, in db.execute('SELECT role FROM sessions WHERE asof=? AND reflection IS NOT NULL',
                                                 (day,)) if name in roles}
    limit = memory.DAILY_LIMIT
    reviews = memory.review_queue(root,day)
    remaining = max(0,limit-used)
    return dict(roles=len(roles),served=len(done),waiting=sorted(roles-done),used=used,limit=limit,
                date=now.date().isoformat(),remaining=remaining,
                typical_rotation=2*len(roles),new_turns=max(0,remaining-reviews['reserved'])//2,
                reviews=reviews)


def _panels(root,day):
    """Reconcile all requests directly, even if the displayed summary has rotated."""
    import ticker_ml
    folder = ticker_ml.state(root)
    if (folder/'PAUSE').exists():
        return dict(state='paused',targets={})
    codes = set(ticker_ml.universe(root,day))
    path = folder/'research.sqlite'
    if not codes or not path.is_file():
        return dict(state='unavailable',targets={})
    data = {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        for h in OWNERS:
            requests = []
            for row in db.execute('SELECT q.*,r.result'+ticker_ml.JOIN+'ORDER BY q.rowid DESC',(day,h)):
                if row['code'] not in codes:
                    continue
                receipt = ticker_ml.receipt(row)
                trial = receipt.get('trial',{})
                requests.append(dict(code=row['code'],role=row['role'],family=row['family'],
                    variant=row['variant'],state=receipt['state'],validation=trial.get('validation')))
            processed,failures = db.execute("""SELECT COUNT(*),COALESCE(SUM(status='error'),0)
                FROM runs WHERE day=? AND h=?""",(day,h)).fetchone()
            data[str(h)] = dict(processed=processed,total=len(codes),failed=failures,
                pending=sum(r['state']=='queued' for r in requests),
                completed=sum(r['state']=='completed' for r in requests),
                requested=len(requests),requests=requests)
    return dict(state='verified',targets=data)


def _issues(portfolio,audit,workflows,budget,panels,health):
    issues = []
    def add(key,owner,action,**details):
        issues.append(dict(key=key,owner=owner,action=action,**details))
    if budget.get('typical_rotation',0)>budget.get('limit',0):
        add('capacity','resource_manager','Protect required reviews and rotate unserved researchers first.',
            shortfall=budget['typical_rotation']-budget['limit'])
    reviews = budget.get('reviews',{})
    if reviews.get('miss_calls'):
        add('settled_misses','failure_analyst','Complete diagnosis and horizon-director lessons before new studies.',
            calls=reviews['miss_calls'])
    if reviews.get('ready'):
        add('unreviewed_results','ml_director','Resume the registered test and record a decision on its measured result.',
            count=reviews['ready'])
    if 'error' in budget or not reviews.get('available',True):
        add('journal_unavailable','operations_manager','Check the call and review ledgers before dispatch.')
    if health.get('state') in ('overdue','invalid_heartbeat','error','stale_close'):
        add('ml_worker','operations_manager','Check recovery attempts and reconcile the last successful batch.',
            status=health['state'])
    if panels['state']=='unavailable':
        add('ml_unverified','operations_manager','Reconcile the close and the worker database before using results.')
    for h,stats in panels['targets'].items():
        if stats['failed']:
            add('failed_panels_'+h,'ml_director','Inspect failed CPU panels separately from predictive misses.',
                count=stats['failed'])
    for name,counts in audit.get('decisions',{}).items():
        unfinished = counts.get('incomplete',0)
        if unfinished>=2:
            add('incomplete_'+name,'operations_manager','Recover missing steps from checkpoints and verify completion.',
                track=name,count=unfinished)
    for h,item in portfolio.get('readiness',{}).get('horizons',{}).items():
        if not item.get('ready'):
            continue
        for field,owner in [('industry','sector_network'),('fundamental','fundamentals')]:
            if item.get('filters',{}).get(field)==0:
                add(field+'_'+str(h),owner,'Obtain dated inputs and recheck eligibility before dependent tests.',
                    horizon=int(h),eligible=0)
    backlog = [r for r in workflows.get('engineering',[]) if r.get('state') in
               ('needs implementation','manual review','reverted','awaiting evidence')]
    if backlog:
        add('engineering','organization_architect','Test supported requests in isolation and route unsupported work for review.',
            visible=len(backlog))
    if portfolio.get('assignments',{}).get('counts',{}).get('overdue'):
        add('overdue_handoffs','operations_manager','Resolve overdue assignments with measured evidence.')
    return issues


def _organize(root,day,panels,budget,issues):
    """One accountable horizon director per ticker case, with evidence-specific support."""
    from collaboration import board
    import ticker_ml
    codes = set(ticker_ml.universe(root,day))
    cases = {}
    def take(code,h,family,reason,variant=None,requester=None):
        if code not in codes or h not in OWNERS or not isinstance(family,str):
            return
        case = cases.setdefault((code,h),dict(code=code,horizon=h,owner=OWNERS[h],specialists=[],methods=[]))
        record = dict(method=family,reason=reason,variant=variant)
        if record not in case['methods']:
            case['methods'].append(record)
        for role in (requester,EXPERTS.get(family,'ticker_model_selector')):
            if role in org.ML_ROLES and role not in case['specialists']:
                case['specialists'].append(role)
    for r in budget.get('reviews',{}).get('items',[]):
        if r.get('asof')==day and r.get('state') in ('ready','completed'):
            take(r['code'],r['horizon'],r['family'],'review',r['variant'],r['role'])
    previous = read(root/'state'/'supervisor'/'oversight.json')
    for h in OWNERS:
        for r in panels['targets'].get(str(h),{}).get('requests',[]):
            take(r['code'],h,r['family'],r['state'],r['variant'],r['role'])
        for r in org.ticker_evidence(root/'out',day,h).get('historical_examples',[]):
            take(r.get('code'),h,r.get('method'),'historical_screen')
        if panels['state']=='verified':
            data = org.ml_evidence(root,day,h)
            for r in data.get('screened_examples',[]):
                take(r['code'],h,r['family'],'exploratory_screen',r['variant'])
            # Rotate new assignments only on a new close. Repeated scans should not
            # change a researcher's instructions half-way through a plan.
            if previous.get('asof')==day and not any(target==h for _,target in cases):
                for old in previous.get('cases',[]):
                    if old.get('horizon')==h:
                        for m in old.get('methods',[]):
                            if m['reason']=='validation_check':
                                take(old['code'],h,m['method'],'validation_check',m['variant'])
            if not any(target==h for _,target in cases):
                for r in data.get('examples',[])[:1]:
                    take(r['code'],h,r['family'],'validation_check',r['variant'])
    assignments = {}
    for case in cases.values():
        for role in [case['owner'],*case['specialists']]:
            entry = assignments.setdefault(role,dict(cases=[],actions=[]))
            if len(entry['cases'])<3:
                entry['cases'].append(case)
    for issue in issues:
        name = issue['owner']
        if name in board.ROLES and name not in board.PRIVATE:
            assignments.setdefault(name,dict(cases=[],actions=[]))['actions'].append(issue)
    return list(cases.values()),assignments


def refresh(root,now,portfolio,audit,workflows):
    """Persist a short operational record. Never modify predictions, registrations or thresholds."""
    import ticker_ml
    home = root/'state'/'supervisor'
    day = org.snapshot(root/'out')
    if day>now.date().isoformat() or not ticker_ml.universe(root,day):
        raise ValueError('Invalid research close')
    if portfolio.get('asof')!=day:
        portfolio = {}
    try:
        budget = journal(root,day,now)
    except (sqlite3.Error,OSError,ValueError,KeyError) as exc:
        budget = dict(error=type(exc).__name__)
    try:
        panels = _panels(root,day)
    except (sqlite3.Error,OSError,ValueError,KeyError):
        panels = dict(state='unavailable',targets={})
    health = worker_health(root,now)
    engineering = read(home/'engineering'/'summary.json')
    if engineering.get('asof')==day:
        workflows = dict(workflows,engineering=engineering.get('tickets',[]))
    issues = _issues(portfolio,audit,workflows,budget,panels,health)
    cases,assignments = _organize(root,day,panels,budget,issues)
    # Preserve both the fair age order and accountability for already accepted handoffs.
    priority = [r['role'] for r in portfolio.get('roster',[]) if r.get('accepted',0)>r.get('completed',0)]
    priority.extend(r['owner'] for r in cases)
    priority.extend(r for case in cases for r in case['specialists'])
    priority.extend(i['owner'] for i in issues)
    old = read(home/'oversight.json')
    keys = {i['key'] for i in issues}
    old_keys = {i['key'] for i in old.get('issues',[])}
    # Operational changes are not evidence of a change in stock prediction precision.
    result = dict(asof=day,time=now.isoformat(timespec='seconds'),research_only=True,
        budget=budget,worker=health,panels=panels,issues=issues,cases=cases,assignments=assignments,
        priority=list(dict.fromkeys(priority)),opened=sorted(keys-old_keys),
        no_longer_observed=sorted(old_keys-keys),forward=portfolio.get('forward',{}))
    dispatch.write(home/'oversight.json',result)
    dispatch.write(home/'oversight'/f'{day}.json',result)
    return result


def brief(data):
    result = {k:data.get(k) for k in ('asof','issues','opened','no_longer_observed','priority','budget')}
    result['budget'] = {k:v for k,v in (data.get('budget') or {}).items() if k!='reviews'}
    result['review_queue'] = {k:v for k,v in data.get('budget',{}).get('reviews',{}).items() if k!='items'}
    result['cases'] = data.get('cases',[])[:6]
    return result
