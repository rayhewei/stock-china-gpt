"""Portable CPU inference and paired, research-only evaluation."""
import json
import sys
import numpy as np
import pandas as pd
from market_data import HERE,LENGTH,WIDTH,CUTOFF,TEST,features,load_market,targets

DEST = HERE/'checkpoints'
NAMES = ('pretrained','scratch')


def weights(name):
    with np.load(DEST/(name+'.npz'),allow_pickle=False) as f:
        return dict(f)


def predict(x,w):
    """Only the final query is needed for a single decoder block."""
    def linear(a,key):
        return a@w[key+'.weight'].T+w[key+'.bias']
    def norm(a,key):
        centered = a-a.mean(axis=-1,keepdims=True)
        z = centered/np.sqrt((centered**2).mean(axis=-1,keepdims=True)+1e-5)
        return z*w[key+'.weight']+w[key+'.bias']
    b,t,_ = x.shape
    h = linear(x,'input')+w['position'][:t]
    q,k,v = linear(norm(h,'norm1'),'qkv').reshape(b,t,3,4,WIDTH//4).transpose(2,0,3,1,4)
    scores = (q[:,:,-1:,:] @ k.swapaxes(-2,-1))/np.float32((WIDTH//4)**.5)
    exp = np.exp(scores-scores.max(axis=-1,keepdims=True))
    context = (exp/exp.sum(axis=-1,keepdims=True)@v).reshape(b,WIDTH)
    h = h[:,-1]+linear(context,'out')
    h += linear(np.maximum(0,linear(norm(h,'norm2'),'ff.0')),'ff.2')
    logits = linear(norm(h,'norm3'),'classify')[:,0]
    return 1/(1+np.exp(-np.clip(logits,-35,35)))


def score_frame(d,models,start):
    end = np.flatnonzero((d.date>=start)&(d.volume>0))
    end = end[end>=LENGTH]
    if not len(end):
        return end,{}
    x = features(d)[0]
    batch = x[end[:,None]+np.arange(1-LENGTH,1)]
    return end,{name:predict(batch,w) for name,w in models.items()}


def equal_budget(panel,days,out,k=5):
    # Same-sized daily portfolios, including low-confidence sessions. Diagnostic only.
    result = []
    for method in NAMES:
        last = {}
        for date,group in panel.sort_values([method,'code'],ascending=[False,True]).groupby('date'):
            i = days.get_loc(date)
            picks = 0
            for row in group.itertuples():
                if i-last.get(row.code,-5)<5:
                    continue
                last[row.code] = i
                result.append((date,row.code,method,getattr(row,method),row.hit))
                picks += 1
                if picks==k:
                    break
    selected = pd.DataFrame(result,columns=['date','code','method','score','hit'])
    selected.to_csv(out/'equal_budget.csv',index=False)
    return selected


def paired_interval(comparison):
    # Resample the same five-session date blocks for both daily selection policies.
    paired = comparison.groupby(['date','method']).hit.mean().unstack().dropna()
    if len(paired)<5:
        return None
    diff = (paired.pretrained-paired.scratch).to_numpy()
    rng = np.random.default_rng(351)
    start = rng.integers(0,len(diff),size=(5000,(len(diff)+4)//5))
    idx = ((start[:,:,None]+np.arange(5))%len(diff)).reshape(5000,-1)[:,:len(diff)]
    return np.quantile(diff[idx].mean(axis=1),[.025,.975]).tolist()


def evaluate(frames,calendar,out,*,freeze=False,models=None,scorer=score_frame,dest=DEST):
    from run import evaluate_masks
    out.mkdir(parents=True,exist_ok=True)
    if models is None:
        models = {n:weights(n) for n in NAMES}
    if freeze:
        # Fixed top 1% of pooled 2025 scores. No target or 2026 data in this fit.
        val = [scorer(d[d.date<TEST],models,CUTOFF)[1] for d in frames.values()]
        limits = {n:float(np.quantile(np.concatenate([s[n] for s in val if s]),.99)) for n in NAMES}
        (dest/'limits.json').write_text(json.dumps(limits,indent=2)+'\n')
    else:
        limits = json.loads((dest/'limits.json').read_text())
    events,latest,errors,panel = [],[],[],[]
    for code,d in frames.items():
        idx,scores = scorer(d,models,TEST)
        if not len(idx):
            continue
        mature = calendar.get_indexer(d.date)[idx]+5<len(calendar)
        y = targets(d,calendar)[idx][mature]
        panel.append(pd.DataFrame(dict(code=code,date=d.date.to_numpy()[idx][mature],hit=y,
                                       **{n:s[mature] for n,s in scores.items()})))
        masks = {}
        for name,score in scores.items():
            mask = np.zeros(len(d),dtype=bool)
            mask[idx] = score>=limits[name]
            masks[name] = pd.Series(mask,index=d.index)
            errors.append((name,len(y),float(((score[mature]-y)**2).sum())))
            if d.date.iloc[idx[-1]]==calendar[-1]:
                latest.append((calendar[-1],code,name,float(score[-1]),limits[name],bool(mask[idx[-1]])))
        events.extend(evaluate_masks(code,d,calendar,masks))
    rows = pd.DataFrame(events,columns=['date','code','method','close','entry','end','status','hit','price_hit','first_hit','peak_return'])
    rows.to_csv(out/'signals.csv',index=False)
    live = pd.DataFrame(latest,columns=['date','code','method','score','cutoff','above_cutoff'])
    new = rows[rows.date==calendar[-1]]
    pairs = set(zip(new.code,new.method))
    live['new_signal'] = [(c,n) in pairs for c,n in zip(live.code,live.method)]
    live.sort_values(['method','score'],ascending=[True,False]).to_csv(out/'latest_research.csv',index=False)
    comparison = equal_budget(pd.concat(panel,ignore_index=True),calendar,out)
    result = dict(asof=calendar[-1],stocks=len(frames),research_only=True,
                  equal_budget_delta_95=paired_interval(comparison))
    for n in NAMES:
        sample = rows[(rows.method==n)&rows.hit.notna()]
        denom = sum(k for name,k,e in errors if name==n)
        matched = comparison[comparison.method==n]
        result[n] = dict(equal_budget_calls=len(matched),equal_budget_hits=int(matched.hit.sum()),
                         equal_budget_precision=float(matched.hit.mean()) if len(matched) else None,
                         cutoff=limits[n],calls=len(sample),hits=int(sample.hit.sum()),
                         precision=float(sample.hit.mean()) if len(sample) else None,
                         brier=sum(e for name,k,e in errors if name==n)/denom if denom else None,
                         evaluated_rows=denom,new_signals=int((new.method==n).sum()))
    (out/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
    print(result)
    return result


if __name__=='__main__':
    evaluate(*load_market(),HERE/'out'/'generative',freeze='--freeze' in sys.argv)
