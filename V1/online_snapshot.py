"""Export only the dashboard fields of a matched pair of V1 screens, without network access."""
import argparse
from datetime import date, datetime, timedelta
import json
import math
from pathlib import Path
import re

from collaboration.daily import HORIZONS, ZONE, _confirmed, _pairs
from ticker_names import load_names


class StaleClose(ValueError):
    """The scheduler has no new market close to publish."""


def _target(screen, horizon, names, receipts, delivered):
    total, coverage = screen['total'], screen['coverage']
    if (screen['horizon'] != horizon or type(total) is not int or type(coverage) is not int
            or not 0 < .95 * total <= coverage <= total):
        raise ValueError('Invalid horizon or market coverage')
    # _pairs enforces the same sample gate and unpooled records as the local dashboard.
    qualified = _pairs(screen['qualified'])
    signals = _pairs(screen['signals'])
    if any(row != qualified.get(key) for key, row in signals.items()):
        raise ValueError('Signal missing its qualifying record')
    for (code, method), row in qualified.items():
        if not re.fullmatch(r'(?:breakout|pullback|reversal|logistic|challenger_[0-9]+)', method):
            raise ValueError('Unexpected method in screen')
        row['name'] = names.get(code, '')
    prices = {}
    alerts = []
    for raw in screen['signals']:
        code, method, close = raw['code'], raw['method'], raw['close']
        if (type(close) not in (float, int) or not 0 < close < math.inf
                or prices.setdefault(code, close) != close):
            raise ValueError('Invalid or inconsistent signal price')
        record = qualified[code, method]
        receipt = receipts.get((code, method))
        verified = (receipt is not None and receipt['wins'] == record['wins']
                    and receipt['n'] == record['n'])
        alerts.append(dict(record, close=close, confirmed=horizon in delivered or verified))
    return dict(total=total, coverage=coverage, qualified=list(qualified.values()), signals=alerts)


def snapshot(root, day=None, delivered=()):
    """Use today's validated reports or a specific archived pair. Delivery requires evidence."""
    root = Path(root)
    delivered = set(delivered)
    if any(type(h) is not int or h not in HORIZONS for h in delivered):
        raise ValueError('Unexpected delivery horizon')
    now = datetime.now(ZONE)
    if day is None:
        from daily_screen import build
        screens = [build(root, h) for h in HORIZONS]
        day = screens[0]['asof']
        if day != screens[1]['asof']:
            raise ValueError('Mismatched screen dates')
        if day != now.date().isoformat() or now.hour < 15:
            raise StaleClose('No fresh closing screen today')
    else:
        close = date.fromisoformat(day)
        if close.isoformat() != day or close > (now - timedelta(hours=15)).date():
            raise ValueError('Not a completed market date')
        archive = root/'state'/'daily_screen'
        screens = [json.loads((archive/str(h)/(day+'.json')).read_bytes()) for h in HORIZONS]
    names = load_names(root)
    receipts = _confirmed(root/'state')
    targets = {}
    for h, screen in zip(HORIZONS, screens):
        if screen['asof'] != day:
            raise ValueError('Wrong archive date')
        targets[str(h)] = _target(screen, h, names, receipts.get((day, h), {}), delivered)
    return dict(day=day, targets=targets)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Export a private JSON payload for the hosted dashboard.')
    parser.add_argument('--day', help='Read frozen local records for YYYY-MM-DD instead of live reports.')
    parser.add_argument('--delivered', type=int, choices=HORIZONS, action='append', default=[],
                        help='Confirmed successful Slack batch delivery for this horizon and close.')
    parser.add_argument('--output', required=True, type=Path, help='New temporary JSON path outside V1/out.')
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error('Use a new output path for each run')
    try:
        data = snapshot(Path(__file__).resolve().parent, args.day, args.delivered)
    except StaleClose:
        print('No fresh close. Dashboard update skipped.')
        return
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    with args.output.open('xb') as f:
        f.write(encoded)


if __name__ == '__main__':
    main()
