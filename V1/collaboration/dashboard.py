"""Loopback-only read-only dashboard. No shell, filesystem routes or remote assets."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape as esc
from urllib.parse import parse_qs,urlsplit
import json
import re
from . import board as b
from . import daily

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
             f"<p>{len(state['active_trials'])} of {state['capacity']} trial slots in use. "
             "Retained teams must repeat their comparison in two follow-up discussions.</p>"
             '<p>One proposal per close. Two trial discussions alternate with two control discussions. '
             'The trial must produce two distinct completed replays with at least 100 calls across 20 dates '
             'for each target. With more usable replays, it must preserve average precision and coverage '
             'for both targets. With equal throughput, it must improve precision for both targets without '
             'losing coverage. Missing comparisons revert. Forward results are scored separately. '
             'No prediction is promoted here.</p></article>']
    for r in state['recent']:
        plan = r['plan']
        body = [f"<article><small>{esc(r['start'])} · {esc(r['state'].upper())}</small>",
                '<h2>'+leads(plan)+'</h2>',esc(plan['problem']),'<h3>Assignment</h3>',esc(plan['mission']),
                '<h3>Chief supervisor</h3>',esc(r['reason'])]
        for item in r['rounds']+r.get('followup',[]):
            outcome = item.get('outcome',{})
            body.append('<p>'+esc(item['day']+' · '+item['arm']+' · '+outcome.get('state','in progress'))+'</p>')
            for h,row in outcome.get('scores',{}).items():
                body.append(f"<p>{esc(h)} sessions · {row['calls']} calls · {pct(row['precision'])} precision · {pct(row['coverage'])} coverage</p>")
        if r.get('followup_decision'):
            body.append('<p>Follow-up decision · '+esc(r['followup_decision'])+'</p>')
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


def _discovery_rows(data,key):
    rows = data.get(key)
    return [r for r in rows if isinstance(r,dict)] if isinstance(rows,list) else []


def _measurement(value):
    # Operational metrics can be fractional. Keep missing observations distinct from zero.
    return f'{value:,}' if type(value) in (int,float) else '—'


def _discovery_proposal(item,expanded):
    def field(key):
        return esc(str(item.get(key) or '—'))
    owner = esc(_label(item.get('owner')))
    partner = ' · Partner '+esc(_label(item['partner'])) if item.get('partner') else ''
    criterion = 'Acceptance test' if item.get('kind')=='engineering' else 'Stop rule'
    review = item.get('review')
    decision = 'Pending' if item.get('status')=='proposed' else 'No review recorded'
    if isinstance(review,dict) and review.get('role'):
        role = str(review['role'])
        if role in b.PRIVATE:
            decision = 'Private review'
        else:
            vote = review.get('approve')
            decision = _label(role)+' · '+('Approved' if vote is True else 'Declined' if vote is False else 'Pending')
            if review.get('reason'):
                decision += ' · '+str(review['reason'])
    parts = [f"""<details{' open' if expanded else ''}><summary><b>{esc(_label(item.get('status')))}</b>
        · {field('title')} · {owner}</summary>
        <p>{field('day')} · {esc(_label(item.get('kind')))} · Owner {owner}{partner}</p>
        <p><strong>Evidence</strong> · {field('evidence')}<br>
        <strong>Hypothesis</strong> · {field('hypothesis')}<br>
        <strong>Proposed change</strong> · {field('change')}</p>
        <p><strong>Independent review</strong> · {esc(decision)}</p>
        <p><strong>{esc(_label(item.get('metric')))}</strong> · Baseline {_measurement(item.get('baseline'))}
        · Minimum {field('direction')} of {_measurement(item.get('min_delta'))}<br>
        <strong>{criterion}</strong> · {field('stop')}</p>"""]
    results = _discovery_rows(item,'results')
    if results:
        parts.append(_table(['Close','Group','Observed value','Planned turn observed'],
            [(r.get('day','—'),'Follow-up' if r.get('arm')=='followup' else _label(r.get('arm')),_measurement(r.get('value')),
              'Yes' if r.get('exposed') is True else 'No' if r.get('exposed') is False else '—')
             for r in results]))
    if type(item.get('effect')) in (int,float):
        parts.append('<p>Measured effect · '+_measurement(item['effect'])+'</p>')
    if item.get('reason'):
        parts.append('<p><strong>Outcome</strong> · '+field('reason')+'</p>')
    post = item.get('post')
    if type(post) is int and post>0:
        parts.append(f'<p><a href="/?thread={post}">Open discussion →</a></p>')
    return ''.join(parts)+'</details>'


def discovery_view(data):
    if not data:
        return '<article><h2>Organizational discovery</h2>Waiting for the first scan.</article>'
    parts = [f"""<article><small>Close {esc(str(data.get('asof') or '—'))} · Updated {esc(str(data.get('time') or '—'))}</small>
        <h2>Organizational discovery · {esc(_label(data.get('state')))}</h2>
        <p>{_num(data.get('observations'))} distinct closes · {_num(data.get('metrics'))} workflow metrics.
        These results measure collaboration. They cannot establish prediction accuracy or authorize alerts.</p>
        <p><strong>Next step</strong> · {esc(str(data.get('next_action') or 'Awaiting supervisor update.'))}</p>"""]
    proposals = _discovery_rows(data,'proposals')
    active = data.get('active')
    proposals.sort(key=lambda r: (active is not None and r.get('id')==active,str(r.get('day') or '')),reverse=True)
    for i,item in enumerate(proposals):
        parts.append(_discovery_proposal(item,i==0))
    if not proposals:
        parts.append('<p>No proposals recorded yet.</p>')
    record = data.get('track_record')
    if isinstance(record,dict):
        parts.append(f"""<h3>Supervisor record over {_num(record.get('closes'))} recent closes</h3>
            <p>{_num(record.get('abstentions'))} abstentions · {_num(record.get('incomplete'))} incomplete reviews
            · {_num(record.get('missed_turns'))} unverified turns · {_num(record.get('passed_probation'))} passed probation</p>""")
        if isinstance(record.get('statuses'),dict) and record['statuses']:
            parts.append(_table(['Proposal status','Count'],
                                [(_label(k),_num(v)) for k,v in sorted(record['statuses'].items())]))
    measurements = data.get('measurements')
    if isinstance(measurements,dict) and measurements:
        parts.append('<details><summary>Latest observations · '+esc(str(data.get('asof') or ''))+'</summary>'
                     '<p>Close metrics may still be accumulating. Other counts cover the last seven days '
                     'or the current backlog. A reflection start does not prove a completed review.</p>'+
                     _table(['Metric','Value'],[(_label(k),_measurement(v)) for k,v in sorted(measurements.items())])
                     +'</details>')
    changes = _discovery_rows(data,'changes')
    if changes:
        parts.append('<details><summary>Recent changes in workflow metrics</summary>'+_table(
            ['Metric','Previous','Current','Change'],
            [(_label(r.get('metric')),*(_measurement(r.get(k)) for k in ('previous','current','delta')))
             for r in changes])+'</details>')
    return ''.join(parts)+'</article>'


def supervisor_view():
    import oversight
    home = b.HOME/'state'/'supervisor'
    discovery = discovery_view(oversight.read(home/'discovery'/'summary.json'))
    data = oversight.read(home/'oversight.json')
    if not data:
        return discovery+'<article>Waiting for the first supervisor review.</article>'
    budget = data['budget']
    reviews = budget.get('reviews',{})
    parts = [discovery,f"""<article><small>Close {esc(data['asof'])} · Reviewed {esc(data['time'])}</small>
        <h2>Research capacity</h2>
        <p>{_num(budget.get('served'))} of {_num(budget.get('roles'))} roles have recorded a turn for this close.
        Daily autonomous calls used on {esc(budget.get('date','—'))} · {_num(budget.get('used'))} of {_num(budget.get('limit'))}.
        A full rotation usually needs {_num(budget.get('typical_rotation'))} calls.</p>
        <p>{_num(reviews.get('reserved'))} review calls needed · {_num(budget.get('new_turns'))} new two-call turns fit today.
        Unserved roles retain priority when capacity returns.</p>
        <p>Research only. Workload and historical scores do not establish forward precision or authorize alerts.</p></article>"""]
    if data['issues']:
        parts.append('<article><h2>Open issues and owners</h2>'+_table(['Issue','Owner','Next action'],
            [(_label(r['key']),_label(r['owner']),r['action']) for r in data['issues']])+'</article>')
    parts.append('<article><h2>Review queue</h2>')
    parts.append(_table(['Miss review calls','ML requests waiting','ML results ready','ML results reviewed'],
                        [[_num(reviews.get(k)) for k in ('miss_calls','queued','ready','reviewed')]]))
    if reviews.get('items'):
        parts.append(_table(['Close','Ticker','Sessions','Model','Researcher','Review state'],
            [(r['asof'],r['code'],r['horizon'],r['family']+' v'+str(r['variant']),_label(r['role']),_label(r['state']))
             for r in reviews['items'][:24]]))
    parts.append('</article>')
    panels = data['panels']
    worker = data['worker']
    parts.append(f"""<article><small>Worker · {esc(worker['state'])} · {esc(str(worker.get('last_update') or '—'))}</small>
                    <h2>ML ledger · {esc(panels['state'])}</h2>""")
    if panels['targets']:
        parts.append(_table(['Sessions','Tickers evaluated','Requested','Completed','Waiting','Failed panels'],
            [(h,f"{r['processed']:,} / {r['total']:,}",r['requested'],r['completed'],r['pending'],r['failed'])
             for h,r in panels['targets'].items()]))
    parts.append('<p><a href="/?view=ticker_ml">Inspect per-ticker evidence →</a></p></article>')
    if data['cases']:
        parts.append('<article><h2>Research assignments</h2>'+_table(
            ['Ticker','Sessions','Accountable director','Specialists','Separate methods'],
            [(r['code'],r['horizon'],_label(r['owner']),', '.join(map(_label,r['specialists'])),
              ', '.join(m['method']+(' v'+str(m['variant']) if m.get('variant') is not None else '')
                       for m in r['methods'])) for r in data['cases']])+'</article>')
    engineering = oversight.read(home/'engineering'/'summary.json')
    if engineering:
        parts.append('<article><h2>Engineering checks</h2><p>Independent controls and replays are required before activation. '
                     'These checks have no trading or alert authority.</p>'+_table(
                     ['Request','Monitor','State','Evidence'],
                     [(r['post'],_label(r.get('policy')),_label(r['state']),r.get('reason','—'))
                      for r in engineering.get('tickets',[])])+'</article>')
    parts.append('<article><a href="/?view=workflows">Team trials and rollback decisions →</a></article>')
    return ''.join(parts)


def brain_view():
    import brains
    status = brains.status(b.HOME)
    roles = status['roles']
    completed = sum(int(r['completed']) > 0 for r in roles)
    teams = {}
    for row in roles:
        label = 'Ticker-specific ML' if row['team']=='ticker_ml' else row['team'].capitalize()
        teams.setdefault(label,[]).append(row)
    state = 'Paused' if status['paused'] else 'Enabled'
    parts = [f"""<article><small>{state} · {int(status['calls_today'])} of {int(status['budget'])} daily model calls used</small>
             <h2>{completed} of {len(roles)} roles have completed a research cycle</h2>
             <p>Each role has its own research memory and uses the shared model <strong>{esc(status['model'])}</strong>.
             These experiments cannot trigger alerts or trades.</p>"""]
    if not completed:
        parts.append('<p>Waiting for the first completed cycle.</p>')
    parts.append(' · '.join(f'<a href="#team-{i}">{esc(team)}</a>' for i,team in enumerate(teams)))
    parts.append('</article>')
    for i,(team,rows) in enumerate(teams.items()):
        parts.append(f'<article id="team-{i}"><h2>{esc(team)} · {len(rows)}</h2>')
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


def _table(columns,rows):
    """All table cells are plain text, including model and board output."""
    head = ''.join('<th scope="col">'+esc(label)+'</th>' for label in columns)
    cells = ''.join('<tr>'+''.join('<td>'+esc(str(value))+'</td>' for value in row)+'</tr>' for row in rows)
    return '<div class="scroll"><table><thead><tr>'+head+'</tr></thead><tbody>'+cells+'</tbody></table></div>'


def _num(value):
    return f'{value:,.0f}' if type(value) in (int,float) else '—'


def _label(value):
    return str(value or '—').replace('_',' ').title()


def ticker_ml_view():
    from organization import read
    data = read(b.HOME/'out'/'ticker_ml'/'summary.json')
    current = read(b.HOME/'out'/'summary.json').get('asof')
    folder = b.HOME/'state'/'ticker_ml'
    state = 'paused' if (folder/'PAUSE').exists() else read(folder/'last_batch.json').get('state','waiting')
    parts = [f'<article><small>CPU research · Last batch {esc(state)}</small>'
             '<h2>Ticker-Specific Machine Learning Department</h2>'
             '<p>Each ticker has its own models for each target. Selection uses pre-2026 validation. '
             'Later replays are exploratory. Only fresh, frozen calls count toward prospective results. '
             'These models cannot send Slack alerts or place trades.</p></article>']
    if not data:
        return ''.join(parts)+'<article>Waiting for the first batch.</article>'
    if data['asof']!=current:
        parts.append('<article>Older snapshot · waiting for a matching close.</article>')
    for key,item in data['horizons'].items():
        parts.append(f"""<article><small>Close {esc(data['asof'])} · Updated {esc(data['updated'][:19])} Shanghai</small>
            <h2>{int(key)} sessions · &gt;{int(item['target_pct'])}%</h2>
            <p>{_num(item['processed'])} of {_num(item['total'])} tickers evaluated ·
            {_num(item['supported'])} with a selection · {_num(item['trials'])} model trials ·
            {_num(item['trial_errors'])} trial errors · {_num(item['failed'])} failed panels</p>
            <p>{_num(item['signals'])} model signals in replay · {_num(item['screened'])} also meet
            historical screening · {_num(item['pending_requests'])} queued agent requests at last refresh</p>""")
        if item.get('screened_examples'):
            parts.append(f"<h3>Historical screen · {_num(item['screened_tickers'])} distinct tickers</h3>")
            parts.append(_table(['Ticker','Model','Wins','Settled','Precision','Lower 95%'],
                [(r['code'],f"{r['family']} v{r['variant']}",r['rolling']['wins'],r['rolling']['n'],
                  pct(r['rolling']['precision']),pct(r['rolling']['lower95'])) for r in item['screened_examples']]))
        if item['examples']:
            def record(m):
                return f"{m['wins']}/{m['n']} · {pct(m['precision'])}"
            parts.append('<h3>Examples ranked by validation lower bound</h3>')
            parts.append(_table(['Ticker','Model','Validation','365-day replay','Replay lower 95%','Score / cutoff','Current replay'],
                [(r['code'],f"{r['family']} v{r['variant']}",record(r['validation']),record(r['rolling']),
                  pct(r['rolling']['lower95']),pct(r['score'])+' / '+pct(r['threshold']),
                  'Signal' if r['signal'] else _label(r['abstention'])) for r in item['examples']]))
        if item['requests']:
            parts.append('<h3>Recent requests</h3>'+_table(['Agent','Ticker','Model','Variant','State'],
                [(_label(r['role']),r['code'],r['family'],r['variant'],_label(r['state'])) for r in item['requests']]))
        parts.append('<h3>Prospective evidence</h3>')
        if item['prospective']:
            parts.append(_table(['Ticker','Method','Settled','Wins','Precision','Lower 95%','Pending'],
                [(r['code'],r['method'],r['n'],r['wins'],pct(r['precision']),pct(r['lower95']),r['pending'])
                 for r in item['prospective']]))
        else:
            parts.append('<p>No prospective calls recorded for this target.</p>')
        parts.append('</article>')
    return ''.join(parts)


def _forward_view(data):
    ledger = data.get('forward',{})
    state = 'Current' if ledger.get('ready') and ledger.get('asof')==data.get('asof') else 'Pending update'
    stamp = esc(str(ledger.get('asof') or '—'))
    parts = [f'<article><small>Forward ledger · {stamp} · {state}</small><h2>Forward evidence</h2>']
    rows = []
    for h,target in [('5','5 sessions · >10%'),('10','10 sessions · >15%')]:
        settled = ledger.get('settled',{}).get(h)
        rows.append((target,_num(settled)))
    parts.append(_table(['Target','Settled method calls'],rows))
    parts.append('<p>Only settled calls count toward forward precision. Historical replays cannot authorize alerts.</p>')
    def points(number):
        return f'{100*number:+.2f}' if type(number) in (int,float) else '—'
    candidates = []
    for r in data.get('candidates',[]):
        if r.get('role') in b.PRIVATE:
            continue
        bounds = r.get('change95')
        ci = '—'
        if isinstance(bounds,(list,tuple)) and len(bounds)==2 and None not in bounds:
            ci = ' to '.join(map(points,bounds))
        candidates.append((_label(r.get('role')),r.get('method','—'),r.get('day','—'),
                           r.get('horizon','—'),r.get('state','—'),
                           _num(r.get('wins'))+' / '+_num(r.get('n')),points(r.get('delta')),ci))
    if candidates:
        parts.append(_table(['Role','Method','Close','Sessions','State','Hits / calls','Change (pp)','95% interval (pp)'],candidates))
        parts.append('<p>Changes are in percentage points. A dash means insufficient evidence.</p>')
    else:
        parts.append('<p>No attributed candidate comparisons yet.</p>')
    return ''.join(parts)+'</article>'


def _readiness_view(data):
    info = data.get('readiness',{})
    rows,notes = [],[]
    for h in ('5','10'):
        source = info.get('horizons',{}).get(h,{})
        eligible = source.get('filters',{})
        rows.append((h,_num(source.get('mature')),*(_num(eligible.get(name)) for name in
                    ('industry','fundamental','confirmed'))))
        unavailable = [k for k,v in source.get('reports',{}).items() if not v]
        if unavailable:
            notes.append(f'{h} sessions · Missing or stale reports · '+', '.join(unavailable))
        if source.get('error'):
            notes.append(f'{h} sessions · '+str(source['error']))
    feeds = [_label(k)+' · '+('available' if v.get('available') else 'unavailable')
             for k,v in info.get('feeds',{}).items()]
    return ('<article><h2>Data readiness</h2><p>Eligible mature calls with inputs observable at the signal close.</p>'
            +_table(['Sessions','Breakouts','Industry','Fundamentals','Confirmed'],rows)
            +''.join('<p>'+esc(note)+'</p>' for note in notes+feeds)+'</article>')


def _assignment_view(data):
    tasks = data.get('assignments',{})
    counts = tasks.get('counts',{})
    tally = ' · '.join(_num(counts.get(k))+' '+k for k in ('open','accepted','completed','declined','overdue'))
    parts = ['<article><h2>Assignments</h2><p>'+tally+'</p>']
    for item in tasks.get('items',[]):
        key = item.get('id')
        if (type(key) is not int or key<=0 or item.get('author') in b.PRIVATE
                or item.get('owner') in b.PRIVATE):
            continue
        route = esc(_label(item.get('author'))+' → '+_label(item.get('owner')))
        state = esc(str(item.get('state','open')))+(' · Overdue' if item.get('overdue') else '')
        due = esc(str(item.get('due') or '—'))
        parts.append(f'<a href="/?thread={key}">#{key} · {route}</a><p>{state} · Due {due}</p>')
        parts.append('<details><summary>Question and outcome</summary><p>'+esc(str(item.get('question','')))+
                     '</p><p>'+esc(str(item.get('result') or 'Awaiting evidence'))+'</p></details>')
    return ''.join(parts)+'</article>'


def _scorecard(data):
    teams = {}
    for row in data.get('roster',[]):
        teams.setdefault(row['team'],[]).append(row)
    parts = ['<article><h2>Weekly scorecard</h2><p>Quota counts show blocked calls. Adoption counts '
             'assignments completed by another role. Independent auditors are assessed by checks and '
             'errors. Their votes and research notes remain private. Call counts include recorded autonomous '
             'attempts. Timings and other calls begin when instrumentation was installed.</p>']
    for team,rows in teams.items():
        parts.append(f'<details><summary><b>{esc(_label(team))} · {len(rows)}</b></summary>')
        measures = []
        for row in rows:
            private = row['role'] in b.PRIVATE
            def counts(*fields):
                return ' / '.join(_num(row.get(k)) for k in fields)
            measures.append((_label(row['role']),counts('calls','seconds','quota'),
                counts('completed','assigned'),counts('adopted','overdue'),
                '—' if private else counts('closed','plans'), '—' if private else counts('measured','blocked'),
                '—' if private else counts('novel','reproduced','retired'),
                counts('audit_checks','audit_errors')))
        parts.append(_table(['Role','Calls / sec / quota','Done / assigned','Adopted / overdue',
                             'Closed / plans','Measured / blocked','New / reproduced / retired','Checks / errors'],measures))
        parts.append('</details>')
    gpu = data.get('gpu_job_seconds',{})
    if gpu:
        parts.append('<h3>GPU job time by team</h3>'+_table(['Team','Elapsed seconds'],
                     [(_label(team),_num(seconds)) for team,seconds in gpu.items()]))
    return ''.join(parts)+'</article>'


def portfolio_view():
    from organization import read
    home = b.HOME/'state'/'supervisor'
    data = read(home/'portfolio.json')
    if not data:
        return '<article>Waiting for the first supervisor portfolio report.</article>'
    since = esc(str(data.get('since') or '—'))
    day = esc(str(data.get('asof') or '—'))
    updated = esc(str(data.get('time') or '—'))
    parts = [f'<article><small>Updated {updated}</small><h2>{since} to {day}</h2>']
    order = data.get('allocation',[])
    if order:
        names = [esc(_label(name)) for name in order]
        parts.append('<details><summary>Research priority · '+', '.join(names[:3])+'</summary><p>'+
                     ' → '.join(names)+'</p></details>')
    latest = read(home/'dispatch'/'latest.json')
    if latest:
        requested = esc(_label(latest.get('requested')))
        parts.append(f'<h3>Latest dispatch · {requested} requested</h3>')
        parts.append('<p>Planned order · '+esc(' → '.join(latest.get('order',[])))+'</p>')
        runs = [(r['track'],r['state'],_num(r.get('seconds'))) for r in latest.get('runs',[])]
        if runs:
            parts.append(_table(['Actual order','State','Seconds'],runs))
    parts.extend(['</article>',_forward_view(data),_readiness_view(data),_assignment_view(data),_scorecard(data)])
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
    elif mode=='supervisor':
        title = 'Supervisor'
        body = supervisor_view()
    elif mode=='ticker_ml':
        title = 'Ticker-specific ML'
        body = ticker_ml_view()
    elif mode=='portfolio':
        title = 'Research portfolio'
        body = portfolio_view()
    if mode not in ('brains','portfolio','ticker_ml','supervisor') or b.DB.exists():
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
            elif mode not in ('brains','portfolio','ticker_ml','supervisor'):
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
    <title>V1 · Research board</title><style>{css}</style><script src="/daily.js" defer></script></head>
    <body><header><div><a href="/">StockChinaGPT <i>V1</i></a><span>LOCAL &nbsp; / &nbsp; RESEARCH ONLY</span></div></header>
    <aside id="daily-screen" aria-label="Daily market screen">{daily.render(b.HOME)}</aside>
    <main><nav><a class="major" href="/">All research <span>{stats.get('posts',0)}</span></a>
    <a class="major{' active' if mode=='brains' else ''}" href="/?view=brains">Agent brains <span>{len(b.ROLES)}</span></a>
    <a class="major{' active' if mode=='portfolio' else ''}" href="/?view=portfolio">Research portfolio</a>
    <a class="major{' active' if mode=='ticker_ml' else ''}" href="/?view=ticker_ml">Ticker-specific ML</a>
    <a class="major{' active' if mode=='supervisor' else ''}" href="/?view=supervisor">Supervisor</a>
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
        if len(self.path)>1024:
            return self.send_error(414)
        mime = 'text/html'
        args = {k:v[0] for k,v in parse_qs(url.query).items()}
        if url.path=='/daily.js':
            mime = 'text/javascript'
            html = (b.HOME/'collaboration'/'daily.js').read_bytes()
        elif url.path=='/daily':
            html = daily.render(b.HOME,args.get('day','')).encode()
        elif url.path=='/':
            html = render(args).encode()
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Length',str(len(html)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(html)


if __name__=='__main__':
    ThreadingHTTPServer((HOST,PORT),Handler).serve_forever()
