"""Allowlisted offline replays and matched, prospective shadow policies."""
import datetime as dt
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


def implementation():
    """Bind lab approvals to the actual code for candidate identity, inputs and labels."""
    root = Path(__file__).resolve().parents[1]
    return org.fingerprint({name:(root/name).read_text(encoding='utf8') for name in
        ('brain_lab.py','organization.py','context_study.py','run.py','research_policy.py')})


def _challengers(horizon,day,cutoff):
    import brain_lab as lab
    import brain_memory as memory
    import research_policy
    root = b.DB.parent.parent/'supervisor'/'challengers'
    if not horizon or not (root/'approved').is_dir():
        return []
    digest = implementation()
    public = set(b.ROLES)-b.PRIVATE-memory.WEB-{'experiment','chief_supervisor'}
    keys = {'role','day','horizon','spec','approved','reviewer','chief_supervisor','method','implementation'}
    eligible = []
    for path in (root/'approved').glob('board_lab_*.json'):
        try:
            item = org.read(path)
            if (not isinstance(item,dict) or set(item)!=keys or item['role'] not in public
                    or type(item['horizon']) is not int or item['horizon']!=horizon
                    or item['reviewer'] is not True or item['chief_supervisor'] is not True
                    or item['implementation']!=digest):
                continue
            design = dt.date.fromisoformat(item['day']).isoformat()
            close = dt.datetime.fromisoformat(design+'T15:15:00+08:00').timestamp()
            approved = item['approved']
            if (design!=item['day'] or design>=day or type(approved) not in (int,float)
                    or not close<=approved<cutoff):
                continue
            spec = lab.validate(item['spec'])
            method = 'board_lab_'+research_policy.signature(spec)[:24]
            if (spec!=item['spec'] or spec['horizon']!=horizon
                    or item['method']!=method or path.stem!=method):
                continue
            retired = root/'retired'/path.name
            if retired.exists():
                stop = org.read(retired)
                # Only pre-open decisions may change today's comparison population.
                if (stop['method']!=method or type(stop['retired']) not in (int,float)
                        or not cutoff<=stop['retired']<float('inf')):
                    continue
            eligible.append(item)
        except (OSError,ValueError,TypeError,KeyError,OverflowError):
            # A malformed receipt has no authority and must not block board controls.
            continue
    return sorted(eligible,key=lambda row:(row['approved'],row['method']),reverse=True)[:30]


def _lab_arms(live,day,candidates,board_filters):
    import brain_lab as lab
    import pandas as pd
    import research_policy
    if not candidates:
        return {}
    horizon = candidates[0]['horizon']
    seen = set()
    for filters in board_filters:
        try:
            seen.add(research_policy.signature(dict(horizon=horizon,stress='recent',filters=filters)))
        except ValueError:
            continue  # Existing board rules can use a different replay grammar.
    result = {}
    for item in candidates:
        spec = item['spec']
        signature = research_policy.signature(spec)
        if signature in seen:
            continue
        fields = {field for name in spec['filters'] for field in lab.NEEDS[name]}
        fields.update(term['field'] for term in spec['conditions'])
        try:
            if fields & lab.DISCLOSED:
                observed = live.loc[live.observed.notna()]
                dates = pd.to_datetime(observed.observed,format='%Y-%m-%d',errors='raise')
                notice = pd.to_datetime(observed.NOTICE_DATE.astype(str).str[:10],errors='raise')
                if (dates.gt(day).any() or notice.isna().any() or notice.gt(dates).any()):
                    continue
            control,matrix = lab.selection(live,spec)
        except (KeyError,AttributeError,ValueError,TypeError):
            continue
        method = item['method']
        result[method] = control[matrix.all(axis=1)]
        result[method+'_control'] = control
        seen.add(signature)
    return result


def shadow_policies(folder,day,expected):
    """Only plans completed before today's open. No same-day research hindsight."""
    import pandas as pd
    cutoff = dt.datetime.fromisoformat(day+'T09:30:00+08:00').timestamp()
    horizon = {'5d10':5,'10d15':10}.get(folder.name)
    candidates = _challengers(horizon,day,cutoff)
    plans = []
    if b.DB.exists():
        with b.connect() as db:
            plans = list(db.execute("""SELECT id,token,plan FROM tasks
                WHERE status='done' AND asof<? AND changed<? ORDER BY id DESC LIMIT 30""",(day,cutoff)))
    if not plans and not candidates:
        return {}
    live = pd.read_csv(folder/'decisions.csv',low_memory=False)
    live = live[live.date==day]
    if sorted(live.code.tolist())!=expected or live.code.duplicated().any():
        raise ValueError('Board breakout universe mismatch')
    policies = {}
    board_filters = []
    for plan in plans:
        filters = org.choose(json.loads(plan['plan']))
        if org.fingerprint(filters)!=plan['token']:
            raise ValueError('Changed board plan')
        key = 'board_'+plan['token'][:24]
        board_filters.append(filters)
        policies[key] = live[org.masks(live,filters)]
        policies[key+'_control'] = live
    policies.update(_lab_arms(live,day,candidates,board_filters))
    return policies
