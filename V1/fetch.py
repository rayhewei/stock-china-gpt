"""Download unadjusted daily OHLC prices in CNY and volume in shares from Sina."""
import argparse
import csv
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "StockData"
START = date(2015, 1, 1)
FIELDS = ["date", "open", "high", "low", "close", "volume"]
END = (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=15, minutes=15)).date()
API = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"


def update(code):
    path = DATA / (code + ".csv")
    rows = {}
    if path.exists():
        with path.open(encoding="utf8", newline="") as f:
            rows = {row["date"]: row for row in csv.DictReader(f)}
    last = date.fromisoformat(max(rows)) if rows else START
    count = max(20, (END - last).days + 10) if rows else max(3500, (END - START).days)
    url = f"{API}?symbol={code.lower()}&scale=240&ma=no&datalen={count}"
    with urlopen(Request(url, headers={"Referer": "https://finance.sina.com.cn/"}), timeout=20) as response:
        bars = json.load(response)
    if not bars or len(bars) == count and date.fromisoformat(bars[0]["day"]) > last:
        raise ValueError("missing history")
    changed = False
    for bar in bars:
        day = bar["day"]
        if not START <= date.fromisoformat(day) <= END:
            continue
        row = {"date": day, **{k: str(bar[k]) for k in FIELDS[1:]}}
        op, hi, lo, cl, vol = (float(row[k]) for k in FIELDS[1:])
        if not (0 < lo <= min(op, cl) <= max(op, cl) <= hi < math.inf and 0 <= vol < math.inf):
            raise ValueError(f"invalid bar {day}")
        if row != rows.get(day):
            rows[day] = row
            changed = True
    if not rows:
        raise ValueError("no completed sessions")
    if changed:
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows[k] for k in sorted(rows))
        tmp.replace(path)


def fetch(code):
    for attempt in range(4):
        try:
            update(code)
            return True
        except Exception as exc:
            if attempt == 3:
                print(code, exc, flush=True)
                return False
            time.sleep(2 ** attempt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("symbols", nargs="*")
    args = parser.parse_args()
    codes = list(dict.fromkeys(args.symbols or (ROOT / "StockTicker.txt").read_text(encoding="utf-8-sig").split()))
    if not codes or any(not re.fullmatch(r"(SH|SZ)\d{6}", c) for c in codes):
        parser.error("expected SH/SZ plus six digits")
    DATA.mkdir(exist_ok=True)
    failed = 0
    with ThreadPoolExecutor(args.workers) as pool:
        for i, ok in enumerate(pool.map(fetch, codes), 1):
            failed += not ok
            if i % 50 == 0 or i == len(codes):
                print(f"{i}/{len(codes)} processed, {failed} failed", flush=True)
    raise SystemExit(int(bool(failed)))
