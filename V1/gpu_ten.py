"""Ten-session research. Freeze score cutoffs before examining post-2025 labels."""
import json
import hashlib
import numpy as np
import pandas as pd
from architecture_eval import panel,select,predictor,interval
from market_data import HERE,load_market
from run import stats

OUT = HERE/'out'/'gpu10'
MODELS = ('transformer60','gru120')


def policies(data,split,scores,limits):
    val = data.day<split
    test = data.loc[~val].copy()
    votes = []
    for name,values in scores.items():
        if not np.isfinite(values).all():
            raise ValueError('Invalid scores')
        test['score'] = values[~val]
        yield name+'_top5',select(test,horizon=10)
        for q in (.99,.999):
            key = name+'_'+str(int(1000*q))
            if key not in limits:
                limits[key] = float(np.quantile(values[val],q))
            yield key,select(test,limits[key],10)
            if q==.99:
                votes.append(values[~val]>=limits[key])
    test['score'] = np.mean(list(scores.values()),axis=0)[~val]
    yield 'consensus',select(test[np.logical_and.reduce(votes)],0,10)


def track(frames,days,report,latest,store,dest,now):
    from forward import freeze,settle,ZONE
    now = now.astimezone(ZONE)
    day = days[-1]
    if report['asof']!=day or not latest.date.eq(day).all() or report['horizon']!=10:
        raise ValueError('Mismatched ten-session close')
    if latest.duplicated(['method','code']).any() or not set(latest.code)<=frames.keys():
        raise ValueError('Invalid stock or duplicate call')
    if not set(latest.method)<=set(report['methods']):
        raise ValueError('Unknown policy')
    if day==now.date().isoformat() and (now.hour,now.minute)>=(15,15):
        policies = {report['version']+'_'+name:sorted(latest.loc[latest.method==name,'code'])
                    for name in report['methods']}
        freeze(store/'10'/(day+'.json'),dict(day=day,horizon=10,created=now.isoformat(),
               limits=report['limits'],policies=policies))
    if (store/'10').exists():
        table,done = settle(store,days,frames,10)
        table.to_csv(dest/'forward.csv')
        done.to_csv(dest/'forward_outcomes.csv',index=False)
        report['prospective'] = json.loads(table.to_json(orient='index'))


def main():
    from architecture_study import CONFIGS, Network, ROOT, SEEDS, torch, gpu
    gpu.require_gpu()
    torch.set_num_threads(3)
    root = ROOT/'10d15'
    frames,days = load_market()
    if sum(d.date.iloc[-1]==days[-1] for d in frames.values())<.95*len(frames):
        raise RuntimeError('Incomplete close')
    x,data = panel(frames,days,'9999-12-31',10,True)
    split = days.searchsorted('2026-01-01')
    infer = predictor(torch,torch.from_numpy(x).cuda(),
                      torch.as_tensor(data.end.to_numpy(copy=True),device='cuda'))
    scores = {}
    identity = hashlib.sha256()
    for name in MODELS:
        runs = []
        for seed in SEEDS:
            folder = root/str(seed)
            info = json.loads((folder/(name+'.json')).read_text())
            if info['config']!=list(CONFIGS[name]) or info['horizon']!=10 or info['seed']!=seed:
                raise ValueError('Incompatible weights')
            path = folder/(name+'.npz')
            identity.update(path.read_bytes())
            runs.append(infer(Network(*CONFIGS[name]),path,CONFIGS[name][1]))
            print('Scored',name,seed,flush=True)
        scores[name] = np.mean(runs,axis=0)
    version = identity.hexdigest()[:16]
    thresholds = root/(version+'.json')
    limits = json.loads(thresholds.read_text()) if thresholds.exists() else {}
    calls,methods = [],[]
    for name,picks in policies(data,split,scores,limits):
        methods.append(name)
        calls.append(picks.assign(method=name,date=days[picks.day]))
    if not thresholds.exists():
        thresholds.write_text(json.dumps(limits,indent=2))
    rows = pd.concat(calls,ignore_index=True)
    done = rows.dropna(subset=['hit']).copy()
    done['hit'] = done.hit.astype(int)
    done['price_hit'] = 0
    summary = stats(done,['method']).drop(columns=['price_hits','price_precision'])
    summary['coverage'] = summary.n/len(data[(data.day>=split)&data.hit.notna()])
    latest = rows[rows.date==days[-1]]
    paired = done[done.method.str.endswith('_top5')].groupby(['day','method']).hit.mean().unstack()
    diff = paired.gru120_top5-paired.transformer60_top5
    report = dict(asof=days[-1],version=version,horizon=10,threshold_pct=15,research_only=True,
                  last_mature=days[-11],methods=methods,
                  limits=limits,gru_minus_transformer_top5=interval(diff.to_numpy()).tolist(),
                  results=json.loads(summary.to_json(orient='index')))
    OUT.mkdir(parents=True,exist_ok=True)
    summary.to_csv(OUT/'comparison.csv')
    cols = ['date','method','code','score']
    latest[cols].to_csv(OUT/'latest_research.csv',index=False)
    rows[cols+['hit']].to_csv(OUT/'signals.csv',index=False)
    from forward import STORE,datetime,ZONE
    track(frames,days,report,latest,STORE/'gpu10',OUT,datetime.now(ZONE))
    tmp = OUT/'summary.tmp'
    tmp.write_text(json.dumps(report,indent=2))
    tmp.replace(OUT/'summary.json')
    print(summary.to_string())


if __name__=='__main__':
    main()
