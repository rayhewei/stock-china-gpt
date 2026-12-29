"""Chinese display names for V1. No network calls or changes to screening."""
import argparse
import csv
import json
from pathlib import Path
import re


def _valid(code, name):
    return (isinstance(code, str) and re.fullmatch(r'(?:SH|SZ|BJ)[0-9]{6}', code)
            and isinstance(name, str) and re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9*Ａ .-]{1,32}', name)
            and not name.startswith('-') and re.search(r'[\u3400-\u9fff]', name))


def load_names(root):
    """Read the same checked-in mapping locally and on fresh GitHub runners."""
    names = {}
    try:
        with (root/'ticker_names.csv').open(encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f, strict=True):
                code, name = row.get('code'), row.get('name_cn')
                if _valid(code, name):
                    # An ambiguous mapping stays unlabeled.
                    if names.setdefault(code, name) != name:
                        names[code] = None
    except (OSError, UnicodeError, csv.Error):
        return {}
    return {code:name for code,name in names.items() if name}


def build_names(root, source):
    """Map CNINFO's short names to the exchange-prefixed V1 universe."""
    codes = (root.parent/'StockTicker.txt').read_text(encoding='utf-8-sig').split()
    symbols = {c[2:]:c for c in codes}
    if not symbols or len(symbols)!=len(codes):
        raise ValueError('Empty universe or ambiguous six-digit codes')
    names = {}
    for entry in json.loads(source.read_bytes()):
        code = symbols.get(entry['code'])
        if not code or entry['category']!='A股':
            continue
        name = entry['zwjc'].strip()
        if not _valid(code,name) or names.setdefault(code,name)!=name:
            raise ValueError(f'Invalid or ambiguous short name for {code}')
    if len(names)!=len(codes):
        raise ValueError(f'Missing names for {len(codes)-len(names)} tickers')
    return names


if __name__=='__main__':
    parser = argparse.ArgumentParser(description='Build the V1 name directory from a local CNINFO A-share list.')
    parser.add_argument('source',type=Path)
    root = Path(__file__).resolve().parent
    names = build_names(root,parser.parse_args().source)
    with (root/'ticker_names.csv').open('w',encoding='utf-8',newline='') as f:
        writer = csv.writer(f,lineterminator='\n')
        writer.writerow(['code','name_cn'])
        writer.writerows(sorted(names.items()))
    print('Chinese ticker names',len(names))
