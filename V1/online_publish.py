"""Publish validated close screens from V1's main-branch GitHub Actions workflow."""
import argparse
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit


ENDPOINT = 'https://stockchina-v1.open-mole-5662.chatgpt.site/api/ingest'
REPOSITORY = 'rayhewei/stock-china-gpt'
WORKFLOW = REPOSITORY+'/.github/workflows/v1.yml@refs/heads/main'
HORIZONS = (5, 10)
MAX_DETAIL_BYTES = 650_000
MAX_DETAIL_RECORDS = 25


def _trusted(env):
    return (env.get('GITHUB_REPOSITORY') == REPOSITORY
            and env.get('GITHUB_REF') == 'refs/heads/main'
            and env.get('GITHUB_WORKFLOW_REF') == WORKFLOW
            and env.get('GITHUB_EVENT_NAME') in ('schedule', 'workflow_dispatch'))


def _encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':')).encode('utf-8')


def prepare(env):
    # Only the unprivileged monitor loads V1 code and its dependencies.
    from online_snapshot import snapshot, StaleClose
    delivered = [h for h in HORIZONS if env.get('MODE') == 'daily'
                 and env.get(f'NOTIFY_{h}') == 'success']
    try:
        data = snapshot(Path(__file__).resolve().parent, delivered=delivered)
    except StaleClose:
        print('No fresh close. Dashboard update skipped.')
        return
    # Only a digest and delivery flags cross the job boundary via Actions outputs.
    with open(env['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
        print('digest='+sha256(_encode(data)).hexdigest(), file=output)
        print('delivered='+','.join(map(str, delivered)), file=output)


def _rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        yield from csv.DictReader(stream, strict=True)


def _from_reports(folder, delivered):
    """Recover the exact snapshot from the existing V1-reports artifact, without running it."""
    day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    targets = {}
    prices = {}
    for h, base in ((5, folder), (10, folder/'10d15')):
        meta = json.loads((base/'summary.json').read_bytes())
        if meta['asof'] != day or meta['horizon'] != h:
            raise ValueError('Stale or mismatched report')
        targets[str(h)] = dict(total=meta['total'], coverage=meta['coverage'], qualified=[], signals=[])
        for row in _rows(base/'alerts.csv'):
            prices[h, row['code'], row['method']] = float(row['close'])
    for row in _rows(folder/f'qualified-{day}.csv'):
        h = int(row['Trading sessions'])
        record = dict(code=row['Ticker'], name=row['Chinese name (中文简称)'], method=row['Method'],
                      wins=int(row['Historical wins']), n=int(row['Completed predictions (365 days)']))
        target = targets[str(h)]
        target['qualified'].append(record)
        if row['Triggered at close'] == 'yes':
            close = prices.pop((h, record['code'], record['method']))
            target['signals'].append(dict(record, close=close, confirmed=str(h) in delivered))
    if prices:
        raise ValueError('Unmatched signal prices')
    return _encode(dict(day=day, targets=targets))


def _request(url, bearer, body=None):
    # HTTPSConnection never follows redirects, including redirects to another origin.
    if not isinstance(bearer, str) or not re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', bearer):
        raise ValueError('Invalid bearer')
    headers = {'Authorization': 'Bearer '+bearer, 'Accept': 'application/json',
               'User-Agent': 'stockchina-v1-dashboard'}
    if body is not None:
        headers['Content-Type'] = 'application/json; charset=utf-8'
    conn = HTTPSConnection(url.hostname, timeout=15)
    try:
        path = url.path + ('?'+url.query if url.query else '')
        conn.request('GET' if body is None else 'POST', path, body, headers)
        response = conn.getresponse()
        if response.status in (408, 429) or response.status >= 500:
            raise OSError('Temporary service failure')
        if not 200 <= response.status < 300:
            raise ValueError('Request rejected')
        # A backlog of pending alerts can exceed the small OIDC response limit.
        limit = 2_000_000 if body is not None else 65_536
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('Response too large')
        return json.loads(raw)
    finally:
        conn.close()


def _ingest(body, env):
    """Use a fresh GitHub identity scoped to this exact request on each attempt."""
    digest = sha256(body).hexdigest()
    url = urlsplit(env['ACTIONS_ID_TOKEN_REQUEST_URL'])
    if (url.scheme != 'https' or url.port not in (443, None) or url.username is not None
            or not (url.hostname or '').endswith('.actions.githubusercontent.com')
            or url.fragment or any(k.lower() == 'audience' for k, _ in parse_qsl(url.query, True))):
        raise ValueError('Invalid GitHub OIDC service')
    audience = urlencode({'audience': ENDPOINT+'#'+digest})
    url = url._replace(query=(url.query+'&' if url.query else '')+audience)
    for attempt in range(3):
        try:
            token = _request(url, env['ACTIONS_ID_TOKEN_REQUEST_TOKEN'])['value']
            return _request(urlsplit(ENDPOINT), token, body)
        except (OSError, HTTPException):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def probe(env):
    result = _ingest(_encode({'action': 'probe'}), env)
    if result not in ({'state': 'due'}, {'state': 'current'}):
        raise ValueError('Unexpected dashboard probe response')
    due = result['state'] == 'due'
    with open(env['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
        print('due=true' if due else 'due=false', file=output)
    print('Dashboard refresh due.' if due else 'No dashboard refresh due.')


def _verified_report(folder, env):
    body = _from_reports(folder, env.get('V1_DELIVERED', '').split(','))
    if sha256(body).hexdigest() != env['V1_DIGEST']:
        raise ValueError('Report differs from the validated monitor snapshot')
    return body


def publish(folder, env):
    result = _ingest(_verified_report(folder, env), env)
    if result.get('state') not in ('saved', 'unchanged'):
        raise ValueError('Ingest not acknowledged')
    print('Dashboard update accepted.')


def _details(folder, stock, requests, asof):
    # Isolated Python excludes the checkout from sys.path. Load just the trusted
    # sibling, never code from a downloaded report or the market-data directory.
    path = Path(__file__).resolve().with_name('online_hits.py')
    if not path.is_file() or path.is_symlink():
        raise ValueError('Missing hit calculator')
    spec = spec_from_file_location('_v1_online_hits', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.details(folder, stock, requests, asof)


def _detail_bodies(records, asof):
    """Bound each signed UTF-8 request, including the envelope and separators."""
    batch = []
    envelope = dict(action='hit-details', asof=asof, records=batch)
    empty = size = len(_encode(envelope))
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('Invalid hit record')
        length = len(_encode(record))
        if empty + length > MAX_DETAIL_BYTES:
            raise ValueError('Oversized hit record')
        if len(batch) == MAX_DETAIL_RECORDS or size + length + bool(batch) > MAX_DETAIL_BYTES:
            yield _encode(envelope)
            batch.clear()
            size = empty
        size += length + bool(batch)
        batch.append(record)
    if batch:
        yield _encode(envelope)


def hits(folder, stock, env):
    # _from_reports checks both horizons against today's date in Shanghai.
    day = json.loads(_verified_report(folder, env))['day']
    response = _ingest(_encode({'action': 'hit-requests'}), env)
    if (not isinstance(response, dict) or response.get('asof') != day
            or not isinstance(response.get('requests'), list)):
        raise ValueError('Invalid hit request list')
    if response['requests']:
        records = _details(folder, stock, response['requests'], day)
        if not isinstance(records, list):
            raise ValueError('Invalid hit details')
        for body in _detail_bodies(records, day):
            result = _ingest(body, env)
            if result.get('state') not in ('saved', 'unchanged'):
                raise ValueError('Hit details not acknowledged')
    print('Dashboard hit details checked.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('probe', help='Check whether the dashboard needs a fresh close.')
    commands.add_parser('prepare', help='Validate today’s screen and export the digest to GitHub.')
    commands.add_parser('publish', help='Check and send an existing report.').add_argument('folder', type=Path)
    detail = commands.add_parser('hits', help='Update historical and forward hit details for stored signals.')
    detail.add_argument('folder', type=Path)
    detail.add_argument('stock', type=Path)
    args = parser.parse_args(argv)
    try:
        if not _trusted(os.environ):
            raise ValueError('Untrusted workflow')
        if args.command == 'probe':
            probe(os.environ)
        elif args.command == 'prepare':
            prepare(os.environ)
        elif args.command == 'hits':
            hits(args.folder, args.stock, os.environ)
        else:
            publish(args.folder, os.environ)
    except Exception:
        # Never echo a response, credential, URL, or exception containing request details.
        print('Dashboard update failed during '+args.command+'.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
