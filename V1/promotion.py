"""Independent promotion controls for local and GitHub registry reviews."""
import datetime as dt
import inspect
import math
from pathlib import Path
import organization as org

HERE = Path(__file__).resolve().parent
REVIEWS = HERE/'promotion_reviews.json'


def identity(h,key,start,source):
    implementation = {name:(HERE/name).read_text(encoding='utf8') for name in
                      ('models.py','formula.py','features.py','candles.py','blend.py','run.py')}
    return org.fingerprint(dict(horizon=h,key=key,start=start,source=source,implementation=implementation))


def qualified(stats):
    if not isinstance(stats,dict):
        return False
    n,w,d = (stats.get(k) for k in ('n','wins','dates'))
    if not all(type(x) in (int,float) and math.isfinite(x) and x==int(x) for x in (n,w,d)) or not (n>=100 and 30<=d<=n and 0<=w<=n):
        return False
    p = w/n
    lower = (p+1.96**2/(2*n)-1.96*math.sqrt((p*(1-p)+1.96**2/(4*n))/n))/(1+1.96**2/n)
    return lower>.90


def authorized(h,key,start,source,asof,records=None):
    token = identity(h,key,start,source)
    r = (org.read(REVIEWS) if records is None else records).get(token,{})
    try:
        age = (dt.date.fromisoformat(asof)-dt.date.fromisoformat(r['asof'])).days
        return (0<=age<=14 and start<r['asof'] and r['horizon']==h and r['identity']==token
                and qualified(r['settled']) and all(r['votes'][k] is True for k in org.AUDITS))
    except (KeyError,TypeError,ValueError):
        return False


def capture(base,day,h,signals,add):
    meta = org.read(base/'shadow.json')
    if meta.get('asof')==day and meta.get('horizon')==h:
        for key,token in meta['identities'].items():
            add('shadow_'+token,signals[signals.method=='challenger_'+key])


def review(api,day):
    """Each auditor sees the same evidence without access to the other votes."""
    import pandas as pd
    import publish
    import run
    root = api.HERE/'out'
    fwd = org.read(root/'forward'/'summary.json')
    if fwd.get('asof')!=day:
        return
    for h,base in [(5,root),(10,root/'10d15')]:
        meta = org.read(base/'shadow.json')
        if meta.get('asof')!=day or meta.get('horizon')!=h:
            continue
        for key,token in meta['identities'].items():
            method = 'shadow_'+token
            row = fwd.get(str(h),{}).get(method,{})
            if not qualified(row):
                continue
            path = api.MEM/'promotion'/token/(day+'.json')
            path.parent.mkdir(exist_ok=True,parents=True)
            record = org.read(path)
            if record.get('complete'):
                continue
            events = pd.read_csv(root/'forward'/f'{h}d_outcomes.csv')
            sample = events[events.method==method]
            if (len(sample)!=row['n'] or sample.hit.sum()!=row['wins'] or sample.date.nunique()!=row['dates']
                    or sample.date.min()<=meta['starts'][key] or sample.end.max()>day
                    or sample.duplicated(['code','date']).any()):
                raise ValueError('Invalid forward evidence')
            context = dict(asof=day,horizon=h,identity=token,settled=row,start=meta['starts'][key],
                           source=meta['sources'][key],candidate=key,all_forward=fwd[str(h)],
                           failures=sample.status.value_counts().to_dict(),
                           implementation=inspect.getsource(run.evaluate_masks))
            if not record:
                record = dict(evidence=context,votes={})
            if record['evidence']!=context:
                raise ValueError('Forward evidence changed during independent review')
            for role in org.AUDITS:
                if role not in record['votes']:
                    record['votes'][role] = org.vote(api,role,context)
                    api.save(path,record)
            votes = {k:r['approve'] for k,r in record['votes'].items()}
            receipt = dict(asof=day,horizon=h,identity=token,settled=row,votes=votes)
            if all(votes.values()) and not authorized(h,key,context['start'],context['source'],day,{token:receipt}):
                raise ValueError('Invalid promotion receipt')
            # A veto also replaces any earlier approval in the GitHub registry.
            publish.receipt(token,receipt)
            record.update(complete=True,decision='approved' if all(votes.values()) else 'veto')
            api.save(path,record)
