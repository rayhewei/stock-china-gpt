"""Local board assignments backed by the owner's frozen plans and observations."""
from contextlib import contextmanager
import datetime as dt
import json
import sqlite3
import time

import brain_memory as memory
from . import board


PROMPT = """
If questions contains a relevant handoff, include one optional extra key "assignment"
with {"id":<integer from questions>,"decision":"accept","reason":"how this action answers it"}.
Accept only when this exact action addresses that request. Use "decline" and give the reason
if the request cannot be performed in your remit. The decision and reason go on the local
thread. No mentions or private material. Omit assignment if no handoff is being addressed."""

DUE_DAYS = 3
SCHEMA = """CREATE TABLE IF NOT EXISTS assignments(
    id INTEGER PRIMARY KEY REFERENCES posts(id), asof TEXT, author TEXT, owner TEXT,
    question TEXT, action TEXT, due TEXT, accepted TEXT, closed TEXT,
    outcome TEXT, result TEXT, evidence TEXT, reply INTEGER REFERENCES posts(id),
    escalated TEXT, escalation INTEGER REFERENCES posts(id))"""


def _eligible(role):
    return role in board.ROLES and role not in board.PRIVATE | memory.WEB | {'experiment'}


def validate(role, value):
    if value is None:
        return None
    if (not _eligible(role) or type(value) is not dict or set(value)!={'id','decision','reason'}
            or type(value['id']) is not int or not 0<value['id']<2**63
            or value['decision'] not in ('accept','decline')
            or not isinstance(value['reason'],str) or not 8<=len(value['reason'].strip())<=450
            or '@' in value['reason']):
        raise ValueError('Invalid handoff response')
    return dict(value, reason=' '.join(value['reason'].split()))


def _path(root):
    return root/'state'/'collaboration'/'messages.db'


@contextmanager
def _read(path):
    if not path.exists():
        yield None
        return
    db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=8)
    db.row_factory = sqlite3.Row
    try:
        yield db
    finally:
        db.close()


def _ready(db):
    return db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='assignments'").fetchone()


def inbox(root, day, role):
    if not _eligible(role):
        return []
    with _read(_path(root)) as db:
        if not _ready(db):
            return []
        rows = db.execute("""SELECT id,author,question,action,due,accepted FROM assignments
            WHERE owner=? AND asof<=? AND (closed IS NULL OR closed>?) ORDER BY due,id LIMIT 3""",
            (role, day, day))
        return [dict(id=r['id'], author=r['author'], question=r['question'], action=json.loads(r['action']),
                     due=r['due'], state='accepted' if r['accepted'] and r['accepted']<=day else 'open')
                for r in rows]


def check(root, day, role, plan):
    response = validate(role, plan.get('assignment'))
    if response and response['id'] not in {item['id'] for item in inbox(root, day, role)}:
        raise ValueError('Unknown, closed or unassigned handoff')


def _import(db, journals, day):
    # Only the trusted share() path can issue work. Board mentions alone have no authority.
    requests = db.execute("""SELECT p.* FROM posts p LEFT JOIN assignments a ON a.id=p.id
        WHERE a.id IS NULL AND p.asof<=? AND p.channel='cross-team-collaboration'
          AND p.parent IS NULL AND p.evidence LIKE 'state/brains/research.db#%'""", (day,))
    for post in requests.fetchall():
        author, start = post['author'], post['asof']
        if (author not in board.ROLES or author in board.PRIVATE or author=='experiment'
                or post['evidence']!=f'state/brains/research.db#{author}/{start}'):
            continue
        origin = journals.execute("""SELECT plan,reflection FROM sessions
            WHERE role=? AND asof=? AND posted=? AND reflection IS NOT NULL AND observation IS NOT NULL""",
            (author,start,post['id'])).fetchone()
        if not origin:
            continue
        notes = json.loads(origin['reflection'])
        owner, question = notes.get('recipient'), notes.get('next')
        if (not _eligible(owner) or author==owner or not isinstance(question,str) or '@' in question
                or not post['body'].startswith(f'@{owner} Exploratory follow-up from {author}. {question}\n')):
            continue
        created = dt.datetime.fromtimestamp(post['stamp'], memory.ZONE).date()
        due = max(dt.date.fromisoformat(start),created)+dt.timedelta(days=DUE_DAYS)
        db.execute("""INSERT INTO assignments(id,asof,author,owner,question,action,due)
                      VALUES(?,?,?,?,?,?,?)""",(post['id'],start,author,owner,question,
                      json.dumps(json.loads(origin['plan'])['action']),due.isoformat()))


def _measurement(action, day, observation):
    """Verify the actual action, close and outcome. Text claiming success is insufficient."""
    result = observation.get('result',{})
    summary = observation.get('summary',{})
    if result.get('asof')!=day or summary.get('available') is False or result.get('available') is False:
        return
    if action['tool']=='test' and result.get('action')==action['spec']:
        score = result.get('full',{})
        n, wins = score.get('n'), score.get('wins')
        if (summary.get('full')==score and type(n) is int and n>0
                and type(wins) is int and 0<=wins<=n):
            return f"{action['spec']['horizon']} sessions, {wins}/{n} historical calls"
    elif (action['tool']=='ml_trial' and result.get('available') is True
          and result.get('source')=='ticker_ml' and result.get('state')=='completed'
          and result.get('horizon')==str(action['horizon'])
          and all(result.get(k)==action[k] for k in ('code','family','variant'))):
        trial = result.get('trial',{})
        score = trial.get('validation',{})
        n,wins = score.get('n'),score.get('wins')
        if (trial.get('status')=='ok' and trial.get('variant')==action['variant']
                and type(n) is int and n>0 and type(wins) is int and 0<=wins<=n):
            return (f"{action['code']} {action['family']} v{action['variant']}, "
                    f"{action['horizon']} sessions, {wins}/{n} validation calls")
    elif (action['tool']=='inspect' and result.get('available') is True and result.get('data')
          and result.get('source')==action['source'] and result.get('horizon')==str(action['horizon'])):
        if action['source']=='forward' and not any((m.get('n') or 0)>0 for m in
                result['data'].get('most_settled',{}).values()):
            return
        if action['source']=='ticker_ml' and not result['data'].get('examples'):
            return
        return f"{action['source']} report, {action['horizon']} sessions"


def _respond(db, journals, task, day):
    # Replaying the journal covers interruption on either side of the cross-DB checkpoint.
    owner, key = task['owner'], task['id']
    jobs = journals.execute("""SELECT asof,plan,observation,reflection FROM sessions
        WHERE role=? AND asof BETWEEN ? AND ? AND plan IS NOT NULL
        AND json_extract(plan,'$.assignment.id')=? ORDER BY asof""",
        (owner,task['asof'],day,key))
    accepted = task['accepted']
    for job in jobs:
        plan, close = json.loads(job['plan']), job['asof']
        try:
            reply = validate(owner, plan.get('assignment'))
        except ValueError:
            continue
        if not reply or reply['id']!=key:
            continue
        source = f'state/brains/research.db#{owner}/{close}'
        if reply['decision']=='decline':
            outcome, result = 'declined', reply['reason']
        else:
            if not accepted:
                accepted = close
                pid = board.post(db,owner,close,'cross-team-collaboration',
                                 'Accepted. '+reply['reason'],source,key)
                db.execute('UPDATE assignments SET accepted=?,reply=? WHERE id=?',(close,pid,key))
            if not job['observation'] or not job['reflection']:
                continue
            decision = json.loads(job['reflection']).get('decision')
            measured = _measurement(plan['action'],close,json.loads(job['observation']))
            if decision not in ('replicate','revise','retire') or not measured:
                continue
            outcome, result = 'completed', f'{measured}. Research decision — {decision}.'
        pid = board.post(db,owner,close,'cross-team-collaboration',
                         outcome.capitalize()+'. '+result,source,key)
        db.execute("""UPDATE assignments SET closed=?,outcome=?,result=?,evidence=?,reply=?
                      WHERE id=?""",(close,outcome,result,source,pid,key))
        return True
    return False


def _today():
    return dt.datetime.fromtimestamp(time.time(),memory.ZONE).date().isoformat()


def sync(root, day):
    """Reconcile local assignments and escalate each unresolved deadline once."""
    if _path(root).exists():
        with _read(memory.home(root)/'research.db') as journals, board.connect(_path(root)) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute(SCHEMA)
            if journals is not None:
                _import(db,journals,day)
            tasks = db.execute('SELECT * FROM assignments WHERE asof<=? AND closed IS NULL',(day,))
            today = _today()
            for task in tasks.fetchall():
                if journals is not None and _respond(db,journals,task,day):
                    continue
                if task['due']<today and not task['escalation']:
                    text = (f"Overdue handoff #{task['id']} for {task['owner']}, due {task['due']}. "
                            "@chief_supervisor review priority and blockers.")
                    pid = board.post(db,'operations_manager',day,'supervisor-directives',
                                     text,'post/'+str(task['id']),task['id'])
                    db.execute('UPDATE assignments SET escalation=?,escalated=? WHERE id=?',
                               (pid,day,task['id']))
    return summary(root,day)


def summary(root, day, since=None):
    """Counts by originating close. Only measured completions credit the sender for adoption."""
    counts = dict(open=0,accepted=0,completed=0,declined=0,overdue=0)
    roles = {}
    items = []
    today = _today()
    with _read(_path(root)) as db:
        if _ready(db):
            rows = db.execute("""SELECT * FROM assignments WHERE asof BETWEEN ? AND ?
                ORDER BY (closed IS NOT NULL AND closed<=?),due,id DESC""",(since or '',day,day))
            for r in rows:
                for role in (r['owner'],r['author']):
                    roles.setdefault(role,dict(assigned=0,accepted=0,completed=0,declined=0,
                                               overdue=0,sent=0,adopted=0))
                sender, owner = roles[r['author']],roles[r['owner']]
                sender['sent'] += 1
                owner['assigned'] += 1
                accepted = r['accepted'] if (r['accepted'] or '')<=day else None
                closed = r['closed'] if (r['closed'] or '')<=day else None
                state = r['outcome'] if closed else 'accepted' if accepted else 'open'
                overdue = not closed and r['due']<today
                counts[state] += 1
                counts['overdue'] += int(overdue)
                owner['accepted'] += int(bool(accepted))
                owner['overdue'] += int(overdue)
                if closed:
                    owner[state] += 1
                    sender['adopted'] += int(state=='completed')
                if len(items)<40:
                    items.append(dict(id=r['id'],asof=r['asof'],author=r['author'],owner=r['owner'],
                        question=r['question'],state=state,due=r['due'],accepted=accepted,closed=closed,
                        evidence=r['evidence'] if closed else None,result=r['result'] if closed else None,
                        reply=r['reply'] if closed or (accepted and not r['closed']) else None,
                        overdue=overdue,escalation=r['escalation'] if (r['escalated'] or '')<=day else None))
    return dict(counts=counts,items=items,by_role=roles)
