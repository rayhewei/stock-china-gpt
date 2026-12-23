"""Dependency-aware local research dispatch and measured resource use."""
import datetime as dt
import json
import os
import sqlite3
import time
import traceback
import uuid
from contextlib import closing, contextmanager

PREREQUISITES = {'ten':('failure',), 'validation':('ten',),
                 'synthesis':('quant','candles','discovery')}
DEFAULT = ('failure','ten','validation','alternative','quant','candles','discovery','synthesis','vision')


@contextmanager
def worker(root):
    """An OS-backed SQLite writer lock survives the launcher and releases on process exit.

    Use a dedicated empty database so a long research run never blocks journal/board I/O.
    """
    path = root/'state'/'supervisor'/'research-worker.db'
    path.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path,timeout=.5)) as db:
        try:
            db.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
                raise
            yield False
        else:
            yield True


def busy(root):
    with worker(root) as acquired:
        return not acquired


def order(priority):
    # Promotion reviews never yield to discretionary work. Keep the veto panel
    # immediately after the ten-session trial if it is selected first.
    result = ['promotion']
    def schedule(track):
        for parent in PREREQUISITES.get(track,()):
            schedule(parent)
        if track not in result:
            result.append(track)
    if priority in DEFAULT:
        schedule(priority)
        if priority=='ten':
            schedule('validation')
    for name in DEFAULT:
        schedule(name)
    return result


def write(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf8')
    os.replace(tmp,path)


@contextmanager
def measure(root, role, kind):
    """Log elapsed wall time and counts only. Never store a prompt, vote or model answer."""
    start, clock = time.time(), time.monotonic()
    outcome = 'ok'
    try:
        yield
    except Exception as exc:
        outcome = 'quota' if 'usage limit' in str(exc).lower() else type(exc).__name__
        raise
    finally:
        try:
            path = root/'state'/'supervisor'/'usage.db'
            path.parent.mkdir(parents=True,exist_ok=True)
            with closing(sqlite3.connect(path,timeout=4)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS usage (stamp REAL, role TEXT, kind TEXT, seconds REAL, outcome TEXT)')
                db.execute('INSERT INTO usage VALUES (?,?,?,?,?)',
                           (start,role,kind,round(time.monotonic()-clock,3),outcome))
        except (OSError,sqlite3.Error) as exc:
            print('Usage logging unavailable',type(exc).__name__,flush=True)


def run(api, plan, jobs):
    requested = plan.get('priority')
    path = api.HERE/'state'/'supervisor'/'dispatch'
    stamp = dt.datetime.now(api.SHANGHAI)
    receipt = dict(slot=api.SLOT.isoformat(),started=stamp.isoformat(),owner='operations_manager',
                   requested=requested,order=order(requested),runs=[],complete=False)
    record = path/(stamp.strftime('%Y-%m-%d-%H%M%S-%f')+'.json')
    def persist():
        write(record,receipt)
        write(path/'latest.json',receipt)
    failures = []
    persist()
    for name in receipt['order']:
        start = time.monotonic()
        row = dict(track=name,started=dt.datetime.now(api.SHANGHAI).isoformat(),state='started')
        receipt['runs'].append(row)
        persist()
        try:
            jobs[name]()
            row['state'] = 'returned'
        except Exception as exc:
            traceback.print_exc()
            failures.append(name)
            row.update(state='failed',error=type(exc).__name__)
            if 'usage limit' in str(exc).lower():
                receipt['deferred'] = 'quota'
                break
        finally:
            row['seconds'] = round(time.monotonic()-start,2)
            persist()
    receipt['complete'] = not failures
    receipt['unstarted'] = receipt['order'][len(receipt['runs']):]
    persist()
    return failures
