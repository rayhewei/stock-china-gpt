"""Local V1 management. Only bounded scheduling decisions cross into research."""
import argparse
import csv
import datetime as dt
import json
import subprocess
from collections import Counter
import agents as api
import organization
import oversight

HOME = api.HERE/'state'/'supervisor'
STATUS = HOME/'health.json'
PLAN = HOME/'plan.json'
TRACKS = {
    **organization.TRACKS,
    'vision': organization.TEAMS['vision'],
    'quant': 'director market quant candidates experiment reviewer evolution',
    'candles': 'results reviewer evolution',
    'discovery': 'gap_analyst research_explorer feature_engineer research_architect',
    'synthesis': 'research_synthesis ensemble_learning comparison contradiction_analysis meta_learning reviewer evolution'
}
SPECIALTIES = ('liquidity','regime','volume','volatility','reversal','breakout','abstention','redundancy')
GPU = ('wide120','gru120','tcn120','transformer120','transformer240','wide60')
TASKS = {
    'performance_auditor': 'Audit agent completion, stagnation and reliability. Identify one weakness and a falsifiable remedy. Audit degraded methods on monthly review.',
    'organization_architect': 'Review division of labor. Choose two different specialties for the director and gap analyst. Replace redundant specialties. Propose a missing role and justify any retirement. Add "director" and "gap_analyst" to JSON using only '+str(SPECIALTIES),
    'resource_manager': 'Allocate CPU workers, parallel LLM calls and one nightly GPU challenger based on evidence. Add integer "workers" (1-4), integer "parallel" (1-2), and "gpu" from '+str(GPU),
    'operations_manager': 'Diagnose gaps in workload completion. Check ticker_ml CPU requests against completed experiments for each horizon. Recommend recovery and prioritize a track. Add "priority" from '+str(tuple(TRACKS)),
    'chief_supervisor': 'Prioritize >90% prospective precision for individual ticker-method pairs. Assess repeatability and agreement on unseen calls. Include "test" with a falsifiable same-ticker experiment. Resolve an operational issue from oversight or explain why the current allocations suffice. Add "focus" from '+str(SPECIALTIES)
}


def read(path):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else {}


def paths(slot,mem):
    day = slot.date().isoformat()
    key = slot.strftime('%Y-%m-%d-%H%M')+'.json'
    close = read(api.HERE/'out'/'summary.json').get('asof',day)
    teams = {k:mem/k/(close+'.json') for k in organization.TRACKS}
    return dict(**teams,vision=mem/'vision'/key,quant=mem/key,candles=mem/'candles'/key,
                discovery=mem/'discovery'/(day+'.json'),synthesis=mem/'synthesis'/(day+'.json'))


def missing(track,state):
    fields = TRACKS[track].split()
    if track=='discovery' and state.get('sources'):
        fields += ['results','reviewer','evolution']
    return ['engineer' if f=='candidates' else f for f in fields if f not in state]+(
        [] if state.get('complete') and state.get('decision') else ['decision'])


def inspect(slot,mem):
    result = {}
    for track,path in paths(slot,mem).items():
        state = read(path)
        result[track] = dict(missing=missing(track,state),decision=state.get('decision'))
    return result


def audit(slot,mem):
    counts,roles,recent = {},{},{}
    for track,path in paths(slot,mem).items():
        records = [read(f) for f in sorted(path.parent.glob('????-??-??*.json'))[-120:]]
        records = [r for r in records if r.get('date','')>=(slot.date()-dt.timedelta(days=30)).isoformat()]
        counts[track] = dict(Counter(r.get('decision','incomplete') for r in records))
        for r in records:
            fields = TRACKS[track].split()
            if track=='discovery' and r.get('sources'):
                fields += ['reviewer','evolution']
            for f in fields:
                if f in ('results','comparison'):
                    continue
                role = 'engineer' if f=='candidates' else f
                stat = roles.setdefault(role,[0,0])
                stat[0] += int(f in r)
                stat[1] += 1
        recent[track] = [dict(date=r['date'],decision=r.get('decision'),
            score=r.get('results',{}).get('full',{}).get('challenger_100000000'),
            stress=r.get('results',{}).get('stress',{}).get('challenger_100000000'),
            focus=r.get('management',{}).get('focus')) for r in records[-8:]]
    first = min((f.stem[:10] for f in mem.glob('????-??-??-????.json')),default=slot.date().isoformat())
    missed = []
    vision_start = min((f.stem for f in (mem/'vision').glob('????-??-??-????.json')),default='9999')
    for i in range(30):
        for hour in (8,12,16,20):
            when = (slot-dt.timedelta(days=i)).replace(hour=hour)
            if first<when.date().isoformat() and when<=slot:
                for name,path in paths(when,mem).items():
                    if name in organization.TRACKS:
                        continue  # Only market closes create these checkpoints.
                    if name=='vision' and path.stem<vision_start:
                        continue
                    if not path.exists() and (hour==8 or name in ('quant','candles','vision')):
                        missed.append([when.isoformat(),name])
    closes = sorted({p.stem for track in organization.TRACKS for p in
                     (mem/track).glob('????-??-??.json') if p.stem>=(slot.date()-dt.timedelta(days=30)).isoformat()})
    for day in closes:
        for track in organization.TRACKS:
            if not (mem/track/(day+'.json')).exists():
                missed.append([day,track])
    return dict(decisions=counts,observed_roles_done_expected=roles,missing_records=missed,recent=recent)


def resources():
    try:
        p = subprocess.run(['nvidia-smi','--query-gpu=memory.free,utilization.gpu',
            '--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=10,check=True)
        free,busy = map(int,p.stdout.splitlines()[0].split(','))
        return dict(free_mib=free,busy_pct=busy)
    except (OSError,ValueError,IndexError,subprocess.SubprocessError):
        return {}


def validate(role,obj):
    if not isinstance(obj,dict) or not isinstance(obj.get('brief'),str) or not 1<=len(obj['brief'].strip())<=900:
        raise ValueError('invalid management brief')
    fields = {'chief_supervisor':dict(focus=SPECIALTIES),
              'organization_architect':dict(director=SPECIALTIES,gap_analyst=SPECIALTIES),
              'operations_manager':dict(priority=tuple(TRACKS)),
              'resource_manager':dict(gpu=GPU,workers=range(1,5),parallel=range(1,3))}.get(role,{})
    for key,allowed in fields.items():
        if type(obj.get(key)) is not type(allowed[0]) or obj[key] not in allowed:
            raise ValueError('invalid '+key)
    if role=='organization_architect' and obj['director']==obj['gap_analyst']:
        raise ValueError('duplicate specialties')
    valid = {k:obj[k] for k in ['brief',*fields]}
    if role=='chief_supervisor' and isinstance(obj.get('test'),str) and 8<=len(obj['test'].strip())<=600:
        valid['test'] = obj['test'].strip()
    if role=='chief_supervisor' and 'leads' in obj:
        from collaboration.improvement import ELIGIBLE
        leads = obj['leads']
        if (isinstance(leads,list) and 1<=len(leads)<=2
                and all(isinstance(k,str) and k in ELIGIBLE for k in leads)
                and len(set(leads))==len(leads)):
            valid['leads'] = leads
    if role in ('organization_architect','chief_supervisor') and obj.get('engineering'):
        request = obj['engineering']
        if isinstance(request,str) and 8<=len(request.strip())<=500:
            valid[role+'_request'] = request.strip()
    if role=='chief_supervisor' and obj.get('relay'):
        from collaboration.improvement import valid_relay
        if valid_relay(obj['relay']):
            valid['relay'] = obj['relay']
    return valid


def periods(now,failed):
    from portfolio import DUTIES
    day = now.date().isoformat()
    hour = now.strftime('%Y-%m-%d-%H')
    roster = '-'+organization.fingerprint([organization.TEAMS,DUTIES,api.OBJECTIVE,TASKS])[:10]
    return dict(performance_auditor=day+('-close' if now.hour>=16 else ''),
                organization_architect=now.strftime('%G-W%V')+roster,
                resource_manager=day,operations_manager=(hour if failed else day)+roster,
                chief_supervisor=hour+roster)


def structure(folder,period,answers):
    """The two specialty assignments can change. Core checks stay permanent."""
    if 'organization_architect' not in answers:
        return
    dest = folder/'organization'
    dest.mkdir(exist_ok=True)
    path = dest/(period+'.json')
    if path.exists():
        return
    past = sorted(dest.glob('*.json'))
    old = read(past[-1])['active'] if past else {}
    active = {role:answers['organization_architect'][role] for role in ('director','gap_analyst')}
    retired = {k:v for k,v in old.items() if v!=active[k]}
    api.save(path,dict(active=active,retired=retired,review=answers['organization_architect']['brief']))


def diagnostics(slot,mem):
    logs = sorted(mem.glob('nightly-*.log'))
    if not logs or logs[-1].stem[8:]<slot.strftime('%Y-%m-%d-%H%M'):
        return []
    text = logs[-1].read_text(encoding='utf8',errors='replace').lower()
    return [name for name,token in [('quota','usage limit'),('model_access','not supported'),
            ('snapshot','inconsistent snapshot'),('timeout','timed out'),('gpu','gpu research unavailable'),
            ('generative','generative research unavailable'),('pipeline','traceback (most recent call last)')]
            if token in text]


def retry_available(row,chief):
    attempts = row.get('attempts',0)
    if attempts<4:
        return True
    # One recovery probe after a later successful call proves connectivity returned.
    return (attempts==4 and 'timed out' in row.get('error','') and 'result' in chief
            and chief.get('time','')>row.get('time',''))


def operational_review(now,status,report,audit):
    """Reconcile evidence even when models are offline or their daily budget is spent."""
    details = oversight.refresh(api.HERE,now,report,audit,oversight.read(HOME/'workflows.json'))
    status['oversight'] = dict(asof=details['asof'],issues=[i['key'] for i in details['issues']],
                              cases=len(details['cases']),worker=details['worker']['state'])
    return details


def schedule_review(now,pending,details):
    schedule = periods(now,bool(pending))
    # Escalate a structural problem at most once per day, alongside the weekly check.
    # A single backlog cannot trigger fresh model calls on every watchdog tick.
    serious = any(i['key'] in ('ml_worker','unreviewed_results','overdue_handoffs','journal_unavailable')
                  for i in details.get('issues',[]))
    if serious:
        schedule['organization_architect'] += '-incident-'+now.date().isoformat()
    return schedule


def manage(now,status):
    folder = HOME/'reviews'
    folder.mkdir(parents=True,exist_ok=True)
    evidence = dict(health=status,performance=audit(api.SLOT,api.MEM),prior=read(PLAN),
                    close=read(api.HERE/'out'/'summary.json'),gpu=resources())
    if evidence['prior'].get('objective')!=api.OBJECTIVE:
        evidence['prior'] = {}
    evidence['tickers'] = {str(h):organization.ticker_evidence(
        api.HERE/'out',evidence['close'].get('asof'),h) for h in (5,10)}
    if evidence['close'].get('asof'):
        evidence['ticker_ml'] = {str(h):organization.ml_evidence(
            api.HERE,evidence['close']['asof'],h) for h in (5,10)}
        import miss_review
        evidence['prediction_reviews'] = miss_review.brief(api.HERE,evidence['close']['asof'])
        status['open_prediction_reviews'] = evidence['prediction_reviews']['open']
    for name in ('rolling_methods.csv','failures.csv'):
        path = api.HERE/'out'/name
        if path.exists():
            evidence[name] = path.read_text(encoding='utf8')[:1500]
    reports = sorted((HOME/'nightly').glob('*/metrics.csv'))
    if reports:
        with reports[-1].open(encoding='utf8') as f:
            evidence['last_gpu_study'] = list(csv.DictReader(f))
    ten = api.HERE/'out'/'10d15'
    if (ten/'rolling_methods.csv').exists() and read(ten/'summary.json').get('asof')==evidence['close'].get('asof'):
        evidence['separate_10_sessions_over_15pct'] = (ten/'rolling_methods.csv').read_text()[:1000]
    study = read(api.HERE/'out'/'context'/'summary.json')
    if study and study['asof']==evidence['close'].get('asof'):
        evidence['context_study'] = study
    vision = read(paths(api.SLOT,api.MEM)['vision'])
    if vision.get('complete') and vision.get('asof')==evidence['close'].get('asof'):
        evidence['visual_research'] = {k:vision[k] for k in ('vision_auditor','multimodal_researcher')}
    forward = read(api.HERE/'out'/'forward'/'summary.json')
    if forward and forward['asof']==evidence['close'].get('asof'):
        evidence['prospective_only'] = forward
    gpu10 = read(api.HERE/'out'/'gpu10'/'summary.json')
    if gpu10 and gpu10['asof']==evidence['close'].get('asof'):
        evidence['gpu10_exploratory'] = gpu10['results']
        evidence['gpu10_forward'] = gpu10.get('prospective',{})
    neural = read(api.HERE/'out'/'neural_audit'/'summary.json')
    if neural and neural['asof']==evidence['close'].get('asof'):
        evidence['exploratory_pair_support'] = neural
    evidence['organization'] = organization.TEAMS
    evidence['last_dispatch'] = read(HOME/'dispatch'/'latest.json')
    details,report = {},{}
    if evidence['close'].get('asof'):
        status['asof'] = evidence['close']['asof']
        try:
            import portfolio
            report = portfolio.build(api.HERE,now)
            evidence['portfolio'] = portfolio.brief(report)
            status['portfolio'] = dict(asof=report['asof'],next_roles=report['allocation'][:5],
                forward_ready=report['forward']['ready'],assignments=report['assignments']['counts'])
        except Exception as exc:
            status['portfolio_error'] = type(exc).__name__+': '+str(exc)[-160:]
        try:
            details = operational_review(now,status,report,evidence['performance'])
            evidence['oversight'] = oversight.brief(details)
            monitors = oversight.read(HOME/'engineering'/'summary.json')
            if monitors.get('asof')==status['asof']:
                evidence['engineering'] = {k:monitors.get(k) for k in ('active','manual_review','waiting','reverted')}
        except Exception as exc:
            status['oversight_error'] = type(exc).__name__+': '+str(exc)[-160:]
    evidence['workflow_review'] = read(HOME/'workflows.json')
    discovered = oversight.read(HOME/'discovery'/'summary.json')
    if discovered:
        import org_discovery
        evidence['organizational_experiments'] = [p for p in org_discovery.brief(discovered)
            if p['status'] in ('declined','expired','inconclusive','rolled_back','engineering')]
    evidence['collaboration'] = board_status()
    if evidence['close'].get('asof'):
        day = evidence['close']['asof']
        evidence['department_findings'] = organization.notes(api.MEM,day)
        evidence['ten_experiment'] = read(api.MEM/'ten'/(day+'.json')).get('results')
    evidence['management'] = {}
    evidence['diagnostics'] = diagnostics(api.SLOT,api.MEM)
    history = sorted((HOME/'organization').glob('*.json'))
    evidence['earlier_assignments'] = [read(p) for p in history[-4:]]
    evidence['definitions'] = ('wins use next-open entry and strict gains above 10% on sessions 2-5 or separately above 15% on 2-10. price_hits is a separate '
        'diagnostic using signal close and sessions 1-5. Neither count bounds the other.')
    evidence['monthly_review'] = not any(
        read(path).get('time','')[:7]==now.strftime('%Y-%m')
        for path in folder.glob('*-organization_architect.json'))
    errors = {}
    cooldown = HOME/'quota.json'
    retry = read(cooldown).get('retry_after',0)
    # A fresh, successful validation session confirms that the shared quota recovered.
    proof = paths(api.SLOT,api.MEM)['validation']
    if (retry and proof.exists() and proof.stat().st_mtime>retry-3600
            and read(proof).get('complete') and read(proof).get('model')==api.MODEL):
        retry = 0
        api.save(cooldown,dict(retry_after=0))
    schedule = schedule_review(now,status['pending'],details)
    chief = read(folder/(schedule['chief_supervisor']+'-chief_supervisor.json'))
    issued = {}
    for role,period in schedule.items():
        path = folder/(period+'-'+role+'.json')
        row = read(path)
        if 'result' not in row and now.timestamp()<retry:
            errors[role] = 'Management quota cooldown'
            continue
        if ('result' not in row and retry_available(row,chief)
                and now.timestamp()>=row.get('retry_after',0)):
            row.update(model=api.MODEL,attempts=row.get('attempts',0)+1,time=now.isoformat())
            api.save(path,row)
            try:
                task = TASKS[role]+'. Return only JSON with "brief" (under 95 words) and requested fields.'
                task += (' Check the current roster and dated portfolio. Never propose an existing role as new. '
                         'Zero eligible observations require data readiness work before testing. '
                         'Do not infer accuracy from throughput or from an absence of settled forecasts.')
                if role in ('organization_architect','chief_supervisor'):
                    task += (' Use oversight issues, waiting roles, call reserves and individual cases. '
                             'Assess whether to reassign work, recover an interrupted study, or retire a failing collaboration. '
                             'Compare the last change with its control. Preserve horizon ownership and independent reviews. '
                             'Proactively identify missing collaboration infrastructure beyond existing routing. '
                             'If needed include engineering as a concise implementation request with an acceptance test. '
                             'For a new bounded monitor, use exactly "Research monitor <policy> for <target> sessions" '
                             'where policy is dependency, agreement, capture, reviews or censoring, target is 5, 10 or both. '
                             'Unsupported changes stay in manual review. Avoid repeating active checks and the backlog.')
                if role=='chief_supervisor':
                    task += (' Check unresolved prediction reviews. Assign falsifiable same-ticker tests '
                             'from the recorded lessons. Keep historical cases separate from live misses.')
                    from collaboration.improvement import ELIGIBLE
                    task += (' Select up to two priority researchers for idle turns in optional leads, '
                             'using names from '+str(sorted(ELIGIBLE))+
                             '. Prefer demonstrated forward improvement with adequate counts and uncertainty, '
                             'then genuinely new information. Give a falsifier. '
                             'When one department lacks useful evidence from another, optionally include '
                             'relay with source, recipient and why. Use distinct research departments, '
                             'never auditors, management or web roles. Relays last seven days.')
                row['result'] = validate(role,json.loads(api.ask(role,task,json.dumps(evidence))))
                row.pop('error',None)
            except Exception as exc:
                row['retry_after'] = now.timestamp()+(3600 if 'usage limit' in str(exc) else 900)
                if 'usage limit' in str(exc):
                    retry = row['retry_after']
                    api.save(cooldown,dict(retry_after=retry))
                row['error'] = type(exc).__name__+': '+str(exc)[-240:]
            api.save(path,row)
        if 'result' in row:
            evidence['management'][role] = row['result']
            issued[role] = row.get('time')
        else:
            errors[role] = row.get('error','interrupted')
    answers = evidence['management']
    structure(HOME,schedule['organization_architect'],answers)
    plan = dict(time=now.isoformat(),model=api.MODEL,objective=api.OBJECTIVE,accepted={},issued=issued)
    for role in TASKS:
        reply = answers.get(role,{})
        if reply:
            plan['accepted'][role] = dt.datetime.fromisoformat(issued[role]).timestamp() if issued.get(role) else now.timestamp()
        plan[role] = reply.get('brief','')
        plan.update({k:v for k,v in reply.items() if k!='brief'})
    previous = api.assignment()
    for role in errors:
        accepted = previous.get('accepted',{}).get(role,0)
        if previous.get(role) and now.timestamp()-accepted<26*3600:
            plan['accepted'][role] = accepted
            for key in (role,*{'organization_architect':['director','gap_analyst'],
                               'chief_supervisor':['focus'],'operations_manager':['priority'],
                               'resource_manager':['gpu','workers','parallel']}.get(role,[])):
                if key in previous:
                    plan[key] = previous[key]
    plan['degraded'] = list(errors)
    if details:
        plan['coordination'] = status['oversight']
    api.save(HOME/'roster.json',dict(model=api.MODEL,teams={k:v.split() for k,v in organization.TEAMS.items()}))
    api.save(PLAN,plan)
    api.save(HOME/'audit.json',evidence['performance'])
    return errors


def recovery(now,slot,pending,running,previous):
    age = (now-slot).total_seconds()
    same = previous.get('slot')==slot.isoformat()
    count = previous.get('restarts',0) if same else 0
    due = (pending and not running and 600<=age<4*3600 and count<2 and
           (not same or now.timestamp()-previous.get('last_restart',0)>=900))
    return dict(slot=slot.isoformat(),time=now.isoformat(),pending=pending,running=running,
                restarts=count+int(bool(due)),restart=bool(due),
                last_restart=now.timestamp() if due else previous.get('last_restart',0) if same else 0)


def board_status():
    try:
        from collaboration import board
        return board.metrics()
    except Exception as exc:
        return dict(error=type(exc).__name__)


def engineering(day,status):
    """Run reviewed diagnostic policies separately from LLM proposal generation."""
    import engineering_trials
    summary = engineering_trials.tick(api.HERE,day)
    status['engineering'] = {key:summary.get(key) for key in ('asof','active','manual_review','waiting','reverted')}
    from collaboration import board,improvement
    if board.DB.is_file():
        with board.connect() as db:
            data = improvement.summary(db)
            data['relays'] = improvement.relays(db,day)
        api.save(HOME/'workflows.json',data)


def reconcile(now):
    """Refresh operations without requesting an LLM turn or launching any jobs."""
    import portfolio
    report = portfolio.build(api.HERE,now)
    status = dict(asof=report['asof'],time=now.isoformat())
    engineering(report['asof'],status)
    operational_review(now,status,report,audit(api.SLOT,api.MEM))
    api.save(HOME/'roster.json',dict(model=api.MODEL,teams={k:v.split() for k,v in organization.TEAMS.items()}))
    print(json.dumps(status,ensure_ascii=False))
    return 0


def discover(now):
    import org_discovery
    result = org_discovery.tick(api,now)
    return {key:result.get(key) for key in
            ('asof','state','observations','metrics','active','next_action')}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--running',action='store_true')
    parser.add_argument('--manage',action='store_true')
    parser.add_argument('--reconcile',action='store_true')
    parser.add_argument('--discover',action='store_true')
    parser.add_argument('--ml-ready',action='store_true')
    args = parser.parse_args()
    HOME.mkdir(parents=True,exist_ok=True)
    import dispatch
    args.running = args.running or dispatch.busy(api.HERE)
    now = dt.datetime.now(api.SHANGHAI)
    if args.reconcile:
        return reconcile(now)
    if args.discover:
        print(json.dumps(discover(now),ensure_ascii=False))
        return 0
    checks = inspect(api.SLOT,api.MEM)
    pending = [k for k,v in checks.items() if v['missing']]
    if args.manage:
        status = dict(time=now.isoformat(),pending=pending,tracks=checks,running=args.running)
        status['errors'] = manage(now,status)
        # Resume incomplete board exchanges when the main research runner is idle.
        try:
            from collaboration import improvement
            state = improvement.tick(api,status,read(HOME/'audit.json'),read(PLAN))
            api.save(HOME/'workflows.json',state)
            status['workflow_trial'] = state.get('active')
        except Exception as exc:
            status['workflow_error'] = type(exc).__name__+': '+str(exc)[-200:]
        try:
            engineering(organization.snapshot(api.HERE/'out'),status)
        except Exception as exc:
            status['engineering_error'] = type(exc).__name__+': '+str(exc)[-160:]
        try:
            status['discovery'] = discover(dt.datetime.now(api.SHANGHAI))
        except Exception as exc:
            status['discovery_error'] = type(exc).__name__
        if not args.running and not status['errors']:
            try:
                from collaboration import discussion
                discussion.cycle(api)
            except Exception as exc:
                status['collaboration_error'] = type(exc).__name__+': '+str(exc)[-160:]
        status['collaboration'] = board_status()
        try:
            import brains
            status['autonomous_research'] = brains.tick(api,status)
        except Exception as exc:
            status['autonomous_research'] = dict(state='error',error=type(exc).__name__)
        api.save(HOME/'management.json',status)
        print(json.dumps(status))
        return int(bool(status['errors']))
    status = recovery(now,api.SLOT,pending,args.running,read(STATUS))
    status['tracks'] = checks
    status['collaboration'] = board_status()
    status['diagnostics'] = diagnostics(api.SLOT,api.MEM)
    status['ml_worker'] = oversight.worker_health(api.HERE,now,args.ml_ready,
                                                oversight.read(STATUS).get('ml_worker',{}))
    management = read(HOME/'management.json')
    status['management_errors'] = management.get('errors',{})
    for key in ('workflow_error','collaboration_error','portfolio_error','oversight_error','engineering_error','discovery_error'):
        if key in management:
            status['management_errors'][key] = management[key]
    if not management or now-dt.datetime.fromisoformat(management['time'])>dt.timedelta(hours=1):
        status['management_errors']['heartbeat'] = 'No management update in the last hour'
    status['nightly'] = read(HOME/'nightly'/api.TODAY/'study.json')
    api.save(STATUS,status)
    print(json.dumps(status))
    if status['restart']:
        return 10
    exhausted = status['nightly'].get('attempts',0)>=2 and not status['nightly'].get('complete')
    return int(bool(pending and not args.running and status['restarts']>=2)
               or bool(status['management_errors']) or exhausted)


if __name__=='__main__':
    raise SystemExit(main())
