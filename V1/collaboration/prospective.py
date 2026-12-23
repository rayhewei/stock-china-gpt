"""Compare only mature, frozen board forecasts against their matching breakout cohort."""
import datetime as dt

ZONE = dt.timezone(dt.timedelta(hours=8))


def eligible_after(task):
    completed = dt.datetime.fromtimestamp(task['changed'],ZONE)
    cutoff = completed.replace(hour=9,minute=30,second=0,microsecond=0)
    last_excluded = completed.date()-dt.timedelta(days=int(completed<cutoff))
    return max(task['asof'],last_excluded.isoformat())


def paired(rows,name):
    from context_study import paired_interval
    fields = ['date','code','end','hit']
    keys = fields[:2]
    arm = rows.loc[rows.method==name,fields]
    base = rows.loc[rows.method==name+'_control',fields]
    if (arm.isna().any().any() or base.isna().any().any() or not base.hit.isin([0,1]).all()
            or arm.duplicated(keys).any() or base.duplicated(keys).any()
            or len(arm.merge(base,on=fields,how='inner'))!=len(arm)):
        return dict(status='mismatch')
    if not len(base):
        return dict(status='waiting')
    selected = base.set_index(keys).index.isin(arm.set_index(keys).index)
    mask = base.hit.notna() & selected
    ci = paired_interval(base,mask) if len(arm) else (None,None)
    return dict(status='measured' if len(arm) else 'abstained',
                coverage=len(arm)/len(base),delta=float(arm.hit.mean()-base.hit.mean()) if len(arm) else None,
                change95=list(ci),dates=int(arm.date.nunique()),control_dates=int(base.date.nunique()))


def comparisons(rows):
    if rows.empty:
        return {}
    data = rows[rows.method.str.startswith('board_')]
    names = {name.removesuffix('_control') for name in data.method.unique()}
    return {name:paired(data,name) for name in sorted(names)}


def describe(task,report,h):
    key = 'board_'+task['token'][:24]
    ledger = report.get(str(h),{})
    arm = ledger.get(key)
    control = ledger.get(key+'_control')
    if not arm and not control:
        day = eligible_after(task)
        if dt.datetime.now(ZONE).date().isoformat()<=day:
            return 'Awaiting first eligible close after '+day+' (Shanghai).'
        return 'No recorded forward close yet. Eligible after '+day+' (Shanghai).'
    if (not arm or not control or arm['closes']!=control['closes']
            or arm.get('last_close')!=control.get('last_close')):
        return 'Forward comparison unavailable. Incomplete paired records.'
    check = report.get('board',{}).get(str(h),{}).get(key,{})
    if check.get('status')=='mismatch':
        return 'Forward comparison withheld. Forecasts and control calls do not match.'
    def score(row):
        if not row['issued']:
            return 'no calls'
        pending = int(row['pending'])
        if not row.get('n'):
            return f'{pending} pending'
        return f"{int(row['wins'])}/{int(row['n'])} settled ({row['precision']:.2%}), {pending} pending"
    noun = 'close' if arm['closes']==1 else 'closes'
    parts = [f"{arm['closes']} recorded {noun} through {arm.get('last_close',report['asof'])}",
             'Combined '+score(arm),'Breakout '+score(control)]
    if check.get('status') in ('measured','abstained'):
        parts.append(f"Settled coverage {check['coverage']:.2%}")
        if check['delta'] is not None:
            parts.append(f"Change {check['delta']*100:+.2f} percentage points")
            lo,hi = check['change95']
            parts.append('Insufficient dates for a 95% interval' if lo is None else
                         f'95% interval {lo*100:+.2f} to {hi*100:+.2f} percentage points')
    return ' · '.join(parts)
