"""Read-only close history for the local board. Screening never proves delivery."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from html import escape
import json
import re

from alert_policy import sample_gate
from ticker_names import load_names


ZONE = timezone(timedelta(hours=8))
HORIZONS = (5,10)


def _read(path):
    try:
        obj = json.loads(path.read_bytes())
        return obj if isinstance(obj,dict) else {}
    except (OSError,ValueError,RecursionError):
        return {}


def _day(value):
    try:
        return date.fromisoformat(value).isoformat()==value
    except (TypeError,ValueError):
        return False


def _pair(code,method):
    return (isinstance(code,str) and re.fullmatch(r'(?:SH|SZ|BJ)\d{6}',code)
            and isinstance(method,str) and 0<len(method)<=96)


def _supported(wins,n):
    return type(wins) is int and type(n) is int and sample_gate(wins,n)


def _confirmed(state):
    receipts = defaultdict(dict)
    for h in HORIZONS:
        for key,row in _read(state/'forward'/'confirmed_alerts'/f'{h}.json').items():
            parts = key.split('/')
            if len(parts)!=3 or not isinstance(row,dict):
                continue
            day,code,method = parts
            if (_day(day) and _pair(code,method) and _supported(row.get('prior_wins'),row.get('prior_n'))
                    and str(row.get('verified','')).startswith('Slack receipt')):
                receipts[day,h][code,method] = dict(code=code,method=method,wins=row['prior_wins'],
                                                    n=row['prior_n'],confirmed=True)
    return receipts


def _pairs(rows):
    if not isinstance(rows,list):
        raise ValueError('Missing close rows')
    pairs = {}
    for row in rows:
        key = row['code'],row['method']
        if not _pair(*key) or key in pairs or not _supported(row['wins'],row['n']):
            raise ValueError('Invalid ticker record')
        pairs[key] = dict(code=key[0],method=key[1],wins=row['wins'],n=row['n'])
    return pairs


def _panel(state,day,h,receipts):
    """Keep a missing screen distinct from a completed close with zero signals."""
    path = state/'daily_screen'/str(h)/f'{day}.json'
    archive = _read(path)
    qualified,signals,coverage = None,None,None
    try:
        if archive.get('asof')==day and archive.get('horizon')==h:
            total,count = archive['total'],archive['coverage']
            if not (type(total) is int and type(count) is int and 0<.95*total<=count<=total):
                raise ValueError('Insufficient coverage')
            qualified = _pairs(archive['qualified'])
            signals = _pairs(archive['signals'])
            if any(row!=qualified.get(key) for key,row in signals.items()):
                raise ValueError('Inconsistent screen')
            coverage = f'{count:,} / {total:,} covered'
    except (ValueError,TypeError,KeyError):
        qualified = signals = None
    if signals is None:
        # Older forward captures froze signalled methods only. Never reconstruct
        # earlier eligibility using today's registry or newly completed outcomes.
        frozen = _read(state/'forward'/str(h)/f'{day}.json')
        screened = frozen.get('screened')
        if (frozen.get('day')==day and frozen.get('horizon')==h and isinstance(screened,dict)
                and all(isinstance(ms,list) and ms and all(_pair(c,m) for m in ms)
                        for c,ms in screened.items())):
            signals = {(c,m):dict(code=c,method=m) for c,ms in screened.items() for m in ms}
    found = dict(signals or {})
    found.update(receipts.get((day,h),{}))
    return dict(qualified=qualified,signals=found,complete=signals is not None,coverage=coverage)


def _wins(row):
    if 'wins' not in row:
        return 'History unavailable'
    return f"{row['wins']}/{row['n']} · {row['wins']/row['n']:.2%}"


def _group(records):
    groups = defaultdict(list)
    for code,method in sorted(records):
        groups[code].append(records[code,method])
    return groups


def _ticker(code,names):
    name = names.get(code)
    label = f' <span class="daily-name" lang="zh-Hans">{escape(name)}</span>' if name else ''
    return escape(code)+label


def _horizon(h,panel,names):
    qualified = panel['qualified']
    tickers = _group(qualified or {})
    signals = _group(panel['signals'])
    n = str(len(tickers)) if qualified is not None else '—'
    fired = str(len(signals)) if panel['complete'] else (f'{len(signals)}+' if signals else '—')
    html = [f"""<div class="daily-target"><div class="daily-kpis">
            <strong>{h} sessions &nbsp; &gt;{h+5}%</strong>
            <span><b>{n}</b> qualified tickers</span>
            <span class="{'has-signals' if signals else ''}"><b>{fired}</b> Slack signals</span></div>"""]
    if tickers:
        def chip(code,rows):
            title = ' · '.join(f"{row['method']} {_wins(row)}" for row in rows)
            return (f'<span class="{"triggered" if code in signals else ""}" title="{escape(title)}">'
                    f'{_ticker(code,names)}</span>')
        html.append('<div class="daily-codes">'+''.join(chip(*item) for item in tickers.items())+'</div>')
        html.append(f"""<details id="daily-methods-{h}"><summary>Methods &amp; historical wins
            <span>{panel['coverage']}</span></summary><div class="scroll">
            <table><thead><tr><th>Ticker</th><th>Method</th><th>Historical wins</th></tr></thead><tbody>""")
        for code,rows in tickers.items():
            for row in rows:
                html.append(f"<tr><td>{_ticker(code,names)}</td><td>{escape(row['method'])}</td><td>{_wins(row)}</td></tr>")
        html.append('</tbody></table></div></details>')
    elif qualified is not None:
        html.append('<p>No released method met the historical requirement.</p>')
    elif signals and not panel['complete']:
        html.append('<p>Only confirmed receipts are available. The full screen was not archived.</p>')
    else:
        html.append('<p>Qualified list unavailable for this close.</p>')
    return ''.join(html)+'</div>'


def _signals(day,panels,prior,names):
    cards = []
    for h in HORIZONS:
        for code,rows in _group(panels[h]['signals']).items():
            methods = []
            for row in rows:
                status = 'Confirmed' if row.get('confirmed') else 'Delivery unverified'
                methods.append(f"""<div>{escape(row['method'])} · {_wins(row)}
                    <span class="{'verified' if row.get('confirmed') else ''}">{status}</span></div>""")
            cards.append(f"""<div class="daily-alert"><strong>{_ticker(code,names)}</strong>
                <small>{h}D &gt;{h+5}%</small>{''.join(methods)}</div>""")
    if not cards:
        return ''
    label = 'Previous Slack signals' if prior else 'Slack signals'
    return f"""<div class="daily-recent"><h3>{label} <time>{day}</time></h3>
        <div class="daily-alerts">{''.join(cards)}</div></div>"""


def render(root,selected='',today=None):
    state = root/'state'
    today = today or datetime.now(ZONE).date().isoformat()
    receipts = _confirmed(state)
    days = {day for day,h in receipts}
    for h in HORIZONS:
        for name in ('daily_screen','forward'):
            days.update(p.stem for p in (state/name/str(h)).glob('????-??-??.json') if _day(p.stem))
    days = sorted((day for day in days if day<=today),reverse=True)
    selected = selected if selected in days else ''
    current = selected or (days[0] if days else '')
    options = [f'<option value="">Latest · {days[0]}</option>' if days else '<option value="">Awaiting close</option>']
    options.extend(f'<option value="{day}"{" selected" if selected==day else ""}>{day}</option>' for day in days)
    html = [f"""<div class="daily-title"><h2>Daily market screen</h2>
            <span class="daily-refresh" role="status">Auto · 60s</span>
            <select aria-label="Shanghai market close" id="daily-date">{''.join(options)}</select></div>"""]
    if not current:
        return html[0]+'<p>Waiting for the first completed market screen.</p>'
    names = load_names(root)
    panels = {h:_panel(state,current,h,receipts) for h in HORIZONS}
    html.append('<div class="daily-grid">'+''.join(_horizon(h,panels[h],names) for h in HORIZONS)+'</div>')
    if any(p['signals'] for p in panels.values()):
        html.append(_signals(current,panels,False,names))
    elif not selected:
        # Bound the historical search. Older closes remain available in the selector.
        for day in days[1:31]:
            prior = {h:_panel(state,day,h,receipts) for h in HORIZONS}
            if any(p['signals'] for p in prior.values()):
                html.append(_signals(day,prior,True,names))
                break
    html.append("""<p class="daily-note">Shanghai close · Qualified by ticker and method over 365 days.
                Slack signals count distinct tickers per target. Only receipts confirm delivery.</p>""")
    return ''.join(html)
