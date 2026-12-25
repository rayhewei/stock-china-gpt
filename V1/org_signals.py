"""Bounded public activity measurements for organizational research.

close_* partitions events by their market asof, independent of the wall-clock
day on which the agents ran. Other measures cover the last seven days or the
current outstanding queue. A call is an attempt, not evidence of completion.
close_distinct_tests counts completed, deduplicated board tasks by request close.
close_distinct_registrations_reviewed counts distinct allowed autonomous test
signatures with a subsequent reflection call started, regardless of its outcome.
No prompt, plan, post body, private vote, or investment result is read here.
"""
from collections import Counter
from contextlib import closing
import datetime as dt
import json
import math
from pathlib import Path
import sqlite3

from collaboration import board

ZONE = dt.timezone(dt.timedelta(hours=8))
WEEK = 7*86400
PUBLIC = {r:t for r,t in board.ROLES.items() if r not in board.PRIVATE | {'experiment'}}


def _read(path, fn, day, now):
    """Omit unavailable, oversized or inconsistent sources instead of sampling them."""
    if not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.2)) as db:
            db.execute('BEGIN')
            def rows(sql,args):
                budget = iter(range(200))
                db.set_progress_handler(lambda: next(budget,None) is None, 10000)
                result = db.execute(sql+' LIMIT 4097',args).fetchall()
                if len(result)>4096:
                    raise ValueError('Telemetry window too large')
                return result
            return fn(rows,day,now)
    except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError):
        return {}


def _calls(rows,day,now):
    calls = rows("""SELECT role,asof,stage,stamp FROM calls
        WHERE asof<=? AND stamp<=? AND (stamp>=? OR asof=?)""",(day,now,now-WEEK,day))
    calls = [row for row in calls if row[0] in PUBLIC]
    result = {}
    for prefix,group in [('',[r for r in calls if r[3]>=now-WEEK]),
                         ('close_',[r for r in calls if r[1]==day])]:
        if not group:
            continue
        result[prefix+'repeat_call_share'] = round(1-len({r[:3] for r in group})/len(group),4)
        if prefix:
            result['close_call_count'] = len(group)
            for stage in ('plan','reflection'):
                result['close_'+stage+'_roles'] = len({r[0] for r in group if r[2]==stage})
            teams = Counter(PUBLIC[r[0]] for r in group)
            for team in sorted(set(PUBLIC.values())):
                result['close_'+team+'_calls'] = teams[team]
        else:
            result['public_research_calls'] = len(group)
            result['public_roles_reached'] = len({r[0] for r in group})
    return result


def _tests(rows,day,now):
    """A reflection call follows observation storage. Count each allowed
    research_policy test signature once, without reading journal contents.
    """
    registered = rows("""SELECT role,stamp,json_extract(gate,'$.signature'),
                      json_extract(gate,'$.allowed'),json_extract(gate,'$.reason')
                      FROM registrations WHERE asof=? AND stamp<=?""",(day,now))
    public = [r for r in registered if r[0] in PUBLIC]
    if not public:
        return {}
    signed = [r for r in public if r[2]]
    reflected = dict(rows("""SELECT role,max(stamp) FROM calls
        WHERE asof=? AND stage='reflection' AND stamp<=? GROUP BY role""",(day,now)))
    measured = {sig for role,stamp,sig,allowed,_ in signed
                if allowed==1 and reflected.get(role,-1)>=stamp}
    result = dict(close_registered_tests=len(signed),close_distinct_registrations_reviewed=len(measured))
    if signed:
        result['close_duplicate_test_share'] = round(sum(r[4]=='duplicate' for r in signed)/len(signed),4)
    return result


def _usage(rows,day,now):
    usage = rows("""SELECT role,seconds,outcome FROM usage
        WHERE kind IN ('llm','autonomous') AND stamp BETWEEN ? AND ?
        AND seconds>=0 AND stamp+seconds<=?""",(now-WEEK,now,now))
    usage = [r for r in usage if r[0] in PUBLIC]
    if not usage:
        return {}
    return dict(public_llm_calls=len(usage),
                public_llm_minutes=round(sum(r[1] for r in usage)/60,2),
                public_llm_ok_share=round(sum(r[2]=='ok' for r in usage)/len(usage),4),
                public_llm_quota_errors=sum(r[2]=='quota' for r in usage))


def _board(rows,day,now):
    posts = rows("""SELECT p.id,p.author,p.asof,p.stamp,p.parent,a.author FROM posts p
        LEFT JOIN posts a ON a.id=p.parent AND a.stamp<=p.stamp AND a.asof<=p.asof
                         AND a.channel!='peer-review'
        WHERE p.asof<=? AND p.stamp<=? AND (p.stamp>=? OR p.asof=?) AND p.channel!='peer-review'""",
        (day,now,now-WEEK,day))
    posts = [r for r in posts if r[1] in PUBLIC and (r[4] is None or r[5] in PUBLIC)]
    result = {}
    recent = [r for r in posts if r[3]>=now-WEEK]
    for prefix,group in [('',recent),('close_',[r for r in posts if r[2]==day])]:
        if not group:
            continue
        result[prefix+'public_posts'] = len(group)
        result[prefix+'posting_roles'] = len({r[1] for r in group})
        edges = [(r[5],r[1]) for r in group if r[5] and r[1]!=r[5]]
        result[prefix+'replies'] = len(edges)
        if edges:
            result[prefix+'cross_team_reply_share'] = round(
                sum(PUBLIC[a]!=PUBLIC[b] for a,b in edges)/len(edges),4)
            pairs = Counter(tuple(sorted(e)) for e in edges)
            result[prefix+'reply_pair_concentration'] = round(max(pairs.values())/len(edges),4)
    if recent:
        try:
            mentions = rows("""SELECT m.post,m.role FROM mentions m JOIN posts p ON m.post=p.id
                WHERE p.stamp BETWEEN ? AND ? AND p.asof<=?""",(now-WEEK,now-86400,day))
        except sqlite3.OperationalError:
            return result
        # Only count direct replies to a public mention after a full day to respond.
        authors = {r[0]:r[1] for r in recent}
        expected = {(p,r) for p,r in mentions if p in authors and r in PUBLIC and authors[p]!=r}
        if expected:
            replies = {(r[4],r[1]) for r in recent}
            result.update(day_old_mentions=len(expected),unanswered_mentions=len(expected-replies))
    return result


def _handoffs(rows,day,now):
    jobs = rows("""SELECT a.author,a.owner,a.asof,a.due,a.closed,a.outcome,p.stamp,r.stamp
        FROM assignments a JOIN posts p ON p.id=a.id AND p.author=a.author AND p.asof=a.asof
        LEFT JOIN posts r ON r.id=a.reply AND r.author=a.owner AND r.parent=a.id
                         AND r.asof=a.closed AND r.channel!='peer-review'
        WHERE a.asof<=? AND p.stamp<=? AND p.channel!='peer-review'
          AND (p.stamp>=? OR a.asof=? OR a.closed IS NULL OR a.closed>=? OR r.stamp>=?)""",
        (day,now,now-WEEK,day,day,now-WEEK))
    today = dt.datetime.fromtimestamp(now,ZONE).date().isoformat()
    recent,created,completed,declined,overdue,opened = [],0,0,0,0,0
    for author,owner,start,due,closed,outcome,stamp,reply in jobs:
        if author not in PUBLIC or owner not in PUBLIC:
            continue
        created += start==day
        if closed and closed<=day and reply is not None and stamp<=reply<=now:
            completed += closed==day and outcome=='completed'
            declined += closed==day and outcome=='declined'
            if reply>=now-WEEK and outcome in ('declined','completed'):
                recent.append(outcome)
        else:
            overdue += due<today
            opened += 1
    result = dict(open_handoffs=opened,overdue_handoffs=overdue,
                  close_handoffs=created,close_completed_handoffs=completed,
                  close_declined_handoffs=declined)
    if recent:
        result.update(settled_handoffs=len(recent),
                      completed_handoffs=recent.count('completed'),
                      declined_handoffs=recent.count('declined'),
                      handoff_completion_share=round(recent.count('completed')/len(recent),4))
    return result


def _tasks(rows,day,now):
    tasks = rows("""SELECT p.author,t.asof,t.status,t.changed FROM tasks t JOIN posts p ON t.request=p.id
        WHERE t.asof<=? AND p.asof=t.asof AND p.channel='experiment-requests'
          AND t.changed BETWEEN p.stamp AND ? AND (t.status IN ('queued','running') OR t.asof=?)""",
        (day,now,day))
    tasks = [r for r in tasks if r[0] in PUBLIC]
    queued = [t for _,_,state,t in tasks if state=='queued']
    result = dict(queued_tasks=len(queued),
                  stalled_running_tasks=sum(state=='running' and t<now-900 for _,_,state,t in tasks),
                  close_distinct_tests=sum(state=='done' and d==day for _,d,state,_ in tasks))
    if queued:
        result['oldest_queued_task_hours'] = round((now-min(queued))/3600,2)
    return result


def _dispatch(folder,now):
    # Count finalized receipts once, excluding latest.json and partial batches.
    runs = []
    skipped = 0
    today = dt.datetime.fromtimestamp(now,ZONE).date()
    for offset in range(8):
        date = today-dt.timedelta(days=offset)
        for index,file in enumerate(folder.glob(date.isoformat()+'-*.json')):
            if index>=64:
                return {}
            try:
                if file.stat().st_size>65536:
                    continue
                data = json.loads(file.read_bytes())
                if not isinstance(data.get('unstarted'),list) or not data['runs']:
                    continue
                if not now-WEEK<=dt.datetime.fromisoformat(data['started']).timestamp()<=now:
                    continue
                batch = []
                for r in data['runs']:
                    start = dt.datetime.fromisoformat(r['started']).timestamp()
                    if r['state'] not in ('returned','failed') or not start<=start+r['seconds']<=now:
                        break
                    batch.append(r['state'])
                else:
                    runs.extend(batch)
                    skipped += len(data['unstarted'])
            except (KeyError,AttributeError,TypeError,OSError,ValueError,OverflowError,RecursionError):
                continue
    total = len(runs)+skipped
    if not total:
        return {}
    return dict(dispatch_scheduled=total,dispatch_failures=runs.count('failed'),
                dispatch_unstarted=skipped,dispatch_return_share=round(runs.count('returned')/total,4))


def observe(root,day,now):
    """Read public operational metadata as of an ISO close and timezone-aware clock."""
    if not day or now.tzinfo is None or day>now.astimezone(ZONE).date().isoformat():
        return {}
    state = Path(root)/'state'
    stamp = now.timestamp()
    messages = state/'collaboration'/'messages.db'
    metrics = _read(state/'brains'/'research.db',_calls,day,stamp)
    metrics.update(_read(state/'brains'/'research.db',_tests,day,stamp))
    metrics.update(_read(state/'supervisor'/'usage.db',_usage,day,stamp))
    posts = _read(messages,_board,day,stamp)
    metrics.update(posts)
    for fn in (_handoffs,_tasks):
        for key,value in _read(messages,fn,day,stamp).items():
            basis = 'close_public_posts' if key.startswith('close_') else 'public_posts'
            if value or basis in posts:
                metrics[key] = value
    metrics.update(_dispatch(state/'supervisor'/'dispatch',stamp))
    return {k:v for k,v in metrics.items() if math.isfinite(v)}
