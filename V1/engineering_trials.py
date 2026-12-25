"""Compile board requests into bounded, reversible local research monitors.

Generated JSON can only select checked recipes. All replays are read-only.
The only effects are status artifacts and local coordination posts.
"""
from collections import Counter
from contextlib import closing
import csv
import datetime as dt
import json
import re
import sqlite3

from collaboration import board, improvement
from dispatch import write
import organization as org


ZONE = dt.timezone(dt.timedelta(hours=8))
RECIPES = {
    'reviews': 'Restore review_queue. Verify historical reviews reconcile independently.',
    'dependency': 'Implement cross-team dependency tracking. Acceptance requires missing inputs to block only dependent experiments and automatically notify their owners when ready.',
    'censoring': 'Add cross-team censoring checks. Verify pending outcomes never become misses.',
    'agreement': 'Add agreement attribution. Verify duplicate signals cannot inflate wins.',
    'capture': 'Add shared capture-window monitoring. Verify missed captures trigger timely recovery alerts.',
}
MANAGED = {'needs implementation','manual review','awaiting evidence','active','reverted'}


class AwaitingEvidence(Exception):
    """No current snapshot to test. A missing observation is never a loss."""


def _require(ok,reason):
    if not ok:
        raise ValueError(reason)


def _compile(ticket):
    """Accept exact agreements, or an explicit selection of the same checks."""
    text = ticket['request']
    known = {improvement.org_hash(v):k for k,v in RECIPES.items()}
    name = known.get(improvement.org_hash(text))
    targets = [5,10]
    if name is None:
        match = re.fullmatch(r'Research monitor (dependency|censoring|agreement|capture|reviews) for (5|10|both) sessions',text)
        if not match:
            return None
        name,target = match.groups()
        if target!='both':
            targets = [int(target)]
    return dict(version=1,policy=name,horizons=targets,post=ticket['post'],
                request=improvement.org_hash(text),research_only=True)


def _route(eligibility,previous):
    """Summarize the existing per-filter gate. Never block unrelated work."""
    blocked = {name:sorted(set(owners)) for name,(n,owners) in eligibility.items() if n==0}
    ready = {name:previous[name] for name in previous if name in eligibility and eligibility[name][0]>0}
    return dict(blocked=blocked,ready=ready)


def _dependencies(root,day,h,previous):
    import brain_lab
    import research_policy
    portfolio = org.read(root/'state'/'supervisor'/'portfolio.json')
    ready = portfolio.get('readiness',{})
    row = ready.get('horizons',{}).get(str(h),{})
    if portfolio.get('asof')!=day or ready.get('asof')!=day or not row.get('ready'):
        raise AwaitingEvidence('A matching portfolio is required')
    eligibility = {}
    for name in brain_lab.NEEDS:
        gate = research_policy.filter_check(root,day,h,[name])
        if gate['reason']=='invalid_panel':
            raise AwaitingEvidence('Missing frozen decision panel')
        # Re-run the actual dispatch gate separately from the portfolio counters.
        n = row['filters'][name]
        _require(type(n) is int and 0<=n<=row['mature'] and gate.get('eligible')==n
                 and gate['allowed']==(n>0),'Dispatch conflicts with eligibility')
        eligibility[name] = (n,gate.get('owners',[]))
    return _route(eligibility,previous.get('blocked',{}))


def _window(day,now,frozen):
    if frozen:
        return 'captured'
    if day<now.date().isoformat():
        return 'expired'
    return 'missing' if now.time()>=dt.time(15,15) else 'waiting'


def _capture(root,day,h,now):
    import forward
    path = root/'state'/'forward'/str(h)/(day+'.json')
    if path.exists():
        snap = forward.read(path)
        stamp = forward._created(snap,day,h)
        _require(stamp<=now and 'breakout' in snap['policies'],'Invalid capture receipt')
    return dict(window=_window(day,now,path.exists()))


def _attribute(expected,observations):
    """Check a bijection of published outcomes to individually mature calls."""
    seen = set()
    groups = {}
    for r in observations:
        key = (r['date'],r['code'],r['method'])
        _require(key not in seen and key in expected,'Repeated or unissued outcome')
        seen.add(key)
        end,methods = expected[key]
        _require(end is not None and r['end']==end,'Premature outcome or incorrect maturity')
        hit = float(r['hit'])
        _require(hit in (0,1) and (r['status']=='hit')==bool(hit),'Inconsistent outcome')
        _require(float(r['qualifying_methods'])==methods,'Incorrect method attribution')
        if methods:
            pair = (r['code'],r['method'],methods>1)
            tally = groups.setdefault(pair,[0,0])
            tally[0] += 1
            tally[1] += int(hit)
    _require(len(seen)==sum(end is not None for end,_ in expected.values()),'Missing mature outcome')
    return groups


def _calendar(root,day):
    panel = org.read(root/'state'/'ticker_ml'/'calendar.json')
    dates = panel.get('dates',[])
    total = org.read(root/'out'/'summary.json')['total']
    if not dates or dates[-1]!=day or not .95*total<=panel.get('coverage',0)<=total:
        raise AwaitingEvidence('Waiting for the current exchange calendar')
    _require(sorted(set(dates))==dates and all(dt.date.fromisoformat(d).isoformat()==d for d in dates),
             'Invalid exchange calendar')
    return dates


def _replay(root,day,h):
    """Rebuild the expected issue dates without running the producer's settlement."""
    import forward
    out = root/'out'/'forward'
    if org.read(out/'summary.json').get('asof')!=day:
        raise AwaitingEvidence('Waiting for both prospective reports')
    dates = _calendar(root,day)
    index = {d:i for i,d in enumerate(dates)}
    expected,eligible = {},{}
    issued,pending = Counter(),Counter()
    for path in sorted((root/'state'/'forward'/str(h)).glob('????-??-??.json')):
        if path.stem>day:
            continue
        snap = forward.snapshot(path,h)
        i = index[path.stem]
        for method,codes in snap['policies'].items():
            _require(len(codes)==len(set(codes)),'Duplicate method in frozen calls')
            for code in codes:
                pair = (code,method)
                if i<eligible.get(pair,0):
                    continue
                eligible[pair] = i+h
                end = dates[i+h] if i+h<len(dates) else None
                methods = snap.get('screened',{}).get(code,[])
                _require(len(methods)==len(set(methods)),'Duplicate qualifying method')
                expected[path.stem,code,method] = end,len(methods) if method in methods else 0
                issued[method] += 1
                pending[method] += int(end is None)
    if not expected:
        raise AwaitingEvidence('No frozen observations to replay')
    with (out/f'{h}d_outcomes.csv').open(encoding='utf8',newline='') as f:
        groups = _attribute(expected,csv.DictReader(f))
    with (out/f'{h}d.csv').open(encoding='utf8',newline='') as f:
        seen = set()
        for r in csv.DictReader(f):
            method = r['method']
            _require(method not in seen and float(r['pending'])==pending[method]
                     and float(r['issued'])==issued[method]
                     and float(r['n'] or 0)==issued[method]-pending[method],
                     'Published counts include duplicate, missing or immature forecasts')
            seen.add(method)
    _require(issued.keys()<=seen,'Missing forecasts in audit')
    return dict(issued=len(expected),pending=sum(pending.values())),groups


def _agreement(root,h,groups):
    if not groups:
        raise AwaitingEvidence('No settled historically screened calls')
    keys = set()
    with (root/'out'/'forward'/f'{h}d_agreement.csv').open(encoding='utf8',newline='') as f:
        for r in csv.DictReader(f):
            _require(r['corroborated'] in ('True','False'),'Invalid agreement flag')
            key = (r['code'],r['method'],r['corroborated']=='True')
            _require(key not in keys and groups.get(key)==[float(r['n']),float(r['wins'])],
                     'Agreement counts differ')
            keys.add(key)
    _require(keys==groups.keys(),'Missing attribution group')
    return dict(groups=len(keys))


def _miss_cost(director,h,diagnosis,lesson):
    _require(director=={5:'director',10:'ten_director'}[h],'Wrong horizon owner')
    for note,fields in ((diagnosis,('observed_miss','hypothesis','uncertainty')),
                        (lesson,('lesson','next_test','falsifier'))):
        if note is not None:
            _require(isinstance(note,dict) and all(isinstance(note.get(k),str) and note[k].strip() for k in fields),
                     'Incomplete investigation')
    _require(not (lesson and not diagnosis),'Missing diagnosis')
    return int(diagnosis is None)+int(lesson is None)


def _reviews(root,day):
    """Independently join original journal registrations to raw CPU results by full identity."""
    import brain_memory
    journal = brain_memory.home(root)/'research.db'
    worker = root/'state'/'ticker_ml'/'research.sqlite'
    if not journal.is_file() or not worker.is_file() or (worker.parent/'PAUSE').exists():
        raise AwaitingEvidence('Waiting for review sources')
    report = brain_memory.review_queue(root,day)
    if not report['available']:
        raise AwaitingEvidence('Review queue unavailable')
    counts = {h:dict(cases=0,miss_calls=0,ready=0,reviewed=0) for h in (5,10)}
    ready = set()
    with closing(sqlite3.connect(journal.resolve().as_uri()+'?mode=ro',uri=True)) as db, closing(
            sqlite3.connect(worker.resolve().as_uri()+'?mode=ro',uri=True)) as ml:
        for director,case,diagnosis,lesson in db.execute(
                'SELECT director,evidence,diagnosis,lesson FROM miss_cases WHERE matured<=?',(day,)):
            h = json.loads(case)['horizon']
            counts[h]['cases'] += 1
            counts[h]['miss_calls'] += _miss_cost(director,h,json.loads(diagnosis or 'null'),json.loads(lesson or 'null'))
        for role,asof,plan,obs,decision,failures in db.execute("""SELECT role,asof,plan,observation,reflection,failures
                FROM reviewed_sessions WHERE asof<=? AND json_extract(plan,'$.action.tool')='ml_trial'
                AND observation IS NOT NULL""",(day,)):
            plan,obs = json.loads(plan),json.loads(obs)
            a = plan['action']
            if not obs['registration']['gate']['allowed'] or not obs['result'].get('available'):
                continue
            _require(org.valid_ml_trial(role,a) and org.fingerprint(plan)==obs['registration']['identity'],
                     'Changed ML registration')
            code,h,f,v = (a[k] for k in ('code','horizon','family','variant'))
            row = ml.execute("""SELECT r.result FROM requests q LEFT JOIN runs r USING(day,code,h)
                WHERE q.role=? AND q.day=? AND q.code=? AND q.h=? AND q.family=? AND q.variant=?""",
                (role,asof,code,h,f,v)).fetchone()
            _require(row is not None,'No matching ML request')
            if not row[0]:
                _require(obs['result']['state']!='completed','Premature review')
                continue
            panel = json.loads(row[0])
            _require(panel.get('asof')==asof and panel.get('horizon')==h,'Wrong panel')
            trials = [t for t in panel['families'].get(f,{}).get('trials',[]) if t['variant']==v]
            if not trials or trials[0]['status']!='ok':
                _require(obs['result']['state']!='completed','Unsupported result reviewed')
                continue
            _require(len(trials)==1,'Duplicate variant')
            if decision and obs['result']['state']=='completed':
                _require(obs['result']['trial']==trials[0] and brain_memory.ml_measurement(a,asof,obs['result']),
                         'Review used different evidence')
                counts[h]['reviewed'] += 1
            elif failures<2:
                counts[h]['ready'] += 1
                ready.add((role,asof,code,h,f,v))
    queued = {(i['role'],i['asof'],i['code'],i['horizon'],i['family'],i['variant'])
              for i in report['items'] if i['state']=='ready'}
    _require(queued==ready and sum(c['miss_calls'] for c in counts.values())==report['miss_calls']
             and sum(c['reviewed'] for c in counts.values())==report['reviewed'],'Queue disagreement')
    return counts


def _controls(name):
    """Execute both positive and negative controls in memory before every replay."""
    if name=='reviews':
        diagnosis = dict(observed_miss='miss',hypothesis='possible confounder',uncertainty='one event')
        _require(_miss_cost('director',5,None,None)==2 and _miss_cost('ten_director',10,diagnosis,None)==1,
                 'Incorrect review reservation')
        try:
            _miss_cost('director',10,None,None)
        except ValueError:
            return
        raise ValueError('Accepted the wrong director')
    elif name=='dependency':
        sample = {'industry':(0,['sector_network']),'high_peer':(2,[])}
        blocked = _route(sample,{})
        _require(blocked==dict(blocked={'industry':['sector_network']},ready={}),
                 'Unrelated filter blocked')
        sample['industry'] = 1,[]
        _require(_route(sample,blocked['blocked'])['ready']==blocked['blocked'],'Lost dependency owner')
    elif name=='capture':
        now = dt.datetime(2026,6,2,16,tzinfo=ZONE)
        _require([_window('2026-06-02',now,b) for b in (True,False)]==['captured','missing']
                 and _window('2026-06-02',now.replace(hour=14),False)=='waiting','Capture control failed')
    else:
        event = dict(code='SH600000',method='first',date='2026-06-01',end='2026-06-08',
                     hit=1,status='hit',qualifying_methods=2)
        key = (event['date'],event['code'],event['method'])
        pending = ('2026-06-08',event['code'],event['method'])
        expected = {key:(event['end'],2),pending:(None,0)}
        _require(_attribute(expected,[event])=={('SH600000','first',True):[1,1]},'Wrong attribution')
        for invalid in (event,dict(event,date=pending[0],hit=0,status='no_entry',qualifying_methods=0)):
            try:
                _attribute(expected,[event,invalid])
            except ValueError:
                continue
            raise ValueError('Accepted a duplicate or pending result')


def _review(root,day,now,ticket,folder,replays):
    program = _compile(ticket)
    report = dict(post=ticket['post'],state='manual review',policy=None,
                  reason='Outside the approved monitor catalog')
    if not program:
        return report
    name = report['policy'] = program['policy']
    path = folder/'programs'/(program['request']+'.json')
    previous = ticket.get('trial',{})
    report['program'] = path.name
    try:
        if not path.exists() and 'program' not in previous:
            write(path,program)
        stored = org.read(path)
        _require(org.fingerprint(stored)==org.fingerprint(program),'Program changed or removed')
        program = stored
        _controls(name)
        results = {}
        for h in program['horizons']:
            if name=='reviews':
                if 'reviews' not in replays:
                    replays['reviews'] = _reviews(root,day)
                result = replays['reviews'][h]
            elif name=='dependency':
                prior = previous.get('results',{}).get(str(h),{})
                result = _dependencies(root,day,h,prior)
            elif name=='capture':
                result = _capture(root,day,h,now)
            else:
                if h not in replays:
                    replays[h] = _replay(root,day,h)
                result,groups = replays[h]
                if name=='agreement':
                    result = _agreement(root,h,groups)
            results[str(h)] = result
        report.update(state='active',reason='Controls and current replay passed',results=results,
                      evidence_asof=day)
    except (AwaitingEvidence,FileNotFoundError,sqlite3.OperationalError):
        report.update(state='awaiting evidence',reason='Current replay inputs unavailable')
    except (KeyError,TypeError,ValueError,RuntimeError,AttributeError,OSError,sqlite3.Error,csv.Error):
        report.update(state='reverted',reason='Program integrity, control or replay discrepancy')
    if 'results' not in report and previous.get('results'):
        report['results'] = previous['results']
        report['evidence_asof'] = previous.get('evidence_asof')
    return report


def _notify(db,day,report):
    if report.get('policy') not in ('dependency','capture'):
        return
    for h,result in report['results'].items():
        notes = []
        for name,owners in result.get('ready',{}).items():
            owners = sorted(set(owners)&set(board.ROLES)-board.PRIVATE)
            if owners:
                notes.append(' '.join('@'+who for who in owners)+f' · {name} input restored')
        if result.get('window') in ('missing','expired'):
            remedy = ('Check the close pipeline now.' if result['window']=='missing'
                      else 'Investigate missing close. Never backfill a prospective call.')
            notes.append('@operations_manager · Forward capture absent. '+remedy)
        if notes:
            board.post(db,'operations_manager',day,'data-quality',
                f'{h} sessions · '+' | '.join(notes),'state/supervisor/engineering/summary.json',
                parent=report['post'])


def tick(root,day):
    """Revalidate finite research monitors without holding a board lock over replay."""
    folder = root/'state'/'supervisor'/'engineering'
    dbpath = root/'state'/'collaboration'/'messages.db'
    now = dt.datetime.now(ZONE)
    summary = dict(asof=day,research_only=True,updated=now.isoformat(),tickets=[])
    if dt.date.fromisoformat(day)>now.date() or org.snapshot(root/'out')!=day:
        raise ValueError('Engineering monitors require current market snapshots')
    with board.connect(dbpath) as db:
        rows = db.execute("""SELECT token,value FROM steps WHERE token LIKE 'improve/engineering/%'
                             ORDER BY rowid""").fetchall()
    replays,updates = {},[]
    for token,value in rows:
        ticket = json.loads(value)
        if ticket['day']>day or ticket.get('state') not in MANAGED:
            continue
        if token!='improve/engineering/'+improvement.org_hash(ticket['request']):
            continue
        report = _review(root,day,now,ticket,folder,replays)
        summary['tickets'].append(report)
        if ticket.get('trial')!=report or ticket['state']!=report['state']:
            ticket.update(state=report['state'],trial=report)
            updates.append((json.dumps(ticket,allow_nan=False),token,value,report))
    if updates:
        with board.connect(dbpath) as db:
            for updated,token,value,report in updates:
                changed = db.execute('UPDATE steps SET value=? WHERE token=? AND value=?',
                                     (updated,token,value))
                if changed.rowcount and report['state']=='active':
                    _notify(db,day,report)
    counts = Counter(item['state'] for item in summary['tickets'])
    summary.update(active=counts['active'],manual_review=counts['manual review'],
                   waiting=counts['awaiting evidence'],reverted=counts['reverted'])
    write(folder/'summary.json',summary)
    return summary
