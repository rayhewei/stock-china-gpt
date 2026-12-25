"""Private, resumable research journals. Never use these records as validation votes."""
from contextlib import contextmanager
import datetime as dt
import json
import sqlite3
import time
import uuid

from collaboration import board
import organization


ZONE = dt.timezone(dt.timedelta(hours=8))
DAILY_LIMIT = 88  # Shared call budget. Oldest completed close rotates first across all 48 roles.
WEB = {'market', 'research_explorer'}
PRIORITY = ('director', 'ten_director', 'chief_supervisor', 'failure_analyst',
            'regime_analyst', 'sector_network', 'research_architect', 'forward_auditor', 'ml_director')
ORDER = tuple(dict.fromkeys((*PRIORITY, *board.ROLES)))
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  role TEXT, asof TEXT, model TEXT, plan TEXT, observation TEXT, reflection TEXT,
  failures INTEGER DEFAULT 0, error TEXT, retry REAL DEFAULT 0,
  owner TEXT, expires REAL DEFAULT 0, posted INTEGER,
  PRIMARY KEY(role,asof));
CREATE TABLE IF NOT EXISTS calls(
  day TEXT, role TEXT, asof TEXT, stage TEXT, stamp REAL);
CREATE INDEX IF NOT EXISTS daily_count ON calls(day);
CREATE TABLE IF NOT EXISTS cooldown(id INTEGER PRIMARY KEY, until REAL);
"""


def home(root):
    return root/'state'/'brains'


@contextmanager
def connect(root):
    folder = home(root)
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder/'research.db', timeout=8)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA journal_mode=WAL')
        if not db.execute('PRAGMA user_version').fetchone()[0]:
            db.executescript(SCHEMA+'PRAGMA user_version=1;')
        db.execute("""CREATE TABLE IF NOT EXISTS miss_cases(
            id TEXT PRIMARY KEY,evidence TEXT,matured TEXT,director TEXT,
            diagnosis TEXT,lesson TEXT,model TEXT,updated REAL,error TEXT,
            retry REAL DEFAULT 0,owner TEXT,expires REAL DEFAULT 0)""")
        with db:
            yield db
    finally:
        db.close()


def used(db, now):
    today = dt.datetime.fromtimestamp(now, ZONE).date().isoformat()
    return db.execute('SELECT count(*) FROM calls WHERE day=?', (today,)).fetchone()[0]


def paused(root, now, db=None):
    if (home(root)/'PAUSE').exists():
        return True
    if organization.read(root/'state'/'supervisor'/'quota.json').get('retry_after', 0)>now:
        return True
    if db is None and (home(root)/'research.db').exists():
        with connect(root) as local:
            return paused(root, now, local)
    return db is not None and bool(db.execute('SELECT 1 FROM cooldown WHERE until>?', (now,)).fetchone())


def claim(root, day, model, role=None):
    """Serialize LLM work and rotate by oldest completed close, including after quota exhaustion."""
    if role is not None and role not in board.ROLES:
        raise ValueError('Unknown role')
    now = time.time()
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        if paused(root, now, db):
            return 'paused'
        if used(db, now)>=DAILY_LIMIT:
            return 'budget'
        if db.execute('SELECT 1 FROM sessions WHERE expires>?', (now,)).fetchone():
            return 'busy'
        if db.execute('SELECT 1 FROM miss_cases WHERE expires>?',(now,)).fetchone():
            return 'busy'
        if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='challenges'").fetchone()
                and db.execute('SELECT 1 FROM challenges WHERE until>?',(now,)).fetchone()):
            return 'busy'
        # A killed worker still spent its attempt. A stored observation can be reviewed
        # on a later close without replaying the experiment on different data.
        db.execute("""UPDATE sessions SET owner=NULL, expires=0, failures=failures+1,
                   error='Interrupted' WHERE owner IS NOT NULL""")
        previous = dict(db.execute("""SELECT role,max(asof) FROM sessions
                        WHERE reflection IS NOT NULL GROUP BY role"""))
        score = organization.read(root/'state'/'supervisor'/'portfolio.json')
        priority = score.get('allocation',[]) if score.get('asof')==day else []
        if len(priority)!=len(ORDER) or set(priority)!=set(ORDER):
            priority = ORDER
        roster = [role] if role else sorted(priority, key=lambda r: previous.get(r, ''))
        for name in roster:
            row = db.execute("""SELECT * FROM sessions WHERE role=? AND asof<=?
                AND reflection IS NULL AND observation IS NOT NULL AND failures<2
                ORDER BY asof LIMIT 1""", (name, day)).fetchone()
            if not row:
                if previous.get(name, '')>=day:
                    continue
                db.execute('INSERT OR IGNORE INTO sessions(role,asof,model) VALUES(?,?,?)',
                           (name, day, model))
                row = db.execute('SELECT * FROM sessions WHERE role=? AND asof=?', (name, day)).fetchone()
            if row['retry']>now or row['failures']>=2 or row['reflection']:
                continue
            key = uuid.uuid4().hex
            db.execute('UPDATE sessions SET owner=?,expires=? WHERE role=? AND asof=?',
                       (key, now+600, name, row['asof']))
            return dict(row, owner=key)
        return 'idle'


class Expired(RuntimeError):
    pass


def _update(db, job, fields, params=()):
    changed = db.execute('UPDATE sessions SET '+fields+' WHERE role=? AND asof=? AND owner=? AND expires>?',
                         (*params, job['role'], job['asof'], job['owner'], time.time()))
    if not changed.rowcount:
        raise Expired('Expired research session')


def charge(root, job, stage):
    now = time.time()
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        if paused(root, now, db) or used(db, now)>=DAILY_LIMIT:
            _update(db, job, 'owner=NULL,expires=0')
            return False
        _update(db, job, 'expires=?', (now+600,))
        db.execute('INSERT INTO calls VALUES(?,?,?,?,?)',
                   (dt.datetime.fromtimestamp(now, ZONE).date().isoformat(), job['role'],
                    job['asof'], stage, now))
        return True


def save(root, job, stage, data):
    if stage not in ('plan', 'observation', 'reflection'):
        raise ValueError('Unknown checkpoint')
    encoded = json.dumps(data, allow_nan=False, ensure_ascii=False)
    release = ',owner=NULL,expires=0' if stage=='reflection' else ''
    with connect(root) as db:
        _update(db, job, stage+'=?,error=NULL,failures=0,retry=0'+release, (encoded,))
    job[stage] = encoded


def preregister(root, job, plan, gate):
    """Pin the actual hypothesis and policy check before any tool accesses labels."""
    identity = organization.fingerprint(plan)
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        _update(db, job, 'expires=?', (time.time()+600,))
        db.execute("""CREATE TABLE IF NOT EXISTS registrations(
                    role TEXT,asof TEXT,identity TEXT,stamp REAL,gate TEXT,
                    PRIMARY KEY(role,asof))""")
        db.execute('INSERT OR IGNORE INTO registrations VALUES(?,?,?,?,?)',
                   (job['role'],job['asof'],identity,time.time(),json.dumps(gate,allow_nan=False)))
        row = db.execute('SELECT * FROM registrations WHERE role=? AND asof=?',
                         (job['role'],job['asof'])).fetchone()
        if identity!=row['identity']:
            raise ValueError('Registered plan changed')
        return dict(identity=identity,stamp=row['stamp'],gate=json.loads(row['gate']))


def fail(root, job, exc):
    limited = any(s in str(exc).lower() for s in ('usage limit','rate limit','quota','429'))
    retry = time.time()+(3600 if limited else 900)
    with connect(root) as db:
        _update(db, job, 'failures=failures+?,error=?,retry=?,owner=NULL,expires=0',
                (int(not limited), 'quota' if limited else type(exc).__name__, retry))
        if limited:
            db.execute('INSERT OR REPLACE INTO cooldown VALUES(1,?)', (retry,))


def defer_for_quota(root):
    """Protect primary assignments even if quota ran out outside the manager."""
    with connect(root) as db:
        db.execute('INSERT OR REPLACE INTO cooldown VALUES(1,?)', (time.time()+3600,))


def findings(root, day):
    """Bounded cross-team measurements for the chief, including rejected results."""
    if not (home(root)/'research.db').exists():
        return []
    result = []
    with connect(root) as db:
        rows = db.execute("""SELECT role,asof,plan,observation,reflection FROM sessions
            WHERE asof<=? AND reflection IS NOT NULL ORDER BY asof DESC,rowid DESC LIMIT 80""", (day,))
        for row in rows:
            if row['role'] in board.PRIVATE:
                continue
            action = json.loads(row['plan'])['action']
            if action['tool']=='test':
                result.append(dict(role=row['role'], asof=row['asof'], test=action['spec'],
                    measurement=json.loads(row['observation'])['summary'],
                    decision=json.loads(row['reflection'])['decision']))
                if len(result)==4:
                    break
    return result


def recall(root, role, day, limit=2):
    """Read only this identity's completed work through the requested close."""
    if role not in board.ROLES or not (home(root)/'research.db').exists():
        return []
    with connect(root) as db:
        rows = db.execute("""SELECT asof,plan,observation,reflection FROM sessions
            WHERE role=? AND asof<=? AND reflection IS NOT NULL ORDER BY asof DESC LIMIT ?""",
            (role, day, limit))
        return [dict(asof=r['asof'], plan=json.loads(r['plan']),
                     evidence=json.loads(r['observation'])['summary'],
                     **json.loads(r['reflection'])) for r in rows]


def status(root, model):
    now = time.time()
    data = dict(roles=[], calls_today=0, budget=DAILY_LIMIT, model=model, paused=paused(root, now))
    latest, totals = {}, {}
    if (home(root)/'research.db').exists():
        with connect(root) as db:
            data.update(calls_today=used(db, now), paused=paused(root, now, db))
            for r in db.execute("""SELECT s.* FROM sessions s JOIN
                    (SELECT role,max(asof) AS asof FROM sessions GROUP BY role)
                    USING(role,asof)"""):
                latest[r['role']] = dict(r)
            totals = dict(db.execute('SELECT role,count(reflection) FROM sessions GROUP BY role'))
    for role, team in board.ROLES.items():
        row = latest.get(role, {})
        state = ('waiting' if not row else 'complete' if row['reflection'] else
                 'failed' if row['failures']>=2 else 'retry' if row['error'] else
                 'review' if row['observation'] else 'testing' if row['plan'] else 'planning')
        private = role in board.PRIVATE
        plan = {} if private else json.loads(row.get('plan') or '{}')
        snapshot = {} if private else json.loads(row.get('observation') or '{}')
        notes = {} if private else json.loads(row.get('reflection') or '{}')
        data['roles'].append(dict(role=role, team=team, private=private, state=state,
            completed=totals.get(role, 0), asof=row.get('asof'), goal=plan.get('goal'),
            measurement=snapshot.get('summary'), expected=plan.get('expected'), falsifier=plan.get('falsifier'),
            lesson=notes.get('lesson'), next=notes.get('next'), decision=notes.get('decision')))
    return data
