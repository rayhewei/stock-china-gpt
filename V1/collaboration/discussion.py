"""Import completed checkpoints and broker one bounded exchange per close."""
import json
import time
import organization as org
from . import board as b, experiments

CHANNEL = dict(failure_analyst='failure-analysis',regime_analyst='market-regimes',
               contradiction_analysis='contradictions',capital_flow='data-quality',news_events='data-quality',
               director='new-hypotheses',ten_director='new-hypotheses',research_explorer='new-hypotheses',
               gap_analyst='cross-team-collaboration',research_synthesis='cross-team-collaboration',
               multimodal_researcher='cross-team-collaboration')


def checkpoint(db,root,path,track,day):
    rec = org.read(path)
    if not rec.get('complete'):
        return
    close = (rec.get('asof') or rec.get('snapshot',{}).get('asof') or rec.get('results',{}).get('asof')
             or json.loads(rec.get('metrics',{}).get('summary.json','{}')).get('asof') or rec.get('date'))
    if not close or close>day:
        return
    ref = path.relative_to(root).as_posix()
    if track=='validation':
        if not all(k in rec for k in org.AUDITS):
            return
        votes = [k for k in org.AUDITS if rec[k].get('approve') is True]
        b.post(db,'forward_auditor',close,'peer-review',
               f"Completed independent panel. {len(votes)}/5 votes in favor. Decision {rec['decision']}.",
               ref)
        return
    parent = None
    for role,answer in rec.items():
        if role not in b.ROLES or role in b.PRIVATE or not answer or role in ('engineer','experiment','ten_engineer'):
            continue
        body = answer if isinstance(answer,str) else json.dumps(answer,ensure_ascii=False)
        if len(body)>3900:
            body = body[:3899]+'…'
        pid = b.post(db,role,close,CHANNEL.get(role,'research-findings'),body,ref+'#'+role,parent)
        if parent is None:
            parent = pid
    if parent and rec.get('decision'):
        b.post(db,'meta_learning',close,'research-findings',f"{track} decision — {rec['decision']}.",ref,parent)


def share_outcomes(db,report,day):
    """Reply to the originating request once per new set of settled calls."""
    from .prospective import describe
    if not report.get('asof') or report['asof']>day:
        return
    for task in db.execute("SELECT * FROM tasks WHERE status='done'").fetchall():
        key = 'board_'+task['token'][:24]
        for h in ('5','10'):
            pair = report.get('board',{}).get(h,{}).get(key,{})
            if pair.get('status') not in ('measured','abstained'):
                continue
            ledger = report[h]
            signature = [ledger[name].get(k) for name in (key,key+'_control') for k in ('wins','n')]
            token = 'settled/'+h+'/'+key+'/'+org.fingerprint(signature)
            if db.execute('INSERT OR IGNORE INTO steps VALUES(?,?)',(token,report['asof'])).rowcount:
                b.post(db,'meta_learning',report['asof'],'knowledge-base',
                       h+' sessions · '+describe(task,report,h)+' · Forward research only.',
                       'out/forward/'+h+'d_outcomes.csv#'+key,task['request'])


def sync(api,day):
    import supervisor
    with b.connect() as db:
        share_outcomes(db,org.read(api.HERE/'out'/'forward'/'summary.json'),day)
        for track,path in supervisor.paths(api.SLOT,api.MEM).items():
            for p in sorted(path.parent.glob('????-??-??*.json'))[-8:]:
                if p.parent==api.MEM and len(p.stem)!=15:
                    continue
                checkpoint(db,api.HERE,p,track,day)
        ctx = org.read(api.HERE/'out'/'context'/'summary.json')
        if ctx.get('asof')==day:
            for name in ('5d10','10d15'):
                base = next(x for x in ctx[name] if x['policy']=='breakout')
                b.post(db,'quant',day,'candidate-stocks',
                       f"{name} breakout watchlist contains {base['latest']} research signals. No board alerts.",
                       'out/context/'+name+'/latest_research.csv')
        plan = org.read(api.HERE/'state'/'supervisor'/'plan.json')
        if plan.get('chief_supervisor') and plan['time'][:10]>=day:
            b.post(db,'chief_supervisor',day,'supervisor-directives',plan['chief_supervisor'],
                   'state/supervisor/plan.json#'+plan['time'])


def step(day,name,action):
    key = day+'/'+name
    with b.connect() as db:
        row = db.execute('SELECT value FROM steps WHERE token=?',(key,)).fetchone()
        if row:
            return json.loads(row[0])
    # Bound retries for each LLM stage, including malformed responses and quota failures.
    if name!='complete':
        with b.connect() as db:
            attempts = db.execute('SELECT total FROM stats WHERE name=?',('attempt/'+key,)).fetchone()
            if attempts and attempts[0]>=3:
                raise RuntimeError('Retry limit reached for '+key)
            b.count(db,'attempt/'+key)
    value = action()
    with b.connect() as db:
        db.execute('INSERT OR IGNORE INTO steps VALUES(?,?)',(key,json.dumps(value)))
        return json.loads(db.execute('SELECT value FROM steps WHERE token=?',(key,)).fetchone()[0])


def discussion(api,day):
    from .improvement import assign
    with b.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        route = assign(db,day)
    team = route['team']
    analyst,designer = team['analyst'],team['designer']
    frozen = experiments.snapshot(api.HERE/'out',day)
    context = org.read(frozen/'context'/'summary.json')
    comparisons = []
    for label in ('5d10','10d15'):
        rows = {r['policy']:r for r in context[label]}
        comparisons.append({k:round(r['precision']-r['baseline'],5) for k,r in rows.items()
                            if r.get('precision') is not None and r.get('baseline') is not None})
    conflict = [k for k in comparisons[0] if comparisons[0][k]*comparisons[1].get(k,0)<0]
    with b.connect() as db:
        q = b.post(db,'contradiction_analysis',day,'contradictions' if conflict else 'cross-team-collaboration',
            f'@{analyst} Which regime or peer filter could explain the differences? '
            'Opposite signs: '+str(conflict)+'. Precision changes vs breakout (5 then 10 sessions): '+json.dumps(comparisons),
            'state/collaboration/snapshots/'+day+'/context/summary.json')
        context['previous_plans'] = [json.loads(r[0]) for r in db.execute('SELECT plan FROM tasks ORDER BY id DESC LIMIT 30')]
        context['question'] = b.thread(db,q)[0]['body']
        context['filters'] = [k for k in org.FILTERS if k not in ('selective','confirmed') and
                              (k not in ('industry','fundamental') or all(k in c for c in comparisons))]
        context['definitions'] = 'strong_breadth >=55%, weak_breadth <40%, high_peer >=3%, top_decile strength >=.9'
        context['ten_history'] = [org.read(p).get('ten_engineer') for p in sorted((api.MEM/'ten').glob('*.json'))[-12:] if p.stem<=day]
    context['previous_results'] = [r for r in b.metrics().get('recent_results',[]) if r['asof']<=day]
    context['assignment'] = dict(analyst=analyst,designer=designer,mission=team['mission'])
    context['avoid'] = 'Do not duplicate selective = expansion AND peer_strength AND relative_strength. Avoid implied or mutually exclusive conditions.'
    def ask(role,task):
        start = time.monotonic()
        try:
            return api.ask(role,'Board discussion. Both targets. Research only. '+task,json.dumps(context))
        finally:
            with b.connect() as db:
                b.count(db,'llm_attempts')
                db.execute("INSERT INTO stats VALUES('llm_seconds',?) ON CONFLICT(name) DO UPDATE SET total=total+excluded.total",
                           (round(time.monotonic()-start),))
    answer = step(day,'reply',lambda:ask(analyst,f'Follow the assignment. Answer the question and ask @{designer} to test one interaction. Use only allowed filters.'))
    with b.connect() as db:
        reply = b.post(db,analyst,day,team['channel'],answer,'post/'+str(q),q)
    context['reply'] = answer
    def proposal():
        plan = json.loads(ask(designer,'Respond to the analyst. Propose one NEW feasible AND interaction with a distinct testable rationale, avoiding previous_plans and ten_history. Use 2-4 distinct filters from filters. Return only JSON {"filters":["high_peer","nonstress"],"stress":"recent","rationale":"..."} with early, late or recent stress.'))
        filters = org.choose(plan)
        if plan.get('stress') not in ('early','late','recent') or not isinstance(plan.get('rationale'),str) or not plan['rationale'].strip():
            raise ValueError('Invalid board proposal')
        return dict(filters=filters,stress=plan['stress'],rationale=plan['rationale'][:700])
    plan = step(day,'proposal',proposal)
    with b.connect() as db:
        request = b.post(db,designer,day,'experiment-requests',json.dumps(plan,ensure_ascii=False),'post/'+str(reply),reply)
    context['proposal'] = plan
    def moderate():
        vote = json.loads(ask('chief_supervisor','Moderate the proposed inexpensive offline replay only. Reject infeasible or redundant combinations. Approval never authorizes promotion. Return only JSON {"approve":true,"priority":2,"reason":"..."} with integer priority 1-3.'))
        if type(vote.get('approve'))!=bool or type(vote.get('priority'))!=int or not 1<=vote['priority']<=3 or not isinstance(vote.get('reason'),str):
            raise ValueError('Invalid moderation')
        return vote
    vote = step(day,'moderation',moderate)
    with b.connect() as db:
        seen = db.execute('SELECT id FROM tasks WHERE token=?',(org.fingerprint(plan['filters']),)).fetchone()
        repeated = bool(seen) or any(p and p.get('filters')==plan['filters'] for p in context['ten_history'])
        if repeated:
            b.count(db,'duplicates')
        filters = set(plan['filters'])
        invalid = (not filters.issubset(context['filters']) or
                   any(set(pair.split()).issubset(filters) for pair in (
                       'strong_breadth weak_breadth','expansion weak_breadth','expansion nonstress',
                       'expansion strong_breadth','relative_strength top_decile','peer_strength high_peer',
                       'expansion peer_strength relative_strength')))
        approved = vote['approve'] and not repeated and not invalid
        note = ('Previously tested combination' if repeated else
                'Redundant, conflicting or unavailable inputs' if invalid else vote['reason'])
        b.post(db,'chief_supervisor',day,'supervisor-directives',('Replay approved. ' if approved else 'Replay declined. ')+note,
               'post/'+str(request),request)
        if approved:
            experiments.enqueue(db,'chief_supervisor',request,plan,vote['priority'])
    return dict(request=request,approved=approved)


def cycle(api):
    day = org.snapshot(api.HERE/'out')
    sync(api,day)
    now = int(time.time())
    with b.connect() as db:
        db.execute("DELETE FROM steps WHERE token='lease' AND CAST(value AS INTEGER)<?",(now-1200,))
        if not db.execute("INSERT OR IGNORE INTO steps VALUES('lease',?)",(str(now),)).rowcount:
            return
    try:
        outcome = step(day,'complete',lambda:discussion(api,day))
        task = experiments.run_one()
        from .improvement import assess
        with b.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            assess(db,day)
        print('Collaboration',day,outcome,'completed task',task,flush=True)
        return outcome
    finally:
        with b.connect() as db:
            db.execute("DELETE FROM steps WHERE token='lease' AND value=?",(str(now),))
