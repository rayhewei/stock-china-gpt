"""Prospective local shadow ledger. Never publishes or approves a signal."""
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
from uuid import uuid4
import pandas as pd
from market_data import HERE,load_market
from run import evaluate_masks,stats
from models import BASE_NAMES

ZONE = timezone(timedelta(hours=8))
STORE = HERE/'state'/'forward'
OUT = HERE/'out'
POLICIES = ('expansion','peer_strength','relative_strength','selective','industry','fundamental','confirmed')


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


def capture(frames,day,horizon):
    name = '5d10' if horizon==5 else '10d15'
    base = OUT if horizon==5 else OUT/name
    meta = read(base/'summary.json')
    if (meta['asof'],meta['horizon'])!=(day,horizon) or meta['coverage']<.95*len(frames):
        raise ValueError('Wrong or incomplete close')
    policies,missing = {},[]
    def add(method,rows):
        if not rows.date.eq(day).all() or not set(rows.code)<=frames.keys() or rows.code.duplicated().any():
            raise ValueError('Invalid forward input '+method)
        policies[method] = sorted(rows.code.tolist())
    signals = pd.read_csv(base/'latest.csv')
    from promotion import capture as capture_shadow
    capture_shadow(base,day,horizon,signals,add)
    for method in BASE_NAMES:
        add(method,signals[signals.method==method])
    context = OUT/'context'
    if (context/'summary.json').exists() and read(context/'summary.json')['asof']==day:
        rows = pd.read_csv(context/name/'latest_research.csv')
        if sorted(rows.code.tolist())!=policies['breakout']:
            raise ValueError('Breakout set changed')
        for policy in POLICIES:
            if policy in ('industry','fundamental','confirmed') and not read(context/'summary.json')['sector_coverage']:
                missing.append(policy)
                continue
            add(policy,rows[rows[policy].eq(True)])
    else:
        missing.append('context')
    if 'context' not in missing:
        try:
            from collaboration.experiments import shadow_policies
            for method,subset in shadow_policies(context/name,day,policies['breakout']).items():
                add(method,subset)
        except Exception as exc:
            missing.append('collaboration')
            print('Board shadow unavailable',type(exc).__name__,flush=True)
    # A new plan can enter shadow monitoring only after its design close.
    if horizon==10 and 'context' not in missing:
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
            if sorted(live.code.tolist())!=policies['breakout']:
                raise ValueError('Inconsistent ten-session breakout set')
            for filters in sorted(plans):
                add('ten_'+'_'.join(filters),live[organization.masks(live,filters)])
    if horizon==5:
        for category in ('generative','financial_transformer'):
            folder = OUT/category
            if not (folder/'summary.json').exists() or read(folder/'summary.json')['asof']!=day:
                missing.append(category)
                continue
            label = 'legacy24' if category=='generative' else 'gpu_'+read(folder/'hardware.json')['checkpoint']
            scores = pd.read_csv(folder/'latest_research.csv')
            picks = scores[(scores.method=='pretrained') & scores.new_signal.eq(True)]
            add(label,picks)
            if label=='legacy24':
                policies['legacy24_volume'] = [c for c in policies[label] if volume_rebound(frames[c])]
    return dict(policies=policies,missing=missing,universe=len(frames),coverage=meta['coverage'])


def record(store,now,days,frames,horizon):
    day = days[-1]
    if now.date().isoformat()!=day or (now.hour,now.minute)<(15,15):
        return
    path = store/str(horizon)/(day+'.json')
    if not path.exists():
        data = capture(frames,day,horizon)
        freeze(path,dict(day=day,horizon=horizon,created=now.isoformat(),**data))


def settle(store,days,frames,horizon):
    events,counts,last = [],{},{}
    for path in sorted((store/str(horizon)).glob('????-??-??.json')):
        snap = read(path)
        day = snap['day']
        when = datetime.fromisoformat(snap['created']).astimezone(ZONE)
        if (day!=path.stem or snap['horizon']!=horizon or day!=when.date().isoformat()
                or (when.hour,when.minute)<(15,15)):
            raise ValueError('Invalid forward timestamp')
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
                events.append(result)
    table = pd.DataFrame.from_dict(counts,orient='index').rename_axis('method')
    done = pd.DataFrame(events)
    if events:
        table = table.join(stats(done,['method']))
    else:
        for col in ('n','wins','dates','precision','lower95'):
            table[col] = float('nan')
    table['pending'] = table.issued-table.n.fillna(0)
    return table,done


def main():
    frames,days = load_market()
    if sum(d.date.iloc[-1]==days[-1] for d in frames.values())<.95*len(frames):
        raise RuntimeError('Insufficient market coverage to settle')
    dest = OUT/'forward'
    dest.mkdir(parents=True,exist_ok=True)
    report = dict(asof=days[-1],research_only=True)
    for h in (5,10):
        record(STORE,datetime.now(ZONE),days,frames,h)
        if not (STORE/str(h)).exists():
            continue
        table,done = settle(STORE,days,frames,h)
        table.to_csv(dest/f'{h}d.csv')
        done.to_csv(dest/f'{h}d_outcomes.csv',index=False)
        report[str(h)] = json.loads(table.to_json(orient='index'))
        from collaboration.prospective import comparisons
        report.setdefault('board',{})[str(h)] = comparisons(done)
        print(h,'sessions',table.issued.sum(),'issued',len(done),'matured')
    tmp = dest/'summary.tmp'
    tmp.write_text(json.dumps(report,indent=2))
    tmp.replace(dest/'summary.json')


if __name__=='__main__':
    main()
