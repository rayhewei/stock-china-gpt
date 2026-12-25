"""Chief-supervised trials of new cross-team working arrangements."""
import datetime as dt
import json
import math
import re
import organization as org
from . import board as b

DEFAULT = dict(analyst='regime_analyst',designer='research_synthesis',
               channel='cross-team-collaboration',mission='Explain conflicting results across horizons.')
ELIGIBLE = {r:t for r,t in b.ROLES.items() if t not in ('management','validation')
            and r not in b.PRIVATE|{'market','research_explorer','experiment','contradiction_analysis'}}
PREFIX = 'improve/'
CAPACITY = 2
WINDOW_DAYS = 14


def get(db,key,default=None):
    row = db.execute('SELECT value FROM steps WHERE token=?',(PREFIX+key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db,key,value):
    db.execute('INSERT OR REPLACE INTO steps VALUES(?,?)',(PREFIX+key,json.dumps(value,allow_nan=False)))


def validate(plan):
    if not isinstance(plan,dict) or set(plan)!={'analyst','designer','channel','mission','problem','engineering'}:
        raise ValueError('Unexpected change fields')
    if not all(isinstance(v,str) for v in plan.values()):
        raise ValueError('Text fields only')
    a,d = plan['analyst'],plan['designer']
    if a not in ELIGIBLE or d not in ELIGIBLE or ELIGIBLE[a]==ELIGIBLE[d]:
        raise ValueError('Two distinct research departments required')
    if not re.fullmatch(r'lab-[a-z][a-z0-9-]{2,30}',plan['channel']):
        raise ValueError('Invalid trial channel')
    if not all(8<=len(plan[x].strip())<=700 for x in ('mission','problem')) or len(plan['engineering'])>500:
        raise ValueError('Invalid design brief')
    return plan


def history(db):
    return [json.loads(r[0]) for r in db.execute(
        "SELECT value FROM steps WHERE token LIKE 'improve/trial/%' ORDER BY token DESC")]


def _trials(db):
    # Reading the existing trial records also picks up the legacy single active trial.
    return sorted((t for t in history(db) if t['state']=='testing'),
                  key=lambda t:(_last(t,'rounds'),t['start']))


def _last(t,field):
    return t[field][-1]['day'] if t[field] else (t['end'] if field=='followup' else t['start'])


def _participants(plan):
    return {plan['analyst'],plan['designer']}


def _reserved(db):
    roles = _participants(get(db,'current',DEFAULT))
    for t in _trials(db):
        roles.update(_participants(t['plan']),_participants(t['control']))
    watch = get(db,'probation')
    if watch:
        roles.update(_participants(get(db,'trial/'+watch)['control']))
    return roles


def _active(db):
    running = _trials(db)
    return running[0]['start'] if running else None


def diagnose(db):
    counts = dict(db.execute('SELECT author,count(*) FROM posts GROUP BY author'))
    unresolved = [dict(row) for row in db.execute("""SELECT p.id,m.role,p.author,p.asof FROM posts p
       JOIN mentions m ON m.post=p.id WHERE NOT EXISTS
       (SELECT 1 FROM posts r WHERE r.parent=p.id AND r.author=m.role)
       ORDER BY p.id DESC LIMIT 12""")]
    return dict(unanswered=unresolved,without_public_posts=sorted(set(ELIGIBLE)-counts.keys()),
                reserved=sorted(_reserved(db)),
                exchanges=[dict(row) for row in db.execute("""SELECT p.author AS sender,r.author AS recipient,
                count(*) AS replies FROM posts p JOIN posts r ON r.parent=p.id
                WHERE r.author!=p.author GROUP BY p.author,r.author ORDER BY replies DESC LIMIT 12""")],
                previous=[dict(channel=t['plan']['channel'],state=t['state'],reason=t.get('reason'))
                          for t in history(db)[:6]],current=get(db,'current',DEFAULT))


def design(api,day,evidence):
    from .discussion import step
    def propose():
        task = ('Workflow design. Two trial discussions alternate with two control discussions. Proactively improve how the agents work together. Diagnose one recurring collaboration gap. '
                'Design a temporary working group to replace the two board discussion leads in a controlled trial. '
                'Pick an analyst and a designer from DIFFERENT eligible departments. Only select eligible roles, '
                'excluding reserved participants. Both must be able to '
                'collaborate on a novel question using ONLY combinations of expansion, relative_strength, peer_strength, nonstress, high_peer, weak_breadth, strong_breadth, top_decile. No new formulas or variables. Do not prescribe a fixed combination. Choose a new lab- channel. Limit each field to 35 words. '
                'If a missing capability needs code, add a specific engineering request with acceptance test. '
                'Return only JSON {"problem":"evidence","analyst":"role","designer":"role","channel":"lab-name",'
                '"mission":"one new cross-team assignment","engineering":"request or empty string"}.')
        return validate(json.loads(api.ask('organization_architect',task,json.dumps(evidence))))
    proposal = step(day,'workflow-proposal',propose)
    def review():
        task = ('Workflow design. As chief supervisor initiate a reversible change if this proposal addresses a real collaboration gap. '
                'Assess against current practice. The team gets alternating board discussions and must produce '
                'more distinct completed experiments with mature samples under the same call budget. '
                'Approval grants no code, promotion, validation or messaging authority. '
                'Keep the reason under 450 characters. Return only JSON {"approve":true,"reason":"specific assessment"}.')
        answer = json.loads(api.ask('chief_supervisor',task,json.dumps(dict(evidence,proposal=proposal))))
        if (type(answer.get('approve'))!=bool or not isinstance(answer.get('reason'),str)
                or not 1<=len(answer['reason'].strip())<=900):
            raise ValueError('Invalid chief decision')
        return dict(approve=answer['approve'],reason=answer['reason'])
    return proposal,step(day,'workflow-review',review)


def evidence_for(status,audit):
    with b.connect() as db:
        data = diagnose(db)
    data.update(eligible={r:t for r,t in ELIGIBLE.items() if r not in data['reserved']},
                board=b.metrics(),recent_decisions=audit.get('decisions'),
                completion=audit.get('observed_roles_done_expected'),pending=status['pending'],
                restrictions='No public posts is not a failure. Protected and internal roles stay private.')
    return data


def ticket(db,day,role,text):
    """Unsupported changes get a visible, deduplicated engineering request."""
    if role not in ('chief_supervisor','organization_architect') or not isinstance(text,str) or not 8<=len(text.strip())<=500:
        raise ValueError('Invalid engineering request')
    key = 'engineering/'+org_hash(text)
    if not get(db,key):
        pid = b.post(db,role,day,'supervisor-directives','Engineering request · '+text,
                     'state/supervisor/plan.json#'+role)
        put(db,key,dict(day=day,request=text,post=pid,state='needs implementation'))


def org_hash(text):
    import hashlib
    return hashlib.sha256(' '.join(text.lower().split()).encode()).hexdigest()


def start(db,day,plan,vote):
    validate(plan)
    dt.date.fromisoformat(day)
    if len(_trials(db))>=CAPACITY or get(db,'trial/'+day):
        return
    prior = get(db,'current',DEFAULT)
    value = dict(start=day,plan=plan,control=prior,rounds=[],reason=vote['reason'],
                 proposer='organization_architect',reviewer='chief_supervisor')
    if plan['engineering']:
        ticket(db,day,'organization_architect',plan['engineering'])
    conflict = sorted(_participants(plan)&_reserved(db))
    allowed = (vote['approve'] is True and not get(db,'channel/'+plan['channel']) and not conflict)
    value['state'] = 'testing' if allowed else 'declined'
    if allowed:
        put(db,'channel/'+plan['channel'],[plan['analyst'],plan['designer'],'chief_supervisor'])
        value['post'] = b.post(db,'chief_supervisor',day,plan['channel'],
            f"@{plan['analyst']} and @{plan['designer']} · {plan['mission']}\n"
            "Two trial discussions alternating with two control discussions. "
            "Compare distinct completed experiments with adequate samples. No changes to trading or validation.",
            'workflow/'+day)
    else:
        if conflict:
            value['reason'] = 'Already assigned to a workflow or control group — '+', '.join(conflict)
        b.post(db,'chief_supervisor',day,'supervisor-directives',
               'Workflow declined · '+value['reason'],'workflow/'+day)
    put(db,'trial/'+day,value)
    put(db,'active',_active(db))


def assign(db,day):
    """Freeze the routing before the first role speaks, even if a retry spans a management tick."""
    key = 'route/'+day
    route = get(db,key)
    if route:
        return route
    # Keep one discussion per close. A waiting replay yields to the other team.
    assess(db,day)
    work = [(_last(t,'rounds'),t['start'],'rounds',t) for t in _trials(db)]
    watch = get(db,'probation')
    if watch:
        t = get(db,'trial/'+watch)
        work.append((_last(t,'followup'),watch,'followup',t))
    for last,active,field,trial in sorted(work):
        rounds = trial[field]
        if (day<=last or len(rounds)>=(2 if field=='followup' else 4)
                or any('outcome' not in r for r in rounds)):
            continue
        arm = 'trial' if field=='followup' or len(rounds)%2==0 else 'control'
        route = dict(arm=arm,trial=active,phase=field,team=trial['plan' if arm=='trial' else 'control'])
        rounds.append(dict(day=day,arm=arm))
        put(db,'trial/'+active,trial)
        put(db,'active',_active(db))
        break
    else:
        route = dict(arm='current',team=get(db,'current',DEFAULT))
    put(db,key,route)
    return route


def _verify(root,h,day,spec,report):
    """Independently recount frozen labels before changing any discussion leads."""
    import pandas as pd
    folder = {'5':'5d10','10':'10d15'}[h]
    name = '+'.join(spec['filters'])
    if (report['asof']!=day or report['horizon']!=int(h) or report['primary']!=name
            or report['stress_period']!=spec['stress'] or report['exploratory'] is not True):
        raise ValueError('Replay identity changed')
    frame = pd.read_csv(root/'context'/folder/'decisions.csv',low_memory=False)
    rows = frame[frame.hit.notna() & frame.end.le(day) & frame.date.ge('2026-01-01')]
    disclosed = frame[frame.observed.notna()]
    if ((frame.date>day).any() or (disclosed.observed>disclosed.date).any()
            or (disclosed.NOTICE_DATE.astype(str).str[:10]>disclosed.date).any()
            or not rows.hit.isin([0,1]).all()):
        raise ValueError('Invalid frozen observations')
    for key in ('breakout',name):
        sample = rows[org.masks(rows,[] if key=='breakout' else spec['filters'])]
        arm = report['trials'][key]
        m = arm['full']
        n,wins = len(sample),int(sample.hit.sum())
        if ((n,wins,sample.date.nunique())!=(m['n'],m['wins'],m['dates'])
                or not math.isclose(arm['coverage'],n/max(1,len(rows)),abs_tol=1e-9)
                or (n and not math.isclose(m['precision'],wins/n,abs_tol=1e-9))
                or (not n and m['precision'] is not None)):
            raise ValueError('Frozen counts disagree with replay')
    return dict(calls=n,dates=m['dates'],precision=m['precision'],coverage=arm['coverage'],
                baseline=report['trials']['breakout']['full']['precision'])


def result(db,day):
    row = db.execute("SELECT value FROM steps WHERE token=?",(day+'/complete',)).fetchone()
    if not row:
        return None
    outcome = json.loads(row[0])
    team = get(db,'route/'+day)['team']
    request = db.execute("""SELECT p.body,p.author,p.asof,a.author AS analyst,a.channel,a.asof AS reply_day
        FROM posts p JOIN posts a ON a.id=p.parent WHERE p.id=? AND p.channel='experiment-requests'""",
        (outcome['request'],)).fetchone()
    if (not request or request['asof']!=day or request['reply_day']!=day or
            (request['author'],request['analyst'],request['channel'])!=
            (team['designer'],team['analyst'],team['channel'])):
        raise ValueError('Unrelated discussion request')
    if outcome['approved'] is False:
        return dict(state='declined',useful=False)
    if outcome['approved'] is not True:
        raise ValueError('Missing moderation')
    task = db.execute('SELECT * FROM tasks WHERE request=?',(outcome['request'],)).fetchone()
    if not task or task['status'] in ('running','queued'):
        return None
    if task['status']!='done':
        return dict(state='failed',useful=False)
    proposal = json.loads(request['body'])
    spec = dict(filters=org.choose(proposal),stress=proposal['stress'])
    root = b.STATE/'snapshots'/day
    if (task['asof']!=day or spec!=json.loads(task['plan']) or
            task['token']!=org.fingerprint(spec['filters']) or org.snapshot(root)!=day):
        raise ValueError('Replay request does not match the frozen discussion')
    reports = json.loads(task['result'])
    scores = {h:_verify(root,h,day,spec,reports[h]) for h in ('5','10')}
    return dict(state='done',task=task['id'],filters=spec['filters'],scores=scores,verified=True,
                useful=all(x['calls']>=100 and x['dates']>=20 for x in scores.values()))


def decide(rounds):
    if len(rounds)<4 or any('outcome' not in r for r in rounds):
        return None
    test,base = [[r['outcome'] for r in rounds if r['arm']==arm] for arm in ('trial','control')]
    if len(test)!=2 or len(base)!=2 or not all(x['useful'] for x in test):
        return 'reverted'
    # A quota outage or runner failure is not evidence that a different team works better.
    if any(x.get('state') in ('failed','incomplete','invalid') for x in base):
        return 'reverted'
    tested = [tuple(sorted(x['filters'])) for x in test+base if 'filters' in x]
    if len(set(tested))!=len(tested):
        return 'reverted'
    baseline = [x for x in base if x['useful']]
    if not baseline:
        return 'reverted'
    precision_wins = 0
    for h in ('5','10'):
        for field in ('precision','coverage'):
            values = [x['scores'][h][field] for x in test+baseline]
            if not all(type(v) in (int,float) and 0<=v<=1 for v in values):
                return 'reverted'
            reference = sum(values[2:])/len(baseline)
            trial = sum(values[:2])/2
            if trial<reference:
                return 'reverted'
            if field=='precision' and trial>reference:
                precision_wins += 1
    # At equal productivity both targets must improve. This changes only routing.
    if len(baseline)==2 and precision_wins!=2:
        return 'reverted'
    return 'retained'


def _elapsed(start,day):
    return (dt.date.fromisoformat(day)-dt.date.fromisoformat(start)).days


def _collect(db,trial,field,day):
    for r in trial[field]:
        if r['day']>day or 'outcome' in r:
            continue
        route = get(db,'route/'+r['day'],{})
        target = trial['plan' if r['arm']=='trial' else 'control']
        try:
            if (route.get('trial')!=trial['start'] or route.get('phase','rounds')!=field
                    or route.get('team')!=target or route.get('arm')!=r['arm']):
                raise ValueError('Route mismatch')
            score = result(db,r['day'])
            if score:
                r['outcome'] = score
            elif _elapsed(r['day'],day)>=2:
                r['outcome'] = dict(state='incomplete',useful=False)
        except (ValueError,TypeError,KeyError,RuntimeError,AttributeError,OSError) as exc:
            r['outcome'] = dict(state='invalid',useful=False,error=type(exc).__name__)


def _notice(db,day,t,decision):
    b.post(db,'chief_supervisor',day,t['plan']['channel'],
           'Workflow '+decision+'. Only research routing was evaluated. Forecast accuracy remains unverified.',
           'workflow/'+t['start'],t['post'])


def _monitor(db,day,clock):
    watch = get(db,'probation')
    if not watch:
        return
    t = get(db,'trial/'+watch)
    _collect(db,t,'followup',day)
    controls = [r for r in t['rounds'] if r['arm']=='control']
    verdict = decide(t['followup']+controls)
    if get(db,'current',DEFAULT)!=t['plan']:
        verdict = 'superseded'
    elif _elapsed(t['end'],clock)>=WINDOW_DAYS:
        verdict = 'expired'
    if verdict:
        if verdict in ('reverted','expired'):
            put(db,'current',t['control'])
            t['state'] = 'rolled_back'
        t.update(followup_decision=verdict,followup_end=day)
        put(db,'probation',None)
        _notice(db,day,t,'follow-up '+verdict)
    put(db,'trial/'+watch,t)


def assess(db,day,clock=None):
    """A verdict can change only the exact routing it was compared with."""
    clock = clock or day
    _monitor(db,day,clock)
    for t in _trials(db):
        if t['start']>day:
            continue
        _collect(db,t,'rounds',day)
        state = decide(t['rounds'])
        if _elapsed(t['start'],clock)>=WINDOW_DAYS:
            state = 'expired'
        elif t['control']!=get(db,'current',DEFAULT):
            state = 'superseded'
        elif state=='retained' and get(db,'probation'):
            # Let the preceding team complete its follow-up. Do not overwrite
            # its rollback target, nor freeze other independent discussions.
            state = None
        if state:
            t.update(state=state,end=day)
            if state=='retained':
                put(db,'current',t['plan'])
                put(db,'probation',t['start'])
                t['followup'] = []
            _notice(db,day,t,state)
        put(db,'trial/'+t['start'],t)
    put(db,'active',_active(db))


def summary(db):
    running = [t['start'] for t in _trials(db)]
    return dict(current=get(db,'current',DEFAULT),active=running[0] if running else None,
                active_trials=running,probation=get(db,'probation'),capacity=CAPACITY,recent=history(db)[:5],
                engineering=[json.loads(r[0]) for r in db.execute(
                    "SELECT value FROM steps WHERE token LIKE 'improve/engineering/%' ORDER BY rowid DESC LIMIT 12")])


def tick(api,status,audit,plan):
    close = api.HERE/'out'/'summary.json'
    if not close.exists():
        return {}
    import organization
    day = organization.read(close)['asof']
    with b.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for role in ('chief_supervisor','organization_architect'):
            if plan.get(role+'_request'):
                ticket(db,day,role,plan[role+'_request'])
        if plan.get('relay') and plan.get('time','')[:10]==day:
            subscribe(db,day,plan['relay'])
        # Management runs on calendar time even if market data has stalled.
        clock = max(day,(status.get('time') or day)[:10])
        assess(db,day,clock)
        state = summary(db)
        state['relays'] = relays(db,day)
        if (len(state['active_trials'])>=CAPACITY or get(db,'trial/'+day)
                or status.get('errors') or _elapsed(day,clock)>=WINDOW_DAYS):
            return state
    proposal,vote = design(api,day,evidence_for(status,audit))
    with b.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        start(db,day,proposal,vote)
        return dict(summary(db),relays=relays(db,day))


def valid_relay(spec):
    return (isinstance(spec,dict) and set(spec)=={'source','recipient','why'}
            and all(isinstance(v,str) for v in spec.values())
            and spec['source'] in ELIGIBLE and spec['recipient'] in ELIGIBLE
            and ELIGIBLE[spec['source']]!=ELIGIBLE[spec['recipient']]
            and 8<=len(spec['why'].strip())<=240)


def relays(db,day):
    return [r for r in get(db,'relays',[]) if r['start']<=day<r['until']]


def subscribe(db,day,spec):
    if not valid_relay(spec):
        raise ValueError('Invalid collaboration relay')
    active = relays(db,day)
    if len(active)>=4 or any(r['recipient']==spec['recipient'] for r in active):
        return
    until = (dt.date.fromisoformat(day)+dt.timedelta(days=7)).isoformat()
    post = b.post(db,'chief_supervisor',day,'supervisor-directives',
        f"Route {spec['source']} findings to @{spec['recipient']} through the close before {until}. "+spec['why'],
        'state/supervisor/plan.json#relay')
    put(db,'relays',active+[dict(spec,start=day,until=until,post=post)])


def routed(db,role,day):
    for r in relays(db,day):
        if r['recipient']==role:
            row = db.execute("""SELECT * FROM posts WHERE author=? AND asof BETWEEN ? AND ?
                                ORDER BY asof DESC,id DESC LIMIT 1""",(r['source'],r['start'],day)).fetchone()
            if row:
                return [dict(row)]
    return []
