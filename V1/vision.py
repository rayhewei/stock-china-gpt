"""Paired chart evaluation, immutable shadow forecasts and independent LLM critiques."""
import datetime as dt
import hashlib
import json
import subprocess
import sys
from functools import lru_cache
import numpy as np
import pandas as pd
import forward
from architecture_eval import select, interval
from market_data import HERE

STATE = HERE/'state'/'vision'
OUT = HERE/'out'/'vision'
NAMES = ('numeric','cnn','resnet','vit','contrastive')
TASKS = {
    'chart_designer':'Audit 24-row chart scaling and 20/60-session windows. Propose one causal rendering ablation.',
    'visual_pattern_analyst':'Assess the visual-only evidence. Identify one testable price/volume pattern. Do not infer specific shapes from aggregate scores.',
    'cnn_researcher':'Compare CNN, residual CNN and contrastive CNN precision and uncertainty. Specify one controlled experiment.',
    'vision_transformer_researcher':'Compare the patch Transformer to the convolutional models. Identify one confound and a fix.',
    'multimodal_researcher':'Compare equal-weight CNN/numeric fusion and visual abstention against matched numeric calls. Quantify lost coverage.',
    'vision_auditor':'Independently audit leakage, sample sizes, multiple testing, abstention and forward evidence. Recommend rejection or continued shadow research only.'
}


def metrics(picks,total):
    n = len(picks)
    return dict(hits=int(picks.hit.sum()),calls=n,dates=int(picks.day.nunique()),
                precision=float(picks.hit.mean()) if n else None,coverage=n/total if total else None)


def evaluate(df,scores,limit,h):
    """Assess only mature rows. All rankings use stable ticker order on ties."""
    result,events = {},[]
    df = df.reset_index(drop=True)
    visual = scores[:,1:].mean(1)
    for name,s in zip((*NAMES,'hybrid'),[*scores.T,(scores[:,0]+scores[:,1])/2]):
        picks = select(df.assign(score=s),horizon=h)
        daily = picks.groupby('day').hit.mean()
        if name=='numeric':
            baseline = daily
        diff = (daily-baseline).dropna().to_numpy()
        result[name] = dict(**metrics(picks,len(df)),delta=float(diff.mean()),
                            paired95=interval(diff).tolist())
        events.append(picks.assign(method=name))
    calls = select(df.assign(score=scores[:,0]),limit['numeric'],h)
    kept = calls[visual[calls.index]>=limit['agreement']]
    for name,p in [('numeric_q99',calls),('visual_filter',kept)]:
        result[name] = metrics(p,len(df))
        events.append(p.assign(method=name))
    return result,pd.concat(events,ignore_index=True)


def existing(df,visual,threshold,h,asof):
    folder,name = ('generative','pretrained') if h==5 else ('gpu10','transformer60_999')
    path = HERE/'out'/folder
    if not (path/'signals.csv').exists() or forward.read(path/'summary.json')['asof']!=asof:
        return dict(unavailable=True)
    calls = pd.read_csv(path/'signals.csv')
    keys = calls.loc[calls.method==name,['date','code']]
    matched = keys.merge(df.assign(visual=visual),on=['date','code'],validate='one_to_one')
    return dict(method=name,matched=metrics(matched,len(df)),
                retained=metrics(matched[matched.visual>=threshold],len(df)))


def incumbent_comparison(calls,h,asof):
    """Pair existing top-five reports by date. Their history requirements can differ."""
    folder,file,name = (('generative','equal_budget.csv','pretrained') if h==5 else
                        ('gpu10','signals.csv','transformer60_top5'))
    path = HERE/'out'/folder
    if not (path/file).exists() or forward.read(path/'summary.json')['asof']!=asof:
        return dict(unavailable=True)
    ref = pd.read_csv(path/file)
    ref = ref[(ref.method==name) & ref.hit.notna()].copy()
    ref['hit'] = ref.hit.astype(int)
    if ref.empty or not ref.groupby('date').size().eq(5).all():
        return dict(unavailable=True)
    daily = ref.groupby('date').hit.mean()
    rows = {}
    for method in (*NAMES,'hybrid'):
        challenger = calls[calls.method==method].groupby('date',observed=True).hit.mean()
        diff = (challenger-daily).dropna().to_numpy()
        if len(diff):
            rows[method] = dict(dates=len(diff),delta=float(diff.mean()),paired95=interval(diff).tolist())
    return dict(method=name,hits=int(ref.hit.sum()),calls=len(ref),precision=float(ref.hit.mean()),
                comparisons=rows)


class Histories:
    @lru_cache(maxsize=64)
    def __getitem__(self,code):
        return pd.read_csv(HERE.parent/'StockData'/(code+'.csv'))


def track(now,days,h,version,live,scores,limit):
    store = forward.STORE/'vision'/version
    day = days[-1]
    if day==now.date().isoformat() and (now.hour,now.minute)>=(15,15):
        blocked = {}
        for prior in days[max(0,len(days)-h):-1]:
            path = store/str(h)/(prior+'.json')
            if path.exists():
                for name,codes in forward.read(path)['policies'].items():
                    blocked.setdefault(name,set()).update(codes)
        policies = {}
        for name,s in zip((*NAMES,'hybrid'),[*scores.T,(scores[:,0]+scores[:,1])/2]):
            order = np.argsort(-s,kind='stable')
            allowed = ~live.code.isin(blocked.get(name,())).to_numpy()
            policies[name] = live.iloc[order[allowed[order]][:5]].code.tolist()
        mask = (scores[:,0]>=limit['numeric']) & ~live.code.isin(blocked.get('numeric_q99',())).to_numpy()
        policies['numeric_q99'] = live[mask].code.tolist()
        policies['visual_filter'] = live[mask & (scores[:,1:].mean(1)>=limit['agreement'])].code.tolist()
        forward.freeze(store/str(h)/(day+'.json'),dict(day=day,horizon=h,created=now.isoformat(),
                       policies=policies,version=version))
    if not list((store/str(h)).glob('????-??-??.json')):
        return {}
    table,_ = forward.settle(store,days,Histories(),h)
    return json.loads(table.to_json(orient='index'))


def report():
    import agents
    OUT.mkdir(parents=True,exist_ok=True)
    with np.load(STATE/'scores.npz') as data:
        key,days,codes = str(data['key']),pd.Index(data['days']),data['codes']
        test,scores = data['test'],data['scores']
        result = dict(asof=days[-1],gpu=str(data['gpu']),train_pool=int(data['train']),
                      universe=len(codes),research_only=True,model=key)
    close = forward.read(HERE/'out'/'summary.json')
    if (days[-1]!=close['asof'] or len(codes)!=close['total'] or close['coverage']<.95*len(codes)
            or not np.isfinite(scores).all()):
        raise RuntimeError('Inconsistent vision snapshot')
    calibration = forward.read(STATE/(key+'.json'))
    result['calibration_sample'] = calibration['n']
    version = hashlib.sha256((key+json.dumps(calibration,sort_keys=True)).encode()).hexdigest()[:16]
    order = np.lexsort((codes[test[:,2]],test[:,1]))
    test,scores = test[order],scores[order]
    day = test[:,1]
    df = pd.DataFrame(dict(day=day,code=pd.Categorical.from_codes(test[:,2],codes),
                           date=pd.Categorical.from_codes(day,days)))
    live = day==len(days)-1
    result['latest_eligible'] = int(live.sum())
    for j,h in enumerate((5,10)):
        mature = day+h<len(days)
        sub = df[mature].assign(hit=test[mature,3+j])
        s = scores[mature,:,j]
        limit = dict(numeric=calibration['cutoffs'][0][j],agreement=calibration['agreement'][j])
        rows,calls = evaluate(sub,s,limit,h)
        calls.to_csv(OUT/f'calls_{h}.csv',index=False)
        agents.save(OUT/f'incumbent_{h}.json',dict(asof=days[-1],**incumbent_comparison(calls,h,days[-1])))
        result[str(h)] = dict(last_mature=days[-1-h],eligible=len(sub),methods=rows,
                              existing=existing(sub,s[:,1:].mean(1),limit['agreement'],h,days[-1]),
                              forward=track(dt.datetime.now(forward.ZONE),days,h,version,
                                            df[live],scores[live,:,j],limit))
    agents.save(OUT/'summary.json',result)
    print(json.dumps(result),flush=True)
    return result


def daily(api):
    close = forward.read(HERE/'out'/'summary.json')
    if not close['total'] or close['coverage']<.95*close['total']:
        raise RuntimeError('Insufficient vision coverage')
    path = api.MEM/'vision'/(api.SLOT.strftime('%Y-%m-%d-%H%M')+'.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    prior = OUT/'summary.json'
    cached = forward.read(prior) if prior.exists() else {}
    if (cached.get('asof'),cached.get('universe'))!=(close['asof'],close['total']):
        import dispatch
        with dispatch.measure(HERE,'vision','gpu_job'):
            subprocess.run([sys.executable,str(HERE/'vision_gpu.py')],check=True,cwd=HERE)
        evidence = report()
    else:
        evidence = cached
    # Reuse completed reviews only for identical evidence. Retry individual missing roles.
    digest = hashlib.sha256(json.dumps(evidence,sort_keys=True).encode()).hexdigest()
    archive = path.parent/'reviews'/(digest+'.json')
    archive.parent.mkdir(exist_ok=True)
    record = forward.read(archive) if archive.exists() else dict(
        model=api.MODEL,asof=evidence['asof'],evidence=digest,results=evidence)
    def save():
        api.save(archive,record)
        api.save(path,dict(record,date=api.TODAY,slot=api.SLOT.hour))
    save()
    context = dict(evidence)
    for h in (5,10):
        audit = OUT/f'incumbent_{h}.json'
        if audit.exists() and (comparison:=forward.read(audit))['asof']==evidence['asof']:
            context[f'existing_top5_{h}'] = comparison
    for role,task in TASKS.items():
        if role in record:
            continue
        record[role] = api.ask(role,task,json.dumps(context))
        save()
    record.update(complete=True,decision='research_only')
    save()


if __name__=='__main__':
    report()
