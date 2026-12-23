"""Only replay allowlisted Boolean filters, with immutable per-close inputs."""
import json
import time
import shutil
from pathlib import Path
import organization as org
from . import board as b


def snapshot(root,day,*,state=None):
    target = (state or b.STATE)/'snapshots'/day
    if not target.exists():
        if org.snapshot(root)!=day:
            raise ValueError('Close mismatch')
        import tempfile
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as work:
            stage = Path(work)/day
            for file in ('summary.json','10d15/summary.json','context/summary.json',
                         'context/5d10/decisions.csv','context/10d15/decisions.csv'):
                (stage/file).parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(root/file,stage/file)
            if org.snapshot(stage)!=day or org.snapshot(root)!=day:
                raise ValueError('Inputs changed during snapshot')
            stage.rename(target)
    if org.snapshot(target)!=day:
        raise ValueError('Incomplete frozen close')
    return target


def enqueue(db,role,request,plan,priority):
    if role!='chief_supervisor':
        raise PermissionError('Supervisor approval required')
    row = db.execute("SELECT * FROM posts WHERE id=? AND channel='experiment-requests'",(request,)).fetchone()
    if not row or type(priority)!=int or not 1<=priority<=3 or plan.get('stress') not in ('early','late','recent'):
        raise ValueError('Invalid review')
    spec = dict(filters=org.choose(plan),stress=plan['stress'])
    if json.loads(row['body'])['filters']!=spec['filters'] or json.loads(row['body'])['stress']!=spec['stress']:
        raise ValueError('Plan changed after request')
    token = org.fingerprint(spec['filters'])
    old = db.execute('SELECT id FROM tasks WHERE token=?',(token,)).fetchone()
    if old:
        b.count(db,'duplicates')
        return old[0]
    return db.execute("""INSERT INTO tasks(token,asof,request,priority,plan,status,changed)
        VALUES(?,?,?,?,?,'queued',?)""",(token,row['asof'],request,priority,json.dumps(spec),int(time.time()))).lastrowid


def claim(db):
    now = int(time.time())
    db.execute("""UPDATE tasks SET status=CASE WHEN attempts<3 THEN 'queued' ELSE 'failed' END
                  WHERE status='running' AND changed<?""",(now-900,))
    return db.execute("""UPDATE tasks SET status='running',changed=?,attempts=attempts+1
        WHERE id=(SELECT id FROM tasks WHERE status='queued' ORDER BY priority DESC,id LIMIT 1)
        RETURNING *""",(now,)).fetchone()


def intervals(root,result):
    """Paired block bootstrap versus every tested subset, using the same frozen labels."""
    import pandas as pd
    from context_study import paired_interval
    for h,label in [('5','5d10'),('10','10d15')]:
        r = result[h]
        d = pd.read_csv(root/'context'/label/'decisions.csv',low_memory=False)
        d = d[d.hit.notna() & d.end.le(r['asof']) & d.date.ge('2026-01-01')]
        selected = org.masks(d,r['primary'].split('+'))
        for key,arm in r['trials'].items():
            baseline = d[org.masks(d,[] if key=='breakout' else key.split('+'))]
            if len(baseline)!=arm['full']['n'] or int(baseline.hit.sum())!=arm['full']['wins']:
                raise ValueError('Mismatched frozen controls')
            if key!=r['primary']:
                arm['change95'] = list(paired_interval(baseline,selected))
    return result


def run_one():
    with b.connect() as db:
        task = claim(db)
    if not task:
        return
    try:
        day = task['asof']
        root = snapshot(b.HOME/'out',day)
        spec = json.loads(task['plan'])
        result = {}
        for h in (5,10):
            report = org.replay(root,day,org.choose(spec),spec['stress'],horizon=h)
            result[str(h)] = report
        intervals(root,result)
        with b.connect() as db:
            updated = db.execute("""UPDATE tasks SET status='done',result=?,changed=?
                WHERE id=? AND status='running' AND attempts=?""",
                (json.dumps(result,allow_nan=False),int(time.time()),task['id'],task['attempts']))
            if not updated.rowcount:
                raise RuntimeError('Lost task lease')
            summary = []
            for h,r in result.items():
                arm = r['trials'][r['primary']]
                m = arm['full']
                control = r['trials']['breakout']['full']
                summary.append(f"{h} sessions — {m['wins']}/{m['n']} hits across {m['dates']} dates, "
                               f"coverage {arm['coverage']:.2%}. Breakout {control['wins']}/{control['n']}.")
            ref = 'task/'+str(task['id'])
            pid = b.post(db,'ten_evaluator',day,'research-findings','\n'.join(summary),ref,task['request'])
            b.post(db,'meta_learning',day,'knowledge-base',
                   'Exploratory only. '+' + '.join(spec['filters'])+'\n'+'\n'.join(summary)+
                   '\nCompare coverage and stress results before reuse. No forward validation.',ref,pid)
    except Exception as exc:
        with b.connect() as db:
            db.execute("""UPDATE tasks SET status=CASE WHEN attempts<3 THEN 'queued' ELSE 'failed' END,
                changed=?,result=? WHERE id=? AND attempts=? AND status='running'""",
                (int(time.time()),json.dumps(dict(error=str(exc)[:250])),task['id'],task['attempts']))
        raise
    return task['id']


def shadow_policies(folder,day,expected):
    """Only plans completed before today's open. No same-day research hindsight."""
    import datetime as dt
    import pandas as pd
    if not b.DB.exists():
        return {}
    cutoff = dt.datetime.fromisoformat(day+'T09:30:00+08:00').timestamp()
    with b.connect() as db:
        plans = list(db.execute("""SELECT id,token,plan FROM tasks
            WHERE status='done' AND asof<? AND changed<? ORDER BY id DESC LIMIT 30""",(day,cutoff)))
    if not plans:
        return {}
    live = pd.read_csv(folder/'decisions.csv',low_memory=False)
    live = live[live.date==day]
    if sorted(live.code.tolist())!=expected:
        raise ValueError('Board breakout universe mismatch')
    policies = {}
    for plan in plans:
        filters = org.choose(json.loads(plan['plan']))
        if org.fingerprint(filters)!=plan['token']:
            raise ValueError('Changed board plan')
        key = 'board_'+plan['token'][:24]
        policies[key] = live[org.masks(live,filters)]
        policies[key+'_control'] = live
    return policies
