"""Read a completed V1 screen and freeze its local dashboard record by close."""
from collections import Counter
import csv
import datetime as dt
import json
import math
import re
import subprocess

from alert_policy import eligible_methods, sample_gate
from fetch import closed_tickers
from forward import freeze
from models import BASE_NAMES


def _registry(root,horizon,revision):
    name = 'registry.json' if horizon==5 else 'registry_10d15.json'
    if revision is None:
        return json.loads((root/name).read_text(encoding='utf8'))
    # Match the data-only Git revision selected by run.py check.
    if not re.fullmatch('[0-9a-f]{40}',revision):
        raise ValueError('Invalid screen registry revision')
    return json.loads(subprocess.check_output(['git','show',revision+':V1/'+name],cwd=root,timeout=30))


def _rows(path,codes,live=False):
    required = {'code','method','wins','n','dates','precision'}
    if live:
        required.update(('date','close','alert','qualifying_methods'))
    with path.open(encoding='utf-8-sig',newline='') as stream:
        reader = csv.DictReader(stream,strict=True)
        if not required.issubset(reader.fieldnames or ()) or len(set(reader.fieldnames))!=len(reader.fieldnames):
            raise ValueError('Invalid header in '+path.name)
        result = {}
        for row in reader:
            key = row['code'],row['method']
            if (None in row or None in row.values() or key in result or key[0] not in codes
                    or not key[1]):
                raise ValueError('Invalid or duplicate ticker/method in '+path.name)
            result[key] = row
        return result


def _counts(row):
    # Pandas can emit 3.0 for a count after joining a signal without prior history.
    if not all(re.fullmatch(r'[0-9]+(?:\.0+)?',row[k]) for k in ('n','wins','dates')):
        raise ValueError('Non-integral historical sample')
    n,wins,dates = (int(row[k].split('.')[0]) for k in ('n','wins','dates'))
    if n<1 or wins>n or dates!=n or not math.isclose(float(row['precision']),wins/n):
        raise ValueError('Inconsistent historical sample')
    return wins,n


def _versions(paths):
    return [(s.st_mtime_ns,s.st_size) for s in (path.stat() for path in paths)]


def build(root,horizon,revision=None):
    """Validate one horizon independently. Screen signals never imply Slack delivery."""
    if horizon not in (5,10):
        raise ValueError('Unknown horizon')
    folder = root/'out' if horizon==5 else root/'out'/'10d15'
    paths = [folder/name for name in ('rolling_pairs.csv','rolling_over90.csv','latest.csv',
                                      'alerts.csv','summary.json')]
    versions = _versions(paths)
    # The rollups have no date column. run.py writes them before the dated
    # signals and publishes summary.json last. Reject interrupted replacements.
    if any(old[0]>new[0] for old,new in zip(versions,versions[1:])):
        raise ValueError('Incomplete screen update')
    meta = json.loads(paths[-1].read_text(encoding='utf8'))
    day = dt.date.fromisoformat(meta['asof'])
    shanghai = dt.timezone(dt.timedelta(hours=8))
    end = (dt.datetime.now(shanghai)-dt.timedelta(hours=15)).date()
    if day.isoformat()!=meta['asof'] or day>end or meta['horizon']!=horizon or meta['threshold_pct']!=horizon+5:
        raise ValueError('Invalid close or target')
    codes = set(closed_tickers(root.parent,day))
    total,coverage = meta['total'],meta['coverage']
    if (type(total)!=int or type(coverage)!=int or not codes or len(codes)!=total
            or not .95*total<=coverage<=total):
        raise ValueError('Insufficient or inconsistent market coverage')
    released = eligible_methods(BASE_NAMES,_registry(root,horizon,revision))
    pairs = {k:_counts(r) for k,r in _rows(paths[0],codes).items()}
    strong = {k:_counts(r) for k,r in _rows(paths[1],codes).items()}
    if strong!={k:(w,n) for k,(w,n) in pairs.items() if 10*w>9*n}:
        raise ValueError('Incomplete rolling screen')
    qualified = {k:dict(code=k[0],method=k[1],wins=w,n=n)
                 for k,(w,n) in sorted(strong.items()) if k[1] in released and sample_gate(w,n)}
    live = _rows(paths[2],codes,live=True)
    alerts = _rows(paths[3],codes,live=True)
    expected = {k:r for k,r in live.items() if k in qualified}
    counts = Counter(k[0] for k in expected)
    prices = {}
    for key,row in live.items():
        price = float(row['close'])
        history = None if all(not row[k] for k in ('wins','n','dates','precision')) else _counts(row)
        if (row['date']!=meta['asof'] or history!=pairs.get(key)
                or row['alert']!=str(key in expected) or int(row['qualifying_methods'])!=counts[key[0]]
                or not 0<price<math.inf or prices.setdefault(key[0],price)!=price):
            raise ValueError('Inconsistent close signals')
    if (alerts!=expected or len(alerts)!=meta['alert_pairs'] or len(counts)!=meta['alerts']
            or sum(v>1 for v in counts.values())!=meta['corroborated'] or versions!=_versions(paths)):
        raise ValueError('Inconsistent daily alert reports')
    signals = [dict(qualified[k],close=prices[k[0]]) for k in sorted(alerts)]
    return dict(asof=meta['asof'],horizon=horizon,coverage=coverage,total=total,
                qualified=list(qualified.values()),signals=signals)


def capture(root,horizon,revision=None):
    """Identical repeated scans are harmless. Keep the first accepted close intact."""
    data = build(root,horizon,revision)
    path = root/'state'/'daily_screen'/str(horizon)/(data['asof']+'.json')
    if freeze(path,data)!=data:
        raise ValueError('Daily screen differs from its archived close')
    from qualified_report import archived
    archived(root,data['asof'])
    return data
