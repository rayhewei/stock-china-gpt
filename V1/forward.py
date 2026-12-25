"""Prospective local shadow ledger. Never publishes or approves a signal."""
import argparse
from datetime import datetime,timedelta,timezone
import json
import os
import re
import sqlite3
from uuid import uuid4
import pandas as pd
from market_data import HERE,load_market
from run import evaluate_masks,stats
from models import BASE_NAMES

ZONE = timezone(timedelta(hours=8))
STORE = HERE/'state'/'forward'
OUT = HERE/'out'
POLICIES = ('expansion','peer_strength','relative_strength','selective','industry','fundamental','confirmed')
NEURAL = ('generative','financial_transformer')
SOURCES = {5:('context','collaboration',*NEURAL),10:('context','collaboration','ten')}


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def freeze(path,data):
    """Publish complete files atomically without replacing an earlier observation."""
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        tmp = path.with_suffix('.'+uuid4().hex+'.tmp')
        try:
            tmp.write_text(json.dumps(data,indent=2,allow_nan=False),encoding='utf8')
            try:
                os.link(tmp,path)
            except FileExistsError:
                pass
        finally:
            tmp.unlink(missing_ok=True)
    return read(path)


def volume_rebound(frame):
    # Today's volume rises after three positive days below their own prior 20-bar means.
    v = frame.volume.tail(24)
    if len(v)<24:
        return False
    return bool((v.iloc[-4:]>0).all() and v.iloc[-1]>v.iloc[-2]
                and (v<v.shift().rolling(20).mean()).iloc[-4:-1].all())


def capture(frames,day,horizon,*,source=None,breakout=None):
    """Build a single source or a combined in-memory view for older callers."""
    if source is None:
        data = capture(frames,day,horizon,source='base')
        for group in SOURCES[horizon]:
            extra = capture(frames,day,horizon,source=group,breakout=data['policies']['breakout'])
            if extra is None:
                data['missing'].append(group)
            else:
                data['policies'].update(extra['policies'])
                data['missing'].extend(extra['missing'])
        return data
    name = '5d10' if horizon==5 else '10d15'
    base = OUT if horizon==5 else OUT/name
    meta = read(base/'summary.json')
    if ((meta['asof'],meta['horizon'])!=(day,horizon) or not frames
            or meta.get('threshold_pct',horizon+5)!=horizon+5
            or meta.get('total',len(frames))!=len(frames)
            or not .95*len(frames)<=meta['coverage']<=len(frames)):
        raise ValueError('Wrong or incomplete close')
    policies,missing = {},[]
    def add(method,rows):
        if (method in policies or not rows.date.eq(day).all()
                or not set(rows.code)<=frames.keys() or rows.code.duplicated().any()):
            raise ValueError('Invalid forward input '+method)
        policies[method] = sorted(rows.code.tolist())
    if source=='base':
        signals = pd.read_csv(base/'latest.csv')
        from promotion import capture as capture_shadow
        capture_shadow(base,day,horizon,signals,add)
        for method in BASE_NAMES:
            add(method,signals[signals.method==method])
        # Freeze eligibility at issuance. Never infer a historical alert from
        # the latest method registry or from wins observed after the fact.
        screened = {}
        if 'qualifying_methods' in signals:
            from alert_policy import sample_gate
            picks = signals[signals.alert.eq(True)]
            if (len(picks)!=meta['alert_pairs'] or picks.code.nunique()!=meta['alerts']
                    or not sample_gate(picks.wins,picks.n).all()):
                raise ValueError('Inconsistent ticker screen')
            for method,group in picks.groupby('method'):
                if method not in BASE_NAMES:
                    if not re.fullmatch(r'challenger_[0-9]+',method):
                        raise ValueError('Unrecognized released method')
                    add(method,group)
            for code,group in picks.groupby('code'):
                if not group.qualifying_methods.eq(len(group)).all():
                    raise ValueError('Inconsistent corroboration count')
                screened[code] = sorted(group.method)
        return dict(policies=policies,missing=missing,universe=len(frames),
                    coverage=meta['coverage'],screened=screened)
    if source not in SOURCES[horizon]:
        raise ValueError('Unknown capture source')
    context = OUT/'context'
    if source not in NEURAL:
        info = read(context/'summary.json') if (context/'summary.json').exists() else {}
        if info.get('asof')!=day:
            return None
    if source=='context':
        rows = pd.read_csv(context/name/'latest_research.csv')
        if not rows.date.eq(day).all() or sorted(rows.code.tolist())!=breakout:
            raise ValueError('Breakout set changed')
        for policy in POLICIES:
            if policy in ('industry','fundamental','confirmed') and not info['sector_coverage']:
                missing.append(policy)
                continue
            add(policy,rows[rows[policy].eq(True)])
    elif source=='collaboration':
        from collaboration.experiments import shadow_policies
        for method,subset in shadow_policies(context/name,day,breakout).items():
            add(method,subset)
    # A new plan can enter shadow monitoring only after its design close.
    elif source=='ten':
        import organization
        directory = HERE/'memory'/'ten'
        plans = set()
        for path in sorted(directory.glob('????-??-??.json'))[-31:]:
            if path.stem>=day:
                continue
            plan = read(path)
            if plan.get('complete') and plan.get('date')==path.stem:
                filters = organization.choose(plan['ten_engineer'])
                plans.add(tuple(filters))
        if plans:
            decisions = pd.read_csv(context/name/'decisions.csv',low_memory=False)
            live = decisions[decisions.date==day]
            if sorted(live.code.tolist())!=breakout:
                raise ValueError('Inconsistent ten-session breakout set')
            for filters in sorted(plans):
                add('ten_'+'_'.join(filters),live[organization.masks(live,filters)])
    else:
        folder = OUT/source
        info = read(folder/'summary.json') if (folder/'summary.json').exists() else {}
        if info.get('asof')!=day:
            return None
        if info.get('stocks',len(frames))!=len(frames):
            raise ValueError('Neural universe changed')
        label = 'legacy24'
        if source=='financial_transformer':
            hardware = read(folder/'hardware.json')
            if hardware.get('asof')!=day or not re.fullmatch(r'[a-zA-Z0-9_-]+',hardware['checkpoint']):
                raise ValueError('Inconsistent GPU checkpoint')
            label = 'gpu_'+hardware['checkpoint']
        scores = pd.read_csv(folder/'latest_research.csv')
        if (not scores.date.eq(day).all() or scores.duplicated(['method','code']).any()
                or not set(scores.code)<=frames.keys()):
            raise ValueError('Invalid neural scores')
        picks = scores[(scores.method=='pretrained') & scores.new_signal.eq(True)]
        if info.get('pretrained',{}).get('new_signals',len(picks))!=len(picks):
            raise ValueError('Incomplete neural scores')
        add(label,picks)
        if source=='generative':
            policies['legacy24_volume'] = [c for c in policies[label]
                                           if volume_rebound(frames[c].loc[frames[c].date<=day])]
    return dict(policies=policies,missing=missing)


def _created(snap,day,horizon):
    when = datetime.fromisoformat(snap['created'])
    if when.tzinfo is None:
        raise ValueError('Missing forward timezone')
    when = when.astimezone(ZONE)
    if (snap['day']!=day or snap['horizon']!=horizon or day!=when.date().isoformat()
            or (when.hour,when.minute)<(15,15)):
        raise ValueError('Invalid forward timestamp')
    return when


def _part(path,source):
    return path.parent/'sources'/path.stem/(source+'.json')


def snapshot(path,horizon):
    """Join only same-close, disjoint, immutable receipts. Legacy files stand alone."""
    snap = read(path)
    when = _created(snap,path.stem,horizon)
    if snap.get('format')!='sources-v1':
        return snap
    for source in SOURCES[horizon]:
        part = _part(path,source)
        if part.exists():
            extra = read(part)
            if (_created(extra,path.stem,horizon)<when or extra['source']!=source
                    or extra['base_created']!=snap['created']
                    or extra['policies'].keys() & snap['policies'].keys()):
                raise ValueError('Mismatched or duplicate forward receipt')
            snap['policies'].update(extra['policies'])
    return snap


def record(store,now,days,frames,horizon,*,early=False):
    if now.tzinfo is None:
        raise ValueError('Missing capture timezone')
    now = now.astimezone(ZONE)
    day = days[-1]
    if now.date().isoformat()!=day or (now.hour,now.minute)<(15,15):
        return dict(state='outside_capture_window')
    path = store/str(horizon)/(day+'.json')
    if not path.exists():
        data = capture(frames,day,horizon,source='base')
        freeze(path,dict(day=day,horizon=horizon,created=now.isoformat(),format='sources-v1',**data))
    base = read(path)
    if _created(base,day,horizon)>now:
        raise ValueError('Forward observation is in the future')
    if base.get('format')!='sources-v1' or 'breakout' not in base['policies']:
        return dict(state='frozen',base=base['created'])
    if base['universe']!=len(frames):
        raise ValueError('Forward universe changed')
    status = dict(base=base['created'])
    for source in SOURCES[horizon]:
        part = _part(path,source)
        if not part.exists():
            if early and source in NEURAL:
                status[source] = 'deferred'
                continue
            try:
                data = capture(frames,day,horizon,source=source,breakout=base['policies']['breakout'])
                if data is None:
                    status[source] = 'unavailable'
                    continue
            except (OSError,KeyError,TypeError,ValueError,AttributeError,RuntimeError,sqlite3.Error) as exc:
                # A bad optional feed must never erase or delay other forecasts.
                status[source] = 'invalid: '+type(exc).__name__
                print('Forward source unavailable',source,status[source],flush=True)
                continue
            freeze(part,dict(day=day,horizon=horizon,created=now.isoformat(),source=source,
                             base_created=base['created'],**data))
        receipt = read(part)
        status[source] = receipt['created']
        if receipt['missing']:
            status['missing_'+source] = receipt['missing']
    return status


def settle(store,days,frames,horizon):
    events,counts,last = [],{},{}
    for path in sorted((store/str(horizon)).glob('????-??-??.json')):
        snap = snapshot(path,horizon)
        day = snap['day']
        i = days.get_loc(day)
        for method,codes in snap['policies'].items():
            count = counts.setdefault(method,dict(closes=0,issued=0,overlaps=0))
            count['closes'] += 1
            if method.startswith('board_'):
                count['last_close'] = day
            for code in codes:
                key = (code,method)
                if i-last.get(key,-horizon)<horizon:
                    count['overlaps'] += 1
                    continue
                last[key] = i
                count['issued'] += 1
                if i+horizon>=len(days):
                    continue
                file = store/'outcomes'/str(horizon)/day/(method+'_'+code+'.json')
                if not file.exists():
                    d = frames[code]
                    result = next(evaluate_masks(code,d,days,{method:d.date==day},horizon))
                    freeze(file,json.loads(pd.Series(result).to_json()))
                result = read(file)
                if result['end']!=days[i+horizon]:
                    raise ValueError('Calendar changed after settlement')
                methods = snap.get('screened',{}).get(code,[])
                events.append(dict(result,qualifying_methods=len(methods) if method in methods else 0))
    table = pd.DataFrame.from_dict(counts,orient='index').rename_axis('method')
    done = pd.DataFrame(events)
    if events:
        table = table.join(stats(done,['method']))
    else:
        for col in ('n','wins','dates','precision','lower95'):
            table[col] = float('nan')
    table['pending'] = table.issued-table.n.fillna(0)
    return table,done


def ticker_results(dest,h,done):
    """Compare solo and corroborated calls within each ticker-method pair."""
    keys = ['code','method']
    pairs = pd.DataFrame(columns=keys+['n','wins','dates','precision','lower95'])
    split = pd.DataFrame(columns=[*pairs.columns,'corroborated'])
    if not done.empty:
        calls = done[done.qualifying_methods>0].copy()
        if not calls.empty:
            calls['corroborated'] = calls.qualifying_methods>1
            pairs = stats(calls,keys).reset_index()
            split = stats(calls,keys+['corroborated']).reset_index()
    pairs.to_csv(dest/f'{h}d_tickers.csv',index=False)
    split.to_csv(dest/f'{h}d_agreement.csv',index=False)
    cols = ['code','method','n','wins','precision','lower95']
    return dict(settled_pairs=len(pairs),settled_tickers=int(pairs.code.nunique()),
                examples=json.loads(pairs[cols].head(12).to_json(orient='records')),
                by_agreement=json.loads(split[cols+['corroborated']].head(12).to_json(orient='records')))


def main(*,early=False):
    frames,days = load_market()
    if sum(d.date.iloc[-1]==days[-1] for d in frames.values())<.95*len(frames):
        raise RuntimeError('Insufficient market coverage to settle')
    dest = OUT/'forward'
    dest.mkdir(parents=True,exist_ok=True)
    report = dict(asof=days[-1],research_only=True,capture={})
    for h in (5,10):
        report['capture'][str(h)] = record(STORE,datetime.now(ZONE),days,frames,h,early=early)
    for h in (5,10):
        if not (STORE/str(h)).exists():
            continue
        table,done = settle(STORE,days,frames,h)
        table.to_csv(dest/f'{h}d.csv')
        done.to_csv(dest/f'{h}d_outcomes.csv',index=False)
        report[str(h)] = json.loads(table.to_json(orient='index'))
        report.setdefault('tickers',{})[str(h)] = ticker_results(dest,h,done)
        import miss_review
        miss_review.ingest(HERE,h,done,days[-1])
        from collaboration.prospective import comparisons
        report.setdefault('board',{})[str(h)] = comparisons(done)
        print(h,'sessions',table.issued.sum(),'issued',len(done),'matured')
    tmp = dest/('summary.'+uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(report,indent=2))
    tmp.replace(dest/'summary.json')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--early',action='store_true',help='Freeze available research before neural inference')
    main(early=parser.parse_args().early)
