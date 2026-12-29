"""Human-readable V1 reports. Keep the original per-method screening evidence intact."""
import csv
import io
import json
from pathlib import Path
import shutil
from uuid import uuid4

from alert_policy import STANDARD_MIN
from ticker_names import load_names


def _write(path, rows):
    """Excel-compatible UTF-8. Publish only complete files."""
    buf = io.StringIO(newline='')
    csv.writer(buf).writerows(rows)
    content = buf.getvalue().encode('utf-8-sig')
    if path.exists() and path.read_bytes()==content:
        return
    tmp = path.with_suffix('.'+uuid4().hex+'.tmp')
    try:
        tmp.write_bytes(content)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def report(folder, screens, names, previous=None):
    """Generate one row per ticker, method and target, including inactive-on-close qualifiers."""
    five,ten = screens
    day = five['asof']
    if day!=ten['asof'] or (five['horizon'],ten['horizon'])!=(5,10):
        raise ValueError('Cannot combine unmatched screens')
    rows = [['Shanghai close','Trading sessions','Strict gain above (%)','Ticker','Chinese name (中文简称)',
             'Method','Historical wins','Completed predictions (365 days)','Historical precision',
             'Qualification','New vs previous close for target','Triggered at close']]
    for screen in (five,ten):
        horizon = screen['horizon']
        alerts = {(r['code'],r['method']) for r in screen['signals']}
        for row in sorted(screen['qualified'],key=lambda r:(r['code'],r['method'])):
            code,method = row['code'],row['method']
            wins,n = row['wins'],row['n']
            new = '' if previous is None else ('no' if code in previous[horizon] else 'yes')
            rows.append([day,horizon,horizon+5,code,names.get(code,''),method,wins,n,
                         f'{wins/n:.2%}','small perfect sample' if n<STANDARD_MIN else 'standard',
                         new,'yes' if (code,method) in alerts else 'no'])
    path = folder/f'qualified-{day}.csv'
    _write(path,rows)
    return path


def archived(root, day):
    """Publish the combined local CSV only after both archives are present."""
    folder = root/'state'/'daily_screen'
    def paths(d):
        return [folder/str(h)/f'{d}.json' for h in (5,10)]
    if not all(p.is_file() for p in paths(day)):
        return None
    previous = None
    earlier = [p.stem for p in (folder/'5').glob('????-??-??.json') if p.stem<day]
    if earlier and all(p.is_file() for p in paths(max(earlier))):
        previous = {h:{r['code'] for r in json.loads(p.read_bytes())['qualified']}
                    for h,p in zip((5,10),paths(max(earlier)))}
    return report(folder,[json.loads(p.read_bytes()) for p in paths(day)],load_names(root),previous)


def _label_csv(path, names):
    """Add the name to a GitHub artifact after the two raw screens have been checked."""
    with path.open(encoding='utf-8-sig',newline='') as f:
        header,*rows = csv.reader(f)
    if 'name_cn' in header:
        return
    i = header.index('code')
    header.insert(i+1,'name_cn')
    for row in rows:
        row.insert(i+1,names.get(row[i],''))
    _write(path,[header,*rows])


def publish_artifact(root):
    import daily_screen
    screens = [daily_screen.build(root,h) for h in (5,10)]
    names = load_names(root)
    # Never edit the timestamp-checked source data or the original Slack inputs.
    dest = root/'state'/'named_reports'
    shutil.copytree(root/'out',dest,dirs_exist_ok=True)
    report(dest,screens,names)
    for folder in (dest,dest/'10d15'):
        for filename in ('latest.csv','alerts.csv'):
            _label_csv(folder/filename,names)
    return dest


if __name__=='__main__':
    publish_artifact(Path(__file__).resolve().parent)
