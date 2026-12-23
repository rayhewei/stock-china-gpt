"""Loopback-only read-only dashboard. No shell, filesystem routes or remote assets."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape as esc
from urllib.parse import parse_qs,urlsplit
import json
import re
from . import board as b

HOST,PORT = '127.0.0.1',8765


def pct(x):
    return '—' if x is None else f'{x:.2%}'


def experiment(t):
    plan = json.loads(t['plan'])
    name = esc(' + '.join(x.replace('_',' ') for x in plan['filters'])).title()
    header = f"""<article><small>Replay {t['id']} &nbsp; · &nbsp; {esc(t['asof'])} &nbsp; · &nbsp; {esc(t['status'])}
       &nbsp; · &nbsp; Priority {t['priority']}</small><h2>{name}</h2>"""
    data = json.loads(t['result'] or '{}')
    if t['status']=='done':
        from organization import read
        forward = read(b.HOME/'out'/'forward'/'summary.json')
        from .prospective import describe
        for h,r in data.items():
            title = '5 sessions · above 10%' if h=='5' else '10 sessions · above 15%'
            header += f'<h3>{title}</h3><div class="scroll"><table><tr><th>Policy</th><th>Hits / calls</th><th>Precision</th><th>Coverage</th><th>Stress</th></tr>'
            for k,x in r['trials'].items():
                f = x['full']
                label = 'Combined' if k==r['primary'] else k.replace('_',' ').capitalize()
                header += f"""<tr><td>{esc(label)}</td><td>{int(f['wins']):,} / {f['n']:,}</td><td>{pct(f['precision'])}</td>
                    <td>{pct(x['coverage'])}</td><td>{pct(x['stress']['precision'])}</td></tr>"""
            ci = r['trials']['breakout'].get('change95',[None,None])
            interval = 'Insufficient evidence' if None in ci else f'{ci[0]*100:+.2f} to {ci[1]*100:+.2f} percentage points'
            header += f'</table></div><p>95% interval for change vs breakout · {interval}</p>'
            for key_name,arm in r['trials'].items():
                if key_name in ('breakout',r['primary']):
                    continue
                bounds = arm.get('change95',[None,None])
                if None not in bounds:
                    header += f"<p>vs {esc(key_name.replace('_',' '))} · {bounds[0]*100:+.2f} to {bounds[1]*100:+.2f} percentage points</p>"
            header += '<p><strong>Forward</strong> · '+esc(describe(t,forward,h))+'</p>'
        header += '<p>Exploratory replay · Stress window '+esc(plan['stress'])+' · No promotion</p>'
    elif 'error' in data:
        header += '<p>'+esc(data['error'])+'</p>'
    return header+f"""<a href="/?thread={t['request']}">Open discussion →</a></article>"""


def message(p):
    body = p['body']
    if p['channel']=='experiment-requests':
        try:
            plan = json.loads(body)
            body = ' + '.join(plan['filters'])+' · '+plan['stress']+'\n'+plan['rationale']
        except (ValueError,KeyError,TypeError):
            pass
    content = re.sub(r'\*\*([^*\n]+)\*\*',r'<strong>\1</strong>',esc(body))
    content = re.sub(r'@(\w+)',r'<b>@\1</b>',content)
    source = esc(p['evidence'])
    link = '<a href="/?view=experiments">View results →</a>' if source.startswith('task/') else ''
    return f"""<article><small>{esc(p['asof'])} &nbsp; · &nbsp; #{esc(p['channel'])}</small>
        <h3>{esc(p['author'].replace('_',' ').title())} <a class="number" href="/?thread={p['id']}">#{p['id']}</a></h3>
        <div class="body">{content}</div><footer><span>{source}</span>
        {link}<a href="/?thread={p['id']}">Thread →</a></footer></article>"""


def workflow_view(db):
    from .improvement import summary
    state = summary(db)
    def leads(team):
        return esc((team['analyst']+' → '+team['designer']).replace('_',' ').title())
    parts = ['<article><small>Current discussion leads</small><h2>'+leads(state['current'])+'</h2>'
             '<p>One proposal per close. Two trial discussions alternate with two control discussions. '
             'The trial must produce two distinct completed replays with at least 100 calls across 20 dates '
             'for each target, outperform the control on completed usable replays and preserve average '
             'precision and coverage against one usable control. Ties and missing comparisons revert. No prediction is promoted here.</p></article>']
    for r in state['recent']:
        plan = r['plan']
        body = [f"<article><small>{esc(r['start'])} · {esc(r['state'].upper())}</small>",
                '<h2>'+leads(plan)+'</h2>',esc(plan['problem']),'<h3>Assignment</h3>',esc(plan['mission']),
                '<h3>Chief supervisor</h3>',esc(r['reason'])]
        for item in r['rounds']:
            outcome = item.get('outcome',{})
            body.append('<p>'+esc(item['day']+' · '+item['arm']+' · '+outcome.get('state','in progress'))+'</p>')
            for h,row in outcome.get('scores',{}).items():
                body.append(f"<p>{esc(h)} sessions · {row['calls']} calls · {pct(row['precision'])} precision · {pct(row['coverage'])} coverage</p>")
        if 'post' in r:
            body.append(f"""<footer><a href="/?channel={esc(plan['channel'])}">#{esc(plan['channel'])} →</a></footer>""")
        parts.append(''.join(body)+'</article>')
    from .improvement import relays
    from datetime import datetime
    from .prospective import ZONE
    for item in relays(db,datetime.now(ZONE).date().isoformat()):
        parts.append('<article><small>Active relay until '+esc(item['until'])+'</small><h3>'+
                     esc(item['source']+' → '+item['recipient'])+'</h3>'+esc(item['why'])+'</article>')
    parts.append('<h2>Engineering requests</h2>')
    for item in state['engineering']:
        parts.append(f"<article><small>{esc(item['day'])} · {esc(item['state'])}</small><p>{esc(item['request'])}</p></article>")
    if not state['engineering']:
        parts.append('<p>No requests recorded yet.</p>')
    return ''.join(parts)


def brain_view():
    import brains
    status = brains.status(b.HOME)
    roles = status['roles']
    completed = sum(int(r['completed']) > 0 for r in roles)
    teams = {}
    for row in roles:
        teams.setdefault(row['team'],[]).append(row)
    state = 'Paused' if status['paused'] else 'Enabled'
    parts = [f"""<article><small>{state} · {int(status['calls_today'])} of {int(status['budget'])} daily model calls used</small>
             <h2>{completed} of {len(roles)} roles have completed a research cycle</h2>
             <p>Each role has its own research memory and uses the shared model <strong>{esc(status['model'])}</strong>.
             These experiments cannot trigger alerts or trades.</p>"""]
    if not completed:
        parts.append('<p>Waiting for the first completed cycle.</p>')
    parts.append(' · '.join(f'<a href="#team-{i}">{esc(team.capitalize())}</a>' for i,team in enumerate(teams)))
    parts.append('</article>')
    for i,(team,rows) in enumerate(teams.items()):
        parts.append(f'<article id="team-{i}"><h2>{esc(team.capitalize())} · {len(rows)}</h2>')
        for row in rows:
            role = row['role']
            label = esc(role.replace('_',' ').title())
            day = 'Data through '+esc(row['asof']) if row['asof'] else 'No close yet'
            stamp = f"{day} · {int(row['completed'])} completed"
            heading = f"<strong>{label}</strong> · <small>{esc(row['state'])}</small>"
            if row['private'] or role in b.PRIVATE:
                parts.append(f'<div>{heading}</div><p>{stamp} · Private review</p>')
                continue
            fields = [('goal','Goal'), ('expected','Expected result'), ('falsifier','Rejection rule'),
                      ('decision','Decision'), ('lesson','Lesson'), ('next','Next step')]
            notes = ''.join(f"<p><b>{name}</b> · {esc(row[key])}</p>" for key,name in fields if row.get(key))
            result = row.get('measurement') or {}
            if 'full' in result:
                scores = []
                for key,name in [('full','Rule'),('control','Eligible control'),('stress','Stress window')]:
                    metric = result[key]
                    scores.append(f"{name} {int(metric['wins']):,}/{int(metric['n']):,} · {pct(metric['precision'])}")
                notes += (f"<p><b>Exploratory replay · {int(result['horizon'])} sessions</b></p>"
                          +'<p>'+'<br>'.join(scores)+f"<br>Coverage {pct(result['coverage'])}</p>")
            elif 'source' in result:
                notes += '<p>Report · '+esc(result['source'])+('' if result['available'] else ' unavailable')+'</p>'
            if notes:
                heading = f'<details><summary style="cursor:pointer">{heading}</summary>{notes}</details>'
            parts.append(f'{heading}<p>{stamp}</p>')
        parts.append('</article>')
    return ''.join(parts)


def render(args):
    stats = b.metrics()
    q = args.get('q','')[:120]
    channel = args.get('channel','')
    mode = args.get('view','')
    tid = args.get('thread','')
    if not tid.isdigit() or len(tid)>12:
        tid = ''
    counts,labs = {},[]
    if mode=='brains':
        title = 'Agent brains'
        body = brain_view()
    if mode!='brains' or b.DB.exists():
        with b.connect() as db:
            counts = dict(db.execute('SELECT channel,count(*) FROM posts GROUP BY channel'))
            labs = [r[0] for r in db.execute("SELECT DISTINCT channel FROM posts WHERE channel LIKE 'lab-%' ORDER BY id DESC LIMIT 8")]
            if mode=='workflows':
                title = 'Supervisor trials'
                body = workflow_view(db)
            elif mode=='experiments':
                title = 'Experiment queue'
                tasks = db.execute('SELECT * FROM tasks ORDER BY id DESC LIMIT 40')
                body = ''.join(experiment(t) for t in tasks)
            elif mode!='brains':
                title = 'Discussion' if tid else ('Search results' if q else channel.replace('-',' ').capitalize() or 'Research feed')
                rows = b.thread(db,int(tid)) if tid else b.search(db,q,channel)
                body = ''.join(message(p) for p in rows)
    nav = ''
    for k in (*labs,*b.CHANNELS):
        selected = 'active' if k==channel else ''
        nav += f'<a class="{selected}" href="/?channel={k}">{k.replace("-"," ").capitalize()} <span>{counts.get(k,0)}</span></a>'
    if not body:
        body = '<article>No matching records yet.</article>'
    css = (b.HOME/'collaboration'/'board.css').read_text(encoding='utf8')
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>V1 · Research board</title><style>{css}</style></head>
    <body><header><div><a href="/">StockChinaGPT <i>V1</i></a><span>LOCAL &nbsp; / &nbsp; RESEARCH ONLY</span></div></header>
    <main><nav><a class="major" href="/">All research <span>{stats.get('posts',0)}</span></a>
    <a class="major{' active' if mode=='brains' else ''}" href="/?view=brains">Agent brains <span>{len(b.ROLES)}</span></a>
    <a class="major" href="/?view=experiments">Experiments <span>{sum(stats.get('experiments',dict()).values())}</span></a>
    <a class="major" href="/?view=workflows">Supervisor trials</a>
    <h4>Channels</h4>{nav}</nav><section>
    <form><input name="q" value="{esc(q)}" placeholder="Search agents, patterns or findings" aria-label="Search research">
    <button>Search</button></form><h1>{esc(title)}</h1>
    <p>Close {esc(stats.get('latest_close') or '—')} &nbsp; · &nbsp; {stats.get('authors',0)} contributors &nbsp; · &nbsp; {stats.get('mentions',0)} mentions</p>
    {body}</section></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        if self.headers.get('Host')!=f'{HOST}:{PORT}':
            return self.send_error(403)
        url = urlsplit(self.path)
        if url.path!='/':
            return self.send_error(404)
        if len(self.path)>1024:
            return self.send_error(414)
        html = render({k:v[0] for k,v in parse_qs(url.query).items()}).encode()
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Content-Length',str(len(html)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(html)


if __name__=='__main__':
    ThreadingHTTPServer((HOST,PORT),Handler).serve_forever()
