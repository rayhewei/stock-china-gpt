"""Reconcile frozen dashboard calls with V1 reports and unadjusted daily bars."""
import csv
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path


_INVALID = (OSError, ValueError, TypeError, KeyError, OverflowError, csv.Error)
_KEY = ('day', 'horizon', 'code', 'method')


def _require(condition):
    if not condition:
        raise ValueError('Inconsistent hit evidence')


def _day(text):
    _require(date.fromisoformat(text).isoformat() == text)
    return text


def _price(value):
    """V1 compares integer thousandths of a yuan to strict thresholds."""
    _require(not isinstance(value, bool))
    amount = float(value)
    units = round(amount * 1000)
    _require(units > 0 and math.isclose(units / 1000, amount, rel_tol=0, abs_tol=1e-9))
    return units


def _key(request, asof):
    day, h, code, method = (request[k] for k in _KEY)
    _require(_day(day) <= asof and type(h) is int and h in (5, 10))
    _require(re.fullmatch(r'(SH|SZ|BJ)[0-9]{6}', code))
    _require(re.fullmatch(r'breakout|pullback|reversal|logistic|challenger_[0-9]+', method))
    _require(type(request['close']) in (float, int))
    _price(request['close'])
    wins, n = request['wins'], request['n']
    _require(type(wins) is int and type(n) is int and 0 < wins <= n <= 366)
    _require((n >= 10 and wins * 10 > n * 9) or (n >= 3 and wins == n))
    _require(type(request['needHistory']) is bool and type(request['needOutcome']) is bool)
    _require(request['needHistory'] or request['needOutcome'])
    return day, h, code, method


def _rows(path):
    _require(not path.is_symlink())
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream, strict=True)
        _require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames))
        yield from reader


def _reports(path, pairs):
    """Read each horizon once, retaining only the requested pairs."""
    rows = defaultdict(list)
    if pairs:
        try:
            for row in _rows(path):
                pair = (row['code'], row['method'])
                if pair in pairs:
                    rows[pair].append(row)
        except _INVALID:
            # A missing report prevents history verification, not forward settlement.
            return {}
    return rows


def _bars(path, earliest, asof):
    data = {}
    for row in _rows(path):
        day = _day(row['date'])
        if earliest <= day <= asof:
            # Reject duplicate and malformed bars only in windows that use them.
            data[day] = None if day in data else row
    return data


def _bar(bars, day):
    if day not in bars:
        return None
    row = bars[day]
    _require(row and None not in row)
    op, hi, lo, close = (_price(row[k]) for k in ('open', 'high', 'low', 'close'))
    vol = float(row['volume'])
    _require(lo <= min(op, close) <= max(op, close) <= hi and 0 <= vol < math.inf)
    return op, hi, lo, close, vol


def _evaluate(days, bars, i, h, row=None):
    """Replay run.evaluate_masks on a complete horizon. Never use entry-day highs."""
    day, entry_day, end = days[i], days[i + 1], days[i + h]
    buy = _bar(bars, entry_day)
    tradable = buy and buy[4] > 0 and buy[1] > buy[2]
    window = [(d, _bar(bars, d)) for d in days[i + 2:i + h + 1]]
    sellable = [(d, bar[1]) for d, bar in window if bar and bar[4] > 0]
    first = None
    if tradable:
        factor = 110 if h == 5 else 115
        first = next(((d, p) for d, p in sellable if p * 100 > buy[0] * factor), None)

    if row is not None:
        # The CSV peak includes even zero-volume bars. Check it against the same
        # raw window, then display only the peak with positive trading volume.
        peak = max((bar[1] for _, bar in window if bar), default=0)
        reason = ('hit' if first else 'no_entry' if not tradable else
                  'missing_bar' if any(bar is None for _, bar in window) else
                  'flat_or_down' if peak <= buy[0] else 'below_threshold')
        _require(row['end'] == end and row['status'] == reason)
        _require(float(row['hit']) == int(bool(first)))
        _require(row['first_hit'] == (first[0] if first else ''))
        _require(_price(row['entry']) == buy[0] if buy else row['entry'] == '')
        if tradable and peak:
            _require(math.isclose(float(row['peak_return']), peak / buy[0] - 1,
                                  rel_tol=0, abs_tol=1e-9))
        else:
            _require(row['peak_return'] == '')

    if not first:
        status = ('no_entry' if not tradable else
                  'missing_bar' if any(bar is None for _, bar in window) else 'miss')
        return dict(status=status, end=end)
    peak_day, peak_high = max(sellable, key=lambda item: item[1])
    return dict(status='hit', day=day, entryDay=entry_day, entry=buy[0] / 1000,
                firstDay=first[0], firstHigh=first[1] / 1000, peakDay=peak_day,
                peakHigh=peak_high / 1000, end=end)


def _history(request, rows, days, index, bars):
    day, h = request['day'], request['horizon']
    since = (date.fromisoformat(day) - timedelta(days=365)).isoformat()
    completed = []
    for row in rows:
        issue = _day(row['date'])
        if since <= issue < day:
            i = index[issue]
            if i + h <= index[day]:
                completed.append((i, row))
    _require(len(completed) == request['n'])
    wins = []
    last = -h
    for i, row in sorted(completed, key=lambda pair: pair[0]):
        _require(i - last >= h and None not in row)
        last = i
        _require(_bar(bars, days[i])[3] == _price(row['close']))
        result = _evaluate(days, bars, i, h, row)
        if result['status'] == 'hit':
            wins.append(result)
    _require(len(wins) == request['wins'])
    return wins


def details(reports: Path, stock: Path, requests: list[dict], asof: str) -> list[dict]:
    """Return only independently verified history and/or fully matured outcomes."""
    if not requests:
        return []
    valid = []
    for request in requests:
        try:
            valid.append((_key(request, _day(asof)), request))
        except _INVALID:
            continue
    counts = Counter(key for key, _ in valid)
    valid = [(k, r) for k, r in valid if counts[k] == 1]
    if not valid:
        return []
    try:
        days = json.loads((reports / 'calendar.json').read_bytes())
        _require(isinstance(days, list) and days == sorted(set(_day(d) for d in days)))
        days = days[:days.index(asof) + 1]
        index = {d: i for i, d in enumerate(days)}
    except _INVALID:
        return []

    groups = defaultdict(list)
    wanted = defaultdict(set)
    for key, request in valid:
        day, h, code, method = key
        if day not in index:
            continue
        if request['needHistory']:
            wanted[h].add((code, method))
        elif index[day] + h >= len(days):
            continue
        groups[code].append((key, request))
    evidence = {h: _reports(base / 'signals.csv', wanted[h])
                for h, base in ((5, reports), (10, reports / '10d15'))}

    results = {}
    for code, batch in groups.items():
        try:
            start = min(k[0] for k, _ in batch)
            earliest = (date.fromisoformat(start) - timedelta(days=365)).isoformat()
            bars = _bars(stock / (code + '.csv'), earliest, asof)
        except _INVALID:
            continue
        for key, request in batch:
            day, h, _, method = key
            i = index[day]
            try:
                _require(_bar(bars, day)[3] == _price(request['close']))
            except _INVALID:
                continue
            record = dict(zip(_KEY, key))
            if request['needHistory']:
                try:
                    rows = evidence[h].get((code, method), ())
                    record['history'] = _history(request, rows, days, index, bars)
                except _INVALID:
                    pass
            if request['needOutcome'] and i + h < len(days):
                try:
                    record['outcome'] = _evaluate(days, bars, i, h)
                except _INVALID:
                    pass
            if 'history' in record or 'outcome' in record:
                results[key] = record
    return [results[k] for k, _ in valid if k in results]
