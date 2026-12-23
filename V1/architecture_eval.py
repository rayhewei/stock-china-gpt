"""Offline, paired daily evaluation for the GPU architecture study."""
import json
import numpy as np
import pandas as pd
from market_data import HERE, features, targets, load_market

OUT = HERE/'out'/'architecture_study'


def panel(frames, days, until='2027-01-01',horizon=5,include_pending=False):
    xs, rows, offset = [], [], 0
    for code,d in sorted(frames.items()):
        x = features(d)[0]
        xs.append(x)
        ix = days.get_indexer(d.date)
        end = np.flatnonzero((d.date>='2025-01-01') & (d.date<until) &
                             (d.volume>0) & (np.arange(len(d))>=240) & ((ix+horizon<len(days)) | include_pending))
        rows.append(pd.DataFrame(dict(code=code,day=ix[end],end=end+offset,
                                      hit=targets(d,days,horizon)[end])))
        offset += len(d)
    data = pd.concat(rows).sort_values(['day','code'],ignore_index=True)
    if include_pending:
        data['hit'] = data.hit.astype('boolean').mask(data.day+horizon>=len(days))
    return np.concatenate(xs),data


def select(df,limit=None,horizon=5):
    last, chosen = {}, []
    ranked = df if limit is None else df[df.score>=limit]
    for day,g in ranked.groupby('day'):
        n = 0
        for r in g.sort_values('score',ascending=False,kind='stable').itertuples():
            if day-last.get(r.code,-horizon)<horizon:
                continue
            last[r.code] = day
            chosen.append(r.Index)
            n += 1
            if limit is None and n==5:
                break
    return df.loc[chosen]


def compare(data,split,scores):
    if not np.isfinite(scores).all():
        raise ValueError('Nonfinite model scores')
    val = data.day<split
    cutoff = np.quantile(scores[val],.99)
    test = data[~val].assign(score=scores[~val])
    picks = select(test,cutoff)
    top = select(test)
    result = dict(cutoff=cutoff,calls=len(picks),hits=int(picks.hit.sum()),
                  precision=picks.hit.mean(),top_calls=len(top),top_hits=int(top.hit.sum()),
                  top_precision=top.hit.mean(),brier=((test.hit-test.score)**2).mean())
    return result,top.groupby('day').hit.mean()


def interval(diff):
    # Circular blocks retain nearby trading days in each paired resample.
    n = len(diff)
    starts = np.random.default_rng(42).integers(n,size=(5000,(n+9)//10,1))
    idx = ((starts+np.arange(10))%n).reshape(5000,-1)[:,:n]
    return np.quantile(diff[idx].mean(axis=1),[.025,.975])


def predictor(torch,flat,ends):
    @torch.inference_mode()
    def infer(net,path,length):
        with np.load(path,allow_pickle=False) as weights:
            net.load_state_dict({k:torch.from_numpy(v) for k,v in weights.items()})
        net.cuda().eval()
        offsets = torch.arange(1-length,1,device='cuda')
        with torch.autocast('cuda',dtype=torch.float16):
            return torch.cat([net(flat[e[:,None]+offsets])[:,-1].float().sigmoid()
                              for e in ends.split(512)]).cpu().numpy()

    return infer


def main(study=None,challenger=None,seeds=None):
    from architecture_study import CONFIGS, Network, ROOT, SEEDS, torch, gpu
    from train_gpt import MarketGPT
    out = study or OUT
    root = study or ROOT
    seeds = seeds or SEEDS
    models = ['transformer60',challenger] if challenger else list(CONFIGS)
    gpu.require_gpu()
    frames,days = load_market()
    x,data = panel(frames,days,'9999-12-31' if study else '2027-01-01')
    split = days.searchsorted('2026-01-01')
    print(len(data),days[data.day.max()],data[data.day>=split].hit.mean(),flush=True)
    flat = torch.from_numpy(x).cuda()
    ends = torch.as_tensor(data.end.to_numpy(copy=True),device='cuda')
    out.mkdir(parents=True,exist_ok=True)
    results,daily = [],{}

    infer = predictor(torch,flat,ends)

    def record(name,seed,scores,params):
        metrics,series = compare(data,split,scores)
        results.append(dict(model=name,seed=seed,params=params,**metrics))
        daily[name,str(seed)] = series
        print(name,seed,metrics['precision'],metrics['top_precision'],flush=True)


    for name in models:
        config = CONFIGS[name]
        scores = []
        for seed in seeds:
            folder = root/str(seed)
            info = json.loads((folder/(name+'.json')).read_text())
            if info['config']!=list(config):
                raise ValueError('Stale checkpoint')
            scores.append(infer(Network(*config),folder/(name+'.npz'),config[1]))
            record(name,seed,scores[-1],info['parameters'])
        record(name,'pair',np.mean(scores,axis=0),2*info['parameters'])
    net = MarketGPT()
    record('legacy24','original',infer(net,HERE/'checkpoints'/'pretrained.npz',24),
           sum(p.numel() for p in net.parameters()))
    for row in results:
        key = row['model'],str(row['seed'])
        base = 'pair' if key[1]=='original' else key[1]
        diff = (daily[key]-daily['transformer60',base]).to_numpy()
        lo,hi = interval(diff)
        row.update(delta=diff.mean(),low=lo,high=hi)
    pd.DataFrame(results).to_csv(out/'metrics.csv',index=False)
    table = pd.DataFrame(daily)
    table.index = days[table.index]
    table.to_csv(out/'daily.csv')


if __name__=='__main__':
    main()
