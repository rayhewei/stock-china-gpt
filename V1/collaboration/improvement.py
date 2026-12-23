"""Chief-supervised trials of new cross-team working arrangements."""
import datetime as dt
import json
import re
from . import board as b

DEFAULT = dict(analyst='regime_analyst',designer='research_synthesis',
               channel='cross-team-collaboration',mission='Explain conflicting results across horizons.')
ELIGIBLE = {r:t for r,t in b.ROLES.items() if t not in ('management','validation')
            and r not in b.PRIVATE|{'market','research_explorer','experiment','contradiction_analysis'}}
PREFIX = 'improve/'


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


def diagnose(db):
    counts = dict(db.execute('SELECT author,count(*) FROM posts GROUP BY author'))
    unresolved = [dict(row) for row in db.execute("""SELECT p.id,m.role,p.author,p.asof FROM posts p
       JOIN mentions m ON m.post=p.id WHERE NOT EXISTS
       (SELECT 1 FROM posts r WHERE r.parent=p.id AND r.author=m.role)
       ORDER BY p.id DESC LIMIT 12""")]
    return dict(unanswered=unresolved,without_public_posts=sorted(set(ELIGIBLE)-counts.keys()),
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
                'Pick an analyst and a designer from DIFFERENT eligible departments. Both must be able to '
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
                'Return only JSON {"approve":true,"reason":"specific assessment"}.')
        answer = json.loads(api.ask('chief_supervisor',task,json.dumps(dict(evidence,proposal=proposal))))
        if (type(answer.get('approve'))!=bool or not isinstance(answer.get('reason'),str)
                or not 1<=len(answer['reason'].strip())<=600):
            raise ValueError('Invalid chief decision')
        return dict(approve=answer['approve'],reason=answer['reason'])
    return proposal,step(day,'workflow-review',review)


def evidence_for(status,audit):
    with b.connect() as db:
        data = diagnose(db)
    data.update(eligible=ELIGIBLE,board=b.metrics(),recent_decisions=audit.get('decisions'),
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
    if get(db,'active') or get(db,'trial/'+day):
        return
    prior = get(db,'current',DEFAULT)
    value = dict(start=day,plan=plan,control=prior,rounds=[],reason=vote['reason'])
    if plan['engineering']:
        ticket(db,day,'organization_architect',plan['engineering'])
    allowed = (vote['approve'] is True and not get(db,'channel/'+plan['channel']) and
               (plan['analyst'],plan['designer'])!=(prior['analyst'],prior['designer']))
    value['state'] = 'testing' if allowed else 'declined'
    if allowed:
        put(db,'channel/'+plan['channel'],[plan['analyst'],plan['designer'],'chief_supervisor'])
        put(db,'active',day)
        value['post'] = b.post(db,'chief_supervisor',day,plan['channel'],
            f"@{plan['analyst']} and @{plan['designer']} · {plan['mission']}\n"
            "Two trial discussions alternating with two control discussions. "
            "Compare distinct completed experiments with adequate samples. No changes to trading or validation.",
            'workflow/'+day)
    else:
        b.post(db,'chief_supervisor',day,'supervisor-directives',
               'Workflow declined · '+vote['reason'],'workflow/'+day)
    put(db,'trial/'+day,value)


def assign(db,day):
    """Freeze the routing before the first role speaks, even if a retry spans a management tick."""
    key = 'route/'+day
    route = get(db,key)
    if route:
        return route
    active = get(db,'active')
    trial = get(db,'trial/'+active) if active else None
    if trial and day>active and trial['state']=='testing' and len(trial['rounds'])<4:
        arm = 'trial' if len(trial['rounds'])%2==0 else 'control'
        route = dict(arm=arm,trial=active,team=trial['plan' if arm=='trial' else 'control'])
        trial['rounds'].append(dict(day=day,arm=arm))
        put(db,'trial/'+active,trial)
    else:
        route = dict(arm='current',team=get(db,'current',DEFAULT))
    put(db,key,route)
    return route


def result(db,day):
    row = db.execute("SELECT value FROM steps WHERE token=?",(day+'/complete',)).fetchone()
    if not row:
        return None
    outcome = json.loads(row[0])
    if not outcome.get('approved'):
        return dict(state='declined',useful=False)
    task = db.execute('SELECT * FROM tasks WHERE request=?',(outcome['request'],)).fetchone()
    if not task or task['status'] in ('running','queued'):
        return None
    if task['status']!='done':
        return dict(state='failed',useful=False)
    reports = json.loads(task['result'])
    scores = {}
    for h in ('5','10'):
        r = reports[h]
        primary = r['trials'][r['primary']]
        sample = primary['full']
        scores[h] = dict(calls=sample['n'],dates=sample['dates'],precision=sample['precision'],
                         coverage=primary['coverage'],baseline=r['trials']['breakout']['full']['precision'])
    return dict(state='done',task=task['id'],filters=json.loads(task['plan'])['filters'],scores=scores,
                useful=all(x['calls']>=100 and x['dates']>=20 for x in scores.values()))


def decide(rounds):
    if len(rounds)<4 or any('outcome' not in r for r in rounds):
        return None
    test,base = [[r['outcome'] for r in rounds if r['arm']==arm] for arm in ('trial','control')]
    if len(test)!=2 or len(base)!=2 or not all(x['useful'] for x in test):
        return 'reverted'
    # A quota outage or runner failure is not evidence that a different team works better.
    if any(x.get('state') in ('failed','incomplete') for x in base):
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


def assess(db,day):
    active = get(db,'active')
    if not active:
        return
    trial = get(db,'trial/'+active)
    for r in trial['rounds']:
        if 'outcome' not in r:
            score = result(db,r['day'])
            if score:
                r['outcome'] = score
            elif day>r['day']:
                r['outcome'] = dict(state='incomplete',useful=False)
    state = decide(trial['rounds'])
    if (dt.date.fromisoformat(day)-dt.date.fromisoformat(active)).days>=14 and not state:
        state = 'expired'
    if state:
        trial.update(state=state,end=day)
        put(db,'current',trial['plan'] if state=='retained' else trial['control'])
        put(db,'active',None)
        b.post(db,'chief_supervisor',day,trial['plan']['channel'],
               'Workflow '+state+'. Only research routing was evaluated. Forecast accuracy remains unverified.',
               'workflow/'+active,trial['post'])
    put(db,'trial/'+active,trial)


def summary(db):
    return dict(current=get(db,'current',DEFAULT),active=get(db,'active'),recent=history(db)[:5],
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
        assess(db,day)
        state = summary(db)
        state['relays'] = relays(db,day)
        if state['active'] or get(db,'trial/'+day) or status.get('errors'):
            return state
        if state['recent'] and state['recent'][0].get('end')==day:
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
