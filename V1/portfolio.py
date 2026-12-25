"""Rolling, auditable allocation for the existing V1 research organization."""
from contextlib import closing
import datetime as dt
import json
import sqlite3

import brain_memory as memory
import challengers
from collaboration import assignments, board
import dispatch
import organization as org
import research_policy as policy


DUTIES = {
    **org.ML_TASKS,
    'chief_supervisor':'Allocate research using settled changes versus matched controls, coverage and uncertainty.',
    'operations_manager':'Honor dispatch priorities, reconcile missing receipts, and recover overdue handoffs.',
    'fundamentals':'Require point-in-time earnings history and identify missing disclosures before testing.',
    'sector_network':'Verify dated industry membership and usable peer observations for each horizon.',
    'research_architect':'Require a distinct challenger, preregistration and comparison with simpler controls.',
    'meta_learning':'Consolidate failed and retired hypotheses and detect equivalent repetitions.',
    'forward_auditor':'Independently verify freeze timestamps, matched controls and mature outcomes.',
}


def _usage(root,since,now,roles):
    path = root/'state'/'supervisor'/'usage.db'
    gpu = {}
    if path.exists():
        start = dt.datetime.fromisoformat(since+'T00:00:00+08:00').timestamp()
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            for role,kind,count,seconds,quota in db.execute("""SELECT role,kind,count(*),sum(seconds),
                    sum(outcome='quota') FROM usage WHERE stamp BETWEEN ? AND ? GROUP BY role,kind""",
                    (start,now.timestamp())):
                if kind=='gpu_job':
                    gpu[role] = round(seconds,2)
                elif role in roles:
                    row = roles[role]
                    if kind!='autonomous':
                        row['calls'] += count
                    row['seconds'] += round(seconds,2)
                    row['quota'] += quota
    if (memory.home(root)/'research.db').is_file():
        # Include the original pilot runs. Only calls after instrumentation have timings.
        with memory.connect(root) as db:
            for name,count in db.execute('SELECT role,count(*) FROM calls WHERE day>=? AND stamp<=? GROUP BY role',
                                         (since,now.timestamp())):
                if name in roles:
                    roles[name]['calls'] += count
    return gpu


def _reviews(root,since,day,roles):
    """Assess recorded reviews against invariants, with no incentive to approve a candidate."""
    import promotion
    for track in ('validation','vision','promotion'):
        folder = root/'memory'/track
        for file in folder.glob('*/????-??-??.json' if track=='promotion' else '????-??-??*.json'):
            if not since<=file.stem[:10]<=day:
                continue
            record = org.read(file)
            if not record.get('complete'):
                continue
            if track=='vision':
                checks = roles['vision_auditor']
                checks['audit_checks'] += 1
                checks['audit_errors'] += int(not str(record.get('vision_auditor','')).strip())
                continue
            votes = record.get('votes',{}) if track=='promotion' else record
            for role in org.AUDITS:
                review = votes.get(role,{})
                valid = (isinstance(review,dict) and type(review.get('approve')) is bool
                         and isinstance(review.get('reason'),str) and bool(review['reason'].strip()))
                if valid and track=='promotion' and review['approve']:
                    valid = promotion.qualified(record.get('evidence',{}).get('settled'))
                roles[role]['audit_checks'] += 1
                roles[role]['audit_errors'] += int(not valid)


def _journals(root,since,day,roles):
    if not (memory.home(root)/'research.db').is_file():
        return
    with memory.connect(root) as db:
        records = db.execute("""SELECT * FROM reviewed_sessions WHERE asof<=?
                               ORDER BY asof,rowid""",(day,)).fetchall()
    available = {(item['role'],item['asof']) for item in memory.review_queue(root,day)['items']
                 if item['state']=='ready'}
    seen = set()
    for r in records:
        role = r['role']
        if role not in roles or role in board.PRIVATE or role=='experiment' or not r['plan']:
            continue
        row = roles[role]
        plan = json.loads(r['plan'])
        obs = json.loads(r['observation'] or '{}')
        notes = json.loads(r['reflection'] or '{}')
        measured = plan['action']['tool']=='test' and 'full' in obs.get('summary',{})
        signature = policy.signature(plan['action']['spec']) if measured else None
        new = measured and signature not in seen
        if measured:
            seen.add(signature)
        if r['asof']<since:
            continue
        row['plans'] += 1
        if plan['action']['tool']=='ml_trial' and obs.get('summary',{}).get('available') is True:
            row['ml_requests'] += 1
            reviewed = memory.ml_measurement(plan['action'],r['asof'],obs.get('result',{}))
            if reviewed or (role,r['asof']) in available:
                # The worker's validation receipt is a measurement. It is neither a
                # reproduced hypothesis nor a prospective win.
                row['measured'] += 1
                row['ml_measured'] += 1
                row['ml_reviewed'] += int(reviewed and bool(notes))
            if obs.get('result',{}).get('state') in ('queued','pending'):
                continue
        row['closed'] += int(bool(notes))
        row['novel'] += int(new)
        row['blocked'] += int(obs.get('policy',{}).get('allowed') is False)
        row['retired'] += int(notes.get('decision')=='retire')
        if measured and notes:
            row['measured'] += 1
            try:
                check = challengers.reproduce(root,r['asof'],role,plan,obs,notes)
                row['reproduced'] += int(check['reproduced'])
            except (KeyError,ValueError,RuntimeError,OSError):
                row['verification_errors'] += 1


def board_results(root,day,report):
    """Attribute board plans to their original designer, once per horizon."""
    path = root/'state'/'collaboration'/'messages.db'
    if not path.exists():
        return []
    results = []
    with board.connect(path) as db:
        for task in db.execute("""SELECT t.asof,t.token,p.author FROM tasks t JOIN posts p
              ON t.request=p.id WHERE t.status='done' AND t.asof<=? ORDER BY t.id DESC LIMIT 30""",(day,)):
            if task['author'] in board.PRIVATE:
                continue
            for h in ('5','10'):
                key = 'board_'+task['token'][:24]
                result = dict(role=task['author'],method=key,day=task['asof'],horizon=int(h),
                              n=0,wins=0,state='waiting',delta=None,change95=[None,None])
                a = report.get(h,{}).get(key,{})
                b = report.get(h,{}).get(key+'_control',{})
                pair = report.get('board',{}).get(h,{}).get(key,{})
                if report.get('asof')==day and a:
                    result['state'] = pair.get('status','pending')
                    if (a.get('closes')!=b.get('closes') or a.get('last_close')!=b.get('last_close')
                            or not b or (b.get('n') or 0)<(a.get('n') or 0)):
                        result['state'] = 'mismatch'
                    if result['state']=='measured' and a.get('n'):
                        result.update(n=int(a['n']),wins=int(a['wins']),delta=pair['delta'],
                                      change95=pair['change95'],coverage=pair['coverage'])
                results.append(result)
    return results


def allocate(roster,assignments_now,candidates,preferred=()):
    # A historical win cannot earn priority. With no adequate forward result,
    # rotate fairly, favoring outstanding responsibilities within each cohort.
    due = {x['owner']:x for x in reversed(assignments_now.get('items',[]))
           if x['state'] in ('open','accepted')}
    proven = {}
    for c in candidates:
        low = c['change95'][0]
        if c['state']=='measured' and c['n']>=100 and low is not None and low>0:
            proven[c['role']] = max(low,proven.get(c['role'],0))
    def rank(name):
        row = roster[name]
        return (name not in due, due.get(name,{}).get('due',''),-proven.get(name,0),
                name not in preferred,-row['adopted'],row['quota'],memory.ORDER.index(name))
    return sorted(memory.ORDER,key=rank)


def build(root,now):
    home = root/'state'/'supervisor'
    day = org.read(root/'out'/'summary.json')['asof']
    if dt.date.fromisoformat(day)>now.date():
        raise ValueError('Future close')
    since = (dt.date.fromisoformat(day)-dt.timedelta(days=6)).isoformat()
    tasks = assignments.sync(root,day)
    cohort = assignments.summary(root,day,since)
    roles = {}
    for name,team in board.ROLES.items():
        r = dict(role=name,team=team,calls=0,seconds=0,quota=0,assigned=0,completed=0,adopted=0,
                 overdue=0,plans=0,closed=0,measured=0,novel=0,reproduced=0,retired=0,blocked=0,
                 audit_checks=0,audit_errors=0,verification_errors=0,ml_requests=0,
                 ml_measured=0,ml_reviewed=0)
        r.update(cohort['by_role'].get(name,{}))
        roles[name] = r
    gpu = _usage(root,since,now,roles)
    _reviews(root,since,day,roles)
    _journals(root,since,day,roles)
    report = org.read(root/'out'/'forward'/'summary.json')
    current = report.get('asof')==day
    captured = report.get('capture',{})
    ready = current and all(report.get(h) and captured.get(h,{}).get('base') for h in ('5','10'))
    forward = dict(asof=report.get('asof'),ready=bool(ready),sources=captured,
                   settled={h:sum(int(v.get('n') or 0) for v in report.get(h,{}).values())
                            if current else None for h in ('5','10')})
    candidates = challengers.evaluate(root,day,report)+board_results(root,day,report)
    prior = org.read(home/'plan.json')
    selected = prior.get('leads',[]) if prior.get('time','')[:10]==now.date().isoformat() else []
    data = dict(asof=day,since=since,time=now.isoformat(timespec='seconds'),duties=DUTIES,
                roster=list(roles.values()),assignments=tasks,forward=forward,
                readiness=policy.readiness(root,day),candidates=candidates,gpu_job_seconds=gpu,
                allocation=allocate(roles,tasks,candidates,selected))
    dispatch.write(home/'portfolio.json',data)
    dispatch.write(home/'weekly'/now.strftime('%G-W%V.json'),data)
    return data


def brief(data):
    """Only operational summaries enter management prompts."""
    return dict(readiness=data['readiness'],forward=data['forward'],duties=DUTIES,
        handoffs=data['assignments']['counts'],most_urgent=data['allocation'][:6],
        candidates=data['candidates'][:12],gpu_job_seconds=data['gpu_job_seconds'],
        weekly=[{k:v for k,v in r.items() if v and k!='team'} for r in data['roster']
                if r['role'] not in board.PRIVATE and any(r[k] for k in ('calls','plans','assigned','adopted'))])


if __name__=='__main__':
    import agents
    current = build(agents.HERE,dt.datetime.now(memory.ZONE))
    print(json.dumps(dict(asof=current['asof'],agents=len(current['roster']),forward=current['forward'],
                          assignments=current['assignments']['counts'],next_roles=current['allocation'][:5])))
