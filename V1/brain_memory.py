"""Private, resumable research journals. Never use these records as validation votes."""
from contextlib import closing, contextmanager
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
        # Legacy sessions may already have an abstention on a queue acknowledgement.
        # Attach a separate decision without replacing the old receipt or response.
        db.execute("""CREATE TABLE IF NOT EXISTS ml_reviews(
            role TEXT,asof TEXT,model TEXT,observation TEXT,reflection TEXT,stamp REAL,
            PRIMARY KEY(role,asof))""")
        db.execute("""CREATE VIEW IF NOT EXISTS reviewed_sessions AS
            SELECT s.rowid AS rowid,s.role,s.asof,s.plan,s.retry,s.failures,s.error,
                   COALESCE(m.observation,s.observation) AS observation,
                   COALESCE(m.reflection,s.reflection) AS reflection,m.stamp AS followup
            FROM sessions s LEFT JOIN ml_reviews m USING(role,asof)""")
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


def ml_measurement(action,day,result):
    """A completed, supported variant must carry its own validation counts."""
    if (action.get('tool')!='ml_trial' or result.get('state')!='completed'
            or result.get('available') is not True or result.get('asof')!=day
            or result.get('source')!='ticker_ml' or result.get('horizon')!=str(action['horizon'])
            or any(result.get(k)!=action[k] for k in ('code','family','variant'))):
        return False
    trial = result.get('trial') or {}
    metrics = trial.get('validation') or {}
    n,wins = metrics.get('n'),metrics.get('wins')
    return (trial.get('status')=='ok' and type(trial.get('variant')) is int
            and trial['variant']==action['variant'] and type(n) is int and n>0
            and type(wins) is int and 0<=wins<=n)


def ml_result(day,role,action,receipt):
    """Bind a worker receipt to a specific registered plan before passing it to the LLM."""
    ok = (organization.valid_ml_trial(role,action) and receipt.get('role')==role
          and receipt.get('asof')==day and receipt.get('available') is True
          and all(type(receipt.get(k)) is type(action[k]) and receipt[k]==action[k]
                  for k in ('code','family','variant','horizon')))
    result = dict(source='ticker_ml',role=role,asof=day,horizon=str(action['horizon']),
                  code=action['code'],family=action['family'],variant=action['variant'],
                  available=ok,state=receipt.get('state','unavailable'))
    if ok:
        result.update({k:receipt[k] for k in ('trial','selected','reason','revision','rolling','historical')
                       if k in receipt})
    return result


def _queue(root,day,db,now):
    """One pass through frozen jobs. Acknowledgements cannot consume review calls."""
    stats = dict(available=True,used=0,remaining=DAILY_LIMIT,reserved=0,miss_calls=0,
                 queued=0,ready=0,reviewed=0,expired=0,unavailable=0,paused=0,legacy=0,
                 unsupported=0,failed=0,non_ml_ready=0,items=[])
    ready,waiting,items = {},{},{}
    if db is None:
        return stats,ready
    stats['used'] = used(db,now)
    stats['remaining'] = max(0,DAILY_LIMIT-stats['used'])
    stats['miss_calls'] = db.execute("""SELECT COALESCE(SUM(CASE WHEN diagnosis IS NULL
        THEN 2 ELSE 1 END),0) FROM miss_cases WHERE lesson IS NULL AND matured<=?""",(day,)).fetchone()[0]
    # Before the first post-upgrade write, even the dashboard must work on the old schema.
    view = db.execute("SELECT 1 FROM sqlite_master WHERE name='reviewed_sessions'").fetchone()
    source = 'reviewed_sessions' if view else 'sessions'
    rows = db.execute('SELECT * FROM '+source+""" WHERE asof<=? AND observation IS NOT NULL
            AND (reflection IS NULL OR json_extract(plan,'$.action.tool')='ml_trial')
            ORDER BY asof,rowid""",(day,))
    for row in rows:
        role,close = key = (row['role'],row['asof'])
        plan = json.loads(row['plan'] or '{}')
        action = plan.get('action',{})
        if action.get('tool')!='ml_trial':
            if row['failures']<2:
                stats['non_ml_ready'] += 1
                ready[key] = None
            continue
        if not organization.valid_ml_trial(role,action):
            continue
        obs = json.loads(row['observation'])
        result = obs.get('result',{})
        pending = result.get('state') in ('queued','pending')
        legacy = bool(row['reflection'] and pending)
        item = dict(role=role,asof=close,legacy=legacy,state='unavailable',
                    **{k:action[k] for k in ('code','horizon','family','variant')})
        if ml_measurement(action,close,result) and row['reflection']:
            stats['reviewed'] += 1
            continue
        if row['reflection'] and not pending:
            continue
        items[key] = item
        if row['failures']>=2:
            item['state'] = 'failed'
        elif (root/'state'/'ticker_ml'/'PAUSE').exists():
            item['state'] = 'paused'
        elif pending:
            registered = obs.get('registration',{})
            if (registered.get('identity')==organization.fingerprint(plan)
                    and registered.get('gate',{}).get('allowed') is True
                    and result.get('source')=='ticker_ml' and result.get('available') is True
                    and result.get('asof')==close and result.get('role',role)==role
                    and result.get('horizon')==str(action['horizon'])
                    and all(result.get(k)==action[k] for k in ('code','family','variant'))):
                waiting[key] = action
        elif ml_measurement(action,close,result):
            item['state'] = 'ready'
            ready[key] = None
    if waiting:
        import ticker_ml
        for key,receipt in ticker_ml.lookups(root,day,waiting).items():
            role,close = key
            action = waiting[key]
            result = ml_result(close,role,action,receipt)
            if ml_measurement(action,close,result):
                items[key]['state'] = 'ready'
                ready[key] = result
            elif result['available'] and result['state'] in ('expired','queued'):
                items[key]['state'] = result['state']
            elif result['available'] and result['state'] in ('skipped','insufficient_support','error'):
                items[key]['state'] = 'unsupported'
    for item in items.values():
        stats[item['state']] += 1
        stats['legacy'] += int(item['legacy'])
    stats['items'] = list(items.values())
    stats['reserved'] = sum(stats[k] for k in ('miss_calls','ready','queued','non_ml_ready'))
    return stats,ready


def review_queue(root,day):
    """Read-only supervisor telemetry. Never claim a job or consume quota."""
    path = home(root)/'research.db'
    now = time.time()
    stats,_ = _queue(root,day,None,now)
    if path.is_file():
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
                db.row_factory = sqlite3.Row
                stats,_ = _queue(root,day,db,now)
        except (sqlite3.Error,ValueError,TypeError,KeyError,AttributeError):
            stats.update(available=False,remaining=0)
    return stats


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
        import oversight
        priority = oversight.prioritize(root,day,priority)
        roster = [role] if role else sorted(priority, key=lambda r: previous.get(r, ''))
        deployment = None
        if not role:
            try:
                import org_discovery
                roster,deployment = org_discovery.assign(root,day,roster,previous,now,db)
            except Exception:
                # A coordination fault must not prevent the normal rotation.
                pass
        stats,ready = _queue(root,day,db,now)
        if stats['remaining']<=stats['miss_calls']:
            return 'reserved'
        jobs = sorted((k for k in ready if k[0] in roster), key=lambda k:k[1])
        jobs.extend((name,None) for name in roster)
        ml_paused = (root/'state'/'ticker_ml'/'PAUSE').exists()
        for name,close in jobs:
            if ml_paused and name in organization.ML_ROLES:
                if role:
                    return 'paused'
                continue
            if close:
                row = db.execute('SELECT * FROM sessions WHERE role=? AND asof=?',(name,close)).fetchone()
            else:
                if previous.get(name, '')>=day:
                    continue
                row = db.execute('SELECT * FROM sessions WHERE role=? AND asof=?', (name, day)).fetchone()
                if row and (row['observation'] or row['reflection']):
                    continue
                needed = 1 if row and row['plan'] else min(2,DAILY_LIMIT)
                if stats['remaining']<stats['reserved']+needed:
                    if needed==1:
                        return 'reserved'
                    continue
                if not row:
                    db.execute('INSERT INTO sessions(role,asof,model) VALUES(?,?,?)',(name,day,model))
                    row = db.execute('SELECT * FROM sessions WHERE role=? AND asof=?',(name,day)).fetchone()
            if row['retry']>now or row['failures']>=2:
                continue
            key = uuid.uuid4().hex
            db.execute('UPDATE sessions SET owner=?,expires=? WHERE role=? AND asof=?',
                       (key, now+600, name, row['asof']))
            assigned = deployment if deployment and deployment['owner']==name and not close else None
            return dict(row, owner=key, through=day, receipt=ready.get((name,close)),
                        organization_trial=assigned,
                        legacy=bool(row['reflection']),review_model=model)
        if role:
            for item in stats['items']:
                if item['role']==role and item['asof']==day and item['state']!='ready':
                    return item['state']
        if stats['remaining']<stats['reserved']+min(2,DAILY_LIMIT):
            return 'reserved'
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
        stats,_ = _queue(root,job.get('through',job['asof']),db,now)
        needed = stats['reserved']+min(2,DAILY_LIMIT) if stage=='plan' else stats['miss_calls']+1
        if (paused(root,now,db) or stats['remaining']<needed
                or (job['role'] in organization.ML_ROLES and (root/'state'/'ticker_ml'/'PAUSE').exists())):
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
        if job.get('legacy'):
            if stage!='reflection' or not job.get('receipt'):
                raise ValueError('Legacy research is append-only')
            _update(db,job,'error=NULL,failures=0,retry=0'+release)
            db.execute('INSERT INTO ml_reviews VALUES(?,?,?,?,?,?)',
                       (job['role'],job['asof'],job['review_model'],job['observation'],encoded,time.time()))
        else:
            _update(db, job, stage+'=?,error=NULL,failures=0,retry=0'+release, (encoded,))
    job[stage] = encoded


def release(root,job):
    """Leave a frozen experiment open without charging a call or a failed attempt."""
    with connect(root) as db:
        _update(db,job,'owner=NULL,expires=0')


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
        rows = db.execute("""SELECT role,asof,plan,observation,reflection FROM reviewed_sessions
            WHERE asof<=? AND reflection IS NOT NULL ORDER BY asof DESC,rowid DESC LIMIT 80""", (day,))
        for row in rows:
            if row['role'] in board.PRIVATE:
                continue
            action = json.loads(row['plan'] or '{}').get('action',{})
            if not action:
                continue
            if action['tool']=='test':
                result.append(dict(role=row['role'], asof=row['asof'], test=action['spec'],
                    measurement=json.loads(row['observation'])['summary'],
                    decision=json.loads(row['reflection'])['decision']))
            elif action['tool']=='ml_trial':
                obs = json.loads(row['observation'] or '{}')
                if ml_measurement(action,row['asof'],obs.get('result',{})):
                    result.append(dict(role=row['role'],asof=row['asof'],test=action,
                        measurement=obs['summary'],decision=json.loads(row['reflection'])['decision']))
            if len(result)==4:
                break
    return result


def recall(root, role, day, limit=2):
    """Read only this identity's completed work through the requested close."""
    if role not in board.ROLES or not (home(root)/'research.db').exists():
        return []
    with connect(root) as db:
        rows = db.execute("""SELECT asof,plan,observation,reflection FROM reviewed_sessions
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
            for r in db.execute("""SELECT s.* FROM reviewed_sessions s JOIN
                    (SELECT role,max(asof) AS asof FROM reviewed_sessions GROUP BY role)
                    USING(role,asof)"""):
                latest[r['role']] = dict(r)
            totals = dict(db.execute("""SELECT role,count(reflection) FROM reviewed_sessions
                WHERE COALESCE(json_extract(observation,'$.result.state'),'') NOT IN ('pending','queued')
                GROUP BY role"""))
    day = organization.read(root/'out'/'summary.json').get('asof')
    pending = {(row['role'],row['asof']):row['state'] for row in
               (review_queue(root,day)['items'] if day else [])}
    for role, team in board.ROLES.items():
        row = latest.get(role, {})
        state = ('waiting' if not row else 'complete' if row['reflection'] else
                 'failed' if row['failures']>=2 else 'retry' if row['error'] else
                 'review' if row['observation'] else 'testing' if row['plan'] else 'planning')
        private = role in board.PRIVATE
        plan = {} if private else json.loads(row.get('plan') or '{}')
        snapshot = {} if private else json.loads(row.get('observation') or '{}')
        if snapshot.get('result',{}).get('state') in ('queued','pending') and state in ('complete','review'):
            state = pending.get((role,row['asof']),'awaiting_result')
        notes = {} if private else json.loads(row.get('reflection') or '{}')
        data['roles'].append(dict(role=role, team=team, private=private, state=state,
            completed=totals.get(role, 0), asof=row.get('asof'), goal=plan.get('goal'),
            measurement=snapshot.get('summary'), expected=plan.get('expected'), falsifier=plan.get('falsifier'),
            lesson=notes.get('lesson'), next=notes.get('next'), decision=notes.get('decision')))
    return data
