"""Reproduce autonomous results, require independent challenges, and track shadow outcomes."""
import datetime as dt
import json
import time

import brain_lab
import brain_memory as memory
import dispatch
import organization as org
import research_policy as policy
from collaboration import board, experiments

EXCLUDED = board.PRIVATE | memory.WEB | {'experiment','chief_supervisor'}


def directory(root):
    return root/'state'/'supervisor'/'challengers'


def reproduce(root,day,role,plan,observation,notes):
    """Recompute the supplied experiment, never backfill or alter its frozen observation."""
    if role not in board.ROLES or role in board.PRIVATE or role=='experiment':
        return dict(state='isolated',reproduced=False)
    spec = brain_lab.validate(plan['action']['spec'])
    digest = experiments.implementation()
    signature = policy.signature(spec)
    record = directory(root)/'checks'/day/(role+'.json')
    prior = org.read(record)
    identity = org.fingerprint([digest,plan,observation,notes['decision']])
    if prior.get('identity')==identity:
        return prior
    verification = dict(identity=identity,role=role,day=day,implementation=digest,
        signature=signature,spec=spec,horizon=spec['horizon'],method='board_lab_'+signature[:24],
        state='mismatch',reproduced=False)
    # Without the original input archive a later market panel is never an acceptable substitute.
    if not (root/'state'/'collaboration'/'snapshots'/day).is_dir():
        return dict(verification,state='no_archive')
    measured = brain_lab.run(root,day,spec)
    previous = observation['result']
    keys = ('full','control','stress','stress_control','coverage','delta95','ablations','misses')
    if (previous.get('action')==spec and previous.get('asof')==day and
            all(previous.get(k)==measured[k] for k in keys) and
            all(previous[k]==measured[k] for k in ('stress_ablations','stress_retention_vs_ablation',
                                                   'ticker_support') if k in previous)):
        test = policy.challenge(measured)
        eligible = (role not in EXCLUDED and notes['decision']=='replicate'
            and test['status']=='replicate_only' and measured['full']['n']>=100
            and measured['full']['dates']>=20 and measured['stress']['n']>=30)
        verification.update(state='review' if eligible else 'research_only',reproduced=True,
                            challenge=test['status'])
        if eligible:
            verification['evidence'] = dict(goal=plan['goal'],expected=plan['expected'],
                falsifier=plan['falsifier'],measurement=measured)
    dispatch.write(record,verification)
    return verification


def _claim(root,day,check):
    """Reserve one scarce call before releasing the database for inference."""
    now = time.time()
    key = check['method']
    queue = memory.review_queue(root,day)
    if not queue['available']:
        return
    with memory.connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        if (memory.paused(root,now,db) or memory.used(db,now)+queue['reserved']>=memory.DAILY_LIMIT or
                db.execute('SELECT 1 FROM miss_cases WHERE expires>?',(now,)).fetchone() or
                db.execute('SELECT 1 FROM sessions WHERE expires>?',(now,)).fetchone()):
            return
        db.execute("""CREATE TABLE IF NOT EXISTS challenges(method TEXT PRIMARY KEY,
            identity TEXT, reviewer INTEGER, chief INTEGER, attempts INTEGER, until REAL)""")
        db.execute('INSERT OR IGNORE INTO challenges VALUES(?,?,NULL,NULL,0,0)',(key,check['identity']))
        row = db.execute('SELECT * FROM challenges WHERE method=?',(key,)).fetchone()
        if row['identity']!=check['identity'] or row['reviewer']==0 or row['chief']==0:
            return
        if row['chief']==1:
            return 'approved'
        if row['attempts']>=3 or db.execute('SELECT 1 FROM challenges WHERE until>?',(now,)).fetchone():
            return
        role = 'reviewer' if row['reviewer'] is None else 'chief_supervisor'
        db.execute('UPDATE challenges SET attempts=attempts+1,until=? WHERE method=?',(now+600,key))
        db.execute('INSERT INTO calls VALUES(?,?,?,?,?)',
            (dt.datetime.fromtimestamp(now,memory.ZONE).date().isoformat(),role,day,'challenge',now))
        return role


def review_one(api,day):
    """Use an idle turn for one blinded decision. Both decisions are required for paper testing."""
    base = directory(api.HERE)
    for file in sorted((base/'checks').glob('????-??-??/*.json')):
        check = org.read(file)
        if (check.get('state')!='review' or check['role'] in EXCLUDED or check['day']>day
                or check['implementation']!=experiments.implementation()):
            continue
        key = check['method']
        if key!='board_lab_'+policy.signature(check['spec'])[:24]:
            raise ValueError('Invalid challenger identity')
        target = base/'approved'/(key+'.json')
        if target.exists():
            continue
        role = _claim(api.HERE,day,check)
        if not role:
            continue
        if role!='approved':
            task = ('Autonomous research. Review this frozen exploratory result for independent forward '
                    'observation only. Check leakage, execution, novelty, selection, stress and incremental '
                    'information versus simpler controls. Reject on any unresolved issue. Never authorize '
                    'promotion, alerts or trading. Return only JSON {"observe":false,"reason":"brief basis"}.')
            try:
                reply = json.loads(api.ask(role,task,json.dumps(check['evidence'],allow_nan=False)))
                if (type(reply) is not dict or set(reply)!={'observe','reason'}
                        or type(reply.get('observe')) is not bool or not isinstance(reply.get('reason'),str)
                        or not reply['reason'].strip()):
                    raise ValueError('Invalid independent review')
            except Exception as exc:
                if any(s in str(exc).lower() for s in ('quota','usage limit','rate limit','429')):
                    memory.defer_for_quota(api.HERE)
                raise
            field = 'reviewer' if role=='reviewer' else 'chief'
            with memory.connect(api.HERE) as db:
                changed = db.execute('UPDATE challenges SET '+field+'=?,until=0,attempts=0 '
                                     'WHERE method=? AND identity=? AND until>? AND '+field+' IS NULL',
                                     (int(reply['observe']),key,check['identity'],time.time()))
                if not changed.rowcount:
                    raise RuntimeError('Expired challenge lease')
            if not reply['observe'] or role=='reviewer':
                return dict(state='independent_review',method=key)
        import forward
        receipt = {k:check[k] for k in ('method','spec','day','role','horizon','implementation')}
        forward.freeze(target,dict(receipt,approved=time.time(),reviewer=True,chief_supervisor=True))
        return dict(state='forward_only',method=key)


def evaluate(root,day,report):
    """Never treat exploratory replays as settled or credit an unmatched control."""
    base = directory(root)
    results = []
    for path in sorted((base/'approved').glob('board_lab_*.json')):
        c = org.read(path)
        if c['day']>=day or path.stem!=c['method']:
            continue
        method,h = c['method'],str(c['horizon'])
        summary = dict(method=method,role=c['role'],day=c['day'],horizon=int(h),
                       state='waiting',n=0,wins=0,delta=None,change95=[None,None])
        if report.get('asof')==day:
            sample = report.get(h,{}).get(method,{})
            control = report.get(h,{}).get(method+'_control',{})
            comparison = report.get('board',{}).get(h,{}).get(method,{})
            summary['state'] = comparison.get('status','pending')
            if summary['state']=='measured' and not (
                    sample.get('closes') and sample['closes']==control.get('closes')
                    and sample.get('last_close') and sample['last_close']==control.get('last_close')
                    and 0<(sample.get('n') or 0)<=(control.get('n') or 0)
                    and 0<=sample.get('wins',-1)<=sample['n']
                    and 0<=control.get('wins',-1)<=control['n']):
                summary['state'] = 'mismatch'
            if summary['state']=='measured':
                summary.update(n=int(sample['n']),wins=int(sample['wins']),delta=comparison['delta'],
                               change95=comparison['change95'],coverage=comparison['coverage'])
                upper = comparison['change95'][1]
                if upper is not None and upper<0 and sample['n']>=100 and sample.get('dates',0)>=30:
                    import forward
                    forward.freeze(base/'retired'/path.name,
                                   dict(method=method,retired=time.time(),asof=day,comparison=comparison))
        if (base/'retired'/path.name).exists():
            summary['state']='retired'
        results.append(summary)
    return results
