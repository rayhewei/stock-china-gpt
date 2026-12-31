"""Read-only close history for the local board. Screening never proves delivery."""
from collections import defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from html import escape
import json
import math
import re

from alert_policy import sample_gate
from online_hits import details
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
            for row in archive['signals']:
                signals[row['code'],row['method']]['close'] = row.get('close')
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
    for key,receipt in receipts.get((day,h),{}).items():
        found[key] = {**found.get(key,{}),**receipt}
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


def _version(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns,stat.st_size
    except OSError:
        return None


@lru_cache(maxsize=32)
def _verified(root,asof,items,versions):
    """Scan each signal report once per selection and source revision."""
    requests = []
    for day,h,code,method,close,wins,n,history,outcome in items:
        if close is None:
            # Legacy receipts omitted the close. Use only the observed bar on
            # that receipt date, never the latest price or a new signal.
            try:
                with (root.parent/'StockData'/(code+'.csv')).open(encoding='utf-8-sig',newline='') as f:
                    close = float(next(row['close'] for row in csv.DictReader(f) if row['date']==day))
            except (OSError,ValueError,TypeError,KeyError,StopIteration,csv.Error):
                continue
        requests.append(dict(day=day,horizon=h,code=code,method=method,close=close,
                             wins=wins,n=n,needHistory=history,needOutcome=outcome))
    return details(root/'out',root.parent/'StockData',requests,asof)


def _matches(result,frozen):
    """Never promote a recomputed outcome over the immutable local ledger."""
    if result['end']!=frozen.get('end'):
        return False
    if result['status']=='hit':
        return (frozen.get('hit')==1 and frozen.get('status')=='hit'
                and frozen.get('entry')==result['entry'] and frozen.get('first_hit')==result['firstDay'])
    return frozen.get('hit')==0 and frozen.get('status') in {
        'miss':('flat_or_down','below_threshold'),'missing_bar':('missing_bar',),'no_entry':('no_entry',)
    }.get(result['status'],())


def _evidence(root,day,panels,receipts,today):
    state,out = root/'state',root/'out'
    asof = _read(out/'summary.json').get('asof')
    if not _day(asof) or not day<=asof<=today:
        return {}
    ledger,items = {},[]
    for h in HORIZONS:
        for (code,method),row in panels[h]['signals'].items():
            if 'wins' not in row or not re.fullmatch(r'breakout|pullback|reversal|logistic|challenger_[0-9]+',method):
                continue
            calls = {day:row}
            # The shadow ledger also contains unscreened experiments. Match
            # each outcome to a frozen alert or an independently verified receipt.
            for path in (state/'forward'/'outcomes'/str(h)).glob(f'????-??-??/{method}_{code}.json'):
                issued = path.parent.name
                if not _day(issued) or issued>day:
                    continue
                settled = _read(path)
                if (settled.get('date'),settled.get('code'),settled.get('method'))!=(issued,code,method):
                    continue
                if issued!=day:
                    prior = _panel(state,issued,h,receipts)['signals'].get((code,method),{})
                    if 'wins' not in prior:
                        continue
                    calls[issued] = prior
                ledger[issued,h,code,method] = settled
            for issued,call in sorted(calls.items()):
                record = ledger.get((issued,h,code,method),{})
                close = call.get('close')
                if close is None:
                    close = record.get('close')
                if close is not None and (type(close) not in (int,float) or not 0<close<math.inf):
                    continue
                items.append((issued,h,code,method,close,call['wins'],call['n'],issued==day,
                              bool(record) and close==record.get('close')))
    if not items:
        return {}
    paths = [out/'calendar.json',out/'signals.csv',out/'10d15'/'signals.csv']
    paths.extend(root.parent/'StockData'/(code+'.csv') for code in sorted({i[2] for i in items}))
    versions = tuple(map(_version,paths))
    verified = _verified(root,asof,tuple(items),versions)
    if versions!=tuple(map(_version,paths)):
        return {}
    evidence = defaultdict(dict)
    for item in verified:
        issued,h,code,method = (item[k] for k in ('day','horizon','code','method'))
        group = evidence[h,code,method]
        if 'history' in item:
            group['history'] = item['history']
        result = item.get('outcome')
        if result and _matches(result,ledger.get((issued,h,code,method),{})):
            if issued==day:
                group['status'] = result['status']
            if result['status']=='hit':
                group.setdefault('forward',[]).append(result)
    return evidence


def _hit_rows(day,h,code,method,evidence):
    record = evidence.get((h,code,method),{})
    history = record.get('history',[])
    prior = {r['day'] for r in history}
    html = [] if history else ['Historical hit prices unavailable<br>']
    for kind,rows in [('Historical',history),('Forward',record.get('forward',[]))]:
        if not rows:
            continue
        html.append(f'<details id="daily-{kind}-{day}-{h}-{code}-{method}"><summary>{kind} hits · {len(rows)}</summary>')
        for hit in reversed(rows):
            entry = hit['entry']
            note = ' · Also in history' if kind=='Forward' and hit['day'] in prior else ''
            html.append(f"""<div>Signal {hit['day']}{note}<br>Open {hit['entryDay']} · ¥{entry:.2f}
                <br>First hit {hit['firstDay']} · <b>{hit['firstHigh']/entry-1:+.2%}</b>
                <br>Peak {hit['peakDay']} · <b>{hit['peakHigh']/entry-1:+.2%}</b></div>""")
        html.append('</details>')
    label = {'hit':'Hit','miss':'Miss','no_entry':'No entry','missing_bar':'Missing bar'}
    html.append('Current call · '+label.get(record.get('status'),'Awaiting settlement'))
    return ''.join(html)


def _signals(day,panels,prior,names,root,receipts,today):
    cards = []
    evidence = _evidence(root,day,panels,receipts,today)
    for h in HORIZONS:
        for code,rows in _group(panels[h]['signals']).items():
            methods = []
            for row in rows:
                status = 'Confirmed' if row.get('confirmed') else 'Delivery unverified'
                methods.append(f"""<div>{escape(row['method'])} · {_wins(row)}
                    <span class="{'verified' if row.get('confirmed') else ''}">{status}</span>
                    {_hit_rows(day,h,code,row['method'],evidence)}</div>""")
            cards.append(f"""<div class="daily-alert"><strong>{_ticker(code,names)}</strong>
                <small>{h}D &gt;{h+5}%</small>{''.join(methods)}</div>""")
    if not cards:
        return ''
    label = 'Previous Slack signals' if prior else 'Slack signals'
    return f"""<div class="daily-recent"><h3>{label} <time>{day}</time></h3>
        <div class="daily-alerts">{''.join(cards)}</div>
        <p class="daily-note">Each gain is measured from the next session’s open to the first qualifying
        day’s high or the highest sellable price in the window. A forward hit may also appear in the
        historical record. Keep these counts separate.</p></div>"""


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
        html.append(_signals(current,panels,False,names,root,receipts,today))
    elif not selected:
        # Bound the historical search. Older closes remain available in the selector.
        for day in days[1:31]:
            prior = {h:_panel(state,day,h,receipts) for h in HORIZONS}
            if any(p['signals'] for p in prior.values()):
                html.append(_signals(day,prior,True,names,root,receipts,today))
                break
    html.append("""<p class="daily-note">Shanghai close · Qualified by ticker and method over 365 days.
                Slack signals count distinct tickers per target. Only receipts confirm delivery.</p>""")
    return ''.join(html)
