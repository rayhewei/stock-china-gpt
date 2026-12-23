"""Local research board, trusted Python callers only. No network or trade operations."""
from contextlib import contextmanager
from pathlib import Path
import datetime as dt
import json
import re
import sqlite3
import time
import organization as org

HOME = Path(__file__).resolve().parents[1]
STATE = HOME/'state'/'collaboration'
DB = STATE/'messages.db'
CHANNELS = ('research-findings','new-hypotheses','cross-team-collaboration','contradictions',
            'failure-analysis','experiment-requests','market-regimes','candidate-stocks',
            'data-quality','peer-review','supervisor-directives','knowledge-base')
ROLES = {role:team for team,names in org.TEAMS.items() for role in names.split()}
PRIVATE = set(org.AUDITS)|{'vision_auditor'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS posts(
 id INTEGER PRIMARY KEY, stamp INTEGER NOT NULL, asof TEXT NOT NULL, channel TEXT NOT NULL,
 author TEXT NOT NULL, parent INTEGER REFERENCES posts(id), body TEXT NOT NULL,
 evidence TEXT NOT NULL, token TEXT UNIQUE NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(body,author,channel);
CREATE TRIGGER IF NOT EXISTS index_post AFTER INSERT ON posts BEGIN
 INSERT INTO search(rowid,body,author,channel) VALUES(new.id,new.body,new.author,new.channel);
END;
CREATE TABLE IF NOT EXISTS mentions(post INTEGER REFERENCES posts(id), role TEXT, PRIMARY KEY(post,role));
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY, token TEXT UNIQUE NOT NULL, asof TEXT, request INTEGER REFERENCES posts(id),
 priority INTEGER, plan TEXT, status TEXT, changed INTEGER, attempts INTEGER DEFAULT 0, result TEXT);
CREATE TABLE IF NOT EXISTS steps(token TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS stats(name TEXT PRIMARY KEY, total INTEGER);
"""


@contextmanager
def connect(path=None):
    path = path or DB
    path.parent.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(path,timeout=12)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        if not db.execute('PRAGMA user_version').fetchone()[0]:
            db.executescript(SCHEMA+'PRAGMA user_version=1;')
        with db:
            yield db
    finally:
        db.close()


def count(db,key):
    db.execute('INSERT INTO stats VALUES(?,1) ON CONFLICT(name) DO UPDATE SET total=total+1',(key,))


def post(db,role,day,channel,body,evidence,parent=None):
    if channel not in CHANNELS:
        from .improvement import get
        if role not in get(db,'channel/'+channel,[]):
            raise PermissionError('Unassigned channel')
    if role not in ROLES:
        raise PermissionError('Invalid role or channel')
    if channel=='supervisor-directives' and ROLES[role]!='management':
        raise PermissionError('Management only')
    if channel=='knowledge-base' and role!='meta_learning':
        raise PermissionError('Consolidation only')
    if channel=='peer-review' and role not in PRIVATE:
        raise PermissionError('Audit channel')
    dt.date.fromisoformat(day)
    if not body.strip() or len(body)>4000 or not evidence.strip() or len(evidence)>300:
        raise ValueError('Invalid post or missing evidence')
    if parent is not None and not db.execute('SELECT 1 FROM posts WHERE id=? AND asof<=?',(parent,day)).fetchone():
        raise ValueError('Unknown or future parent')
    token = org.fingerprint([role,day,channel,parent,' '.join(body.lower().split())])
    row = db.execute('INSERT OR IGNORE INTO posts(stamp,asof,channel,author,parent,body,evidence,token) VALUES(?,?,?,?,?,?,?,?)',
                     (int(time.time()),day,channel,role,parent,body,evidence,token))
    if not row.rowcount:
        return db.execute('SELECT id FROM posts WHERE token=?',(token,)).fetchone()[0]
    for name in (set(re.findall(r'@(\w+)',body)) & ROLES.keys())-PRIVATE:
        db.execute('INSERT INTO mentions VALUES(?,?)',(row.lastrowid,name))
    return row.lastrowid


def thread(db,post_id):
    return [dict(r) for r in db.execute("""WITH RECURSIVE ancestors(id,parent) AS
        (SELECT id,parent FROM posts WHERE id=? UNION ALL
         SELECT p.id,p.parent FROM posts p JOIN ancestors a ON p.id=a.parent),
        replies(id) AS (SELECT id FROM ancestors WHERE parent IS NULL UNION ALL
         SELECT p.id FROM posts p JOIN replies r ON p.parent=r.id)
        SELECT * FROM posts WHERE id IN replies ORDER BY id""",(post_id,))]


def search(db,q='',channel='',day='9999-12-31',limit=60):
    terms = re.findall(r'\w+',q.lower())[:12]
    clause = 'asof<=? AND (length(?)=0 OR channel=?)'
    args = [day,channel,channel]
    if not terms:
        rows = db.execute('SELECT * FROM posts WHERE '+clause+' ORDER BY id DESC LIMIT ?',(*args,limit))
        return [dict(r) for r in rows]
    fts = ' OR '.join('"'+t+'"' for t in terms)
    ids = db.execute('SELECT rowid FROM search WHERE search MATCH ? AND rowid IN (SELECT id FROM posts WHERE '+clause+') ORDER BY rank LIMIT 300',(fts,*args))
    lex = {r[0]:1/(1+i/10) for i,r in enumerate(ids)}
    docs = [dict(r) for r in db.execute('SELECT * FROM posts WHERE '+clause+' ORDER BY id DESC LIMIT 400',args)]
    seen = {d['id'] for d in docs}
    extra = list(lex.keys()-seen)
    if extra:
        docs += [dict(r) for r in db.execute('SELECT * FROM posts WHERE id IN ('+','.join('?'*len(extra))+')',extra)]
    if not docs:
        return []
    from .knowledge import similarity
    scores = similarity(q,[d['author']+' '+d['channel']+' '+d['body'] for d in docs])
    ranked = sorted(((lex.get(d['id'],0)+s,d) for s,d in zip(scores,docs)),key=lambda x:-x[0])
    return [d for s,d in ranked if s>.13][:limit]


def brief(role,question,day):
    if role not in ROLES or role in PRIVATE or role in ('market','research_explorer') or not DB.exists():
        return []
    with connect() as db:
        direct = db.execute('SELECT p.* FROM posts p JOIN mentions m ON p.id=m.post WHERE role=? AND asof<=? ORDER BY id DESC LIMIT 2',(role,day))
        from .improvement import routed
        docs = routed(db,role,day)+[dict(r) for r in direct]+search(db,role+' '+question[:160],day=day,limit=7)
        chosen = {}
        for r in docs:
            if r['author']!=role:
                chosen[r['id']] = dict(id=r['id'],asof=r['asof'],author=r['author'],body=r['body'][:350],source=r['evidence'])
        return list(chosen.values())[:3]


def metrics():
    if not DB.exists():
        return {}
    with connect() as db:
        totals = dict(db.execute("SELECT name,total FROM stats WHERE name NOT LIKE 'attempt/%'"))
        totals['completed_discussions'] = db.execute("SELECT count(*) FROM steps WHERE token LIKE '%/complete'").fetchone()[0]
        totals['recent_results'] = []
        for item in db.execute("SELECT id,result,asof FROM tasks WHERE status='done' ORDER BY id DESC LIMIT 3"):
            for horizon,r in json.loads(item['result']).items():
                arm = r['trials'][r['primary']]
                totals['recent_results'].append(dict(task=item['id'],asof=item['asof'],horizon=horizon,filters=r['primary'],
                    precision=arm['full']['precision'],calls=arm['full']['n'],wins=arm['full']['wins'],
                    coverage=arm['coverage'],exploratory=True,change95=r['trials']['breakout'].get('change95')))
        totals.update(posts=db.execute('SELECT count(*) FROM posts').fetchone()[0],
                      mentions=db.execute('SELECT count(*) FROM mentions').fetchone()[0],
                      authors=db.execute('SELECT count(distinct author) FROM posts').fetchone()[0],
                      experiments=dict(db.execute('SELECT status,count(*) FROM tasks GROUP BY status')),
                      latest_close=db.execute('SELECT max(asof) FROM posts').fetchone()[0])
        return totals
