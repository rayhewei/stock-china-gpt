"""CUDA chart experiment. Raw OHLCV stays local, only score selected rows."""
import hashlib
import json
import numpy as np
import pandas as pd
from fetch import closed_tickers
import gpu_transformer as gpu
import torch
from torch import nn
import torch.nn.functional as F
from market_data import HERE, targets, CUTOFF, TEST

STATE = HERE/'state'/'vision'
NAMES = ('numeric','cnn','resnet','vit','contrastive')
H = (5,10)


def chart(x):
    """One pixel column per session. Channels are rising body, falling body, wick, volume, MA5."""
    o,h,l,c,v = x.unbind(-1)
    lo = l.amin(1,True)
    span = (h.amax(1,True)-lo).clamp_min(1e-6)
    def row(p):
        return (23-23*(p-lo)/span).round().unsqueeze(1)
    y = torch.arange(24,device=x.device)[None,:,None]
    body = (y>=row(torch.maximum(o,c))) & (y<=row(torch.minimum(o,c)))
    ma = c.unfold(1,5,1).mean(-1)
    return torch.stack([body & (c>=o)[:,None],body & (c<o)[:,None],
                        (y>=row(h)) & (y<=row(l)),
                        y>=24-(v/v.amax(1,True).clamp_min(1)*23).round()[:,None],
                        F.pad(y==row(ma),(4,0))],1).float()


def views(x):
    short = chart(x[:,-20:]).repeat_interleave(3,-1)
    return torch.cat([chart(x),short],1)


def numeric(x):
    p = x[:,:,3:4]
    prev = torch.cat([x[:,:1,:1],p[:,:-1]],1)
    v = x[:,:,4:].log1p()
    return torch.cat([(x[:,:,:4]/prev.clamp_min(.001)-1)*25,
                      v-v.mean(1,True)],2).clamp(-6,6).reshape(len(x),20,15)


class Encoder(nn.Module):
    def __init__(self,kind):
        super().__init__()
        self.kind = kind
        if kind in ('numeric','vit'):
            self.embed = nn.Linear(15,32) if kind=='numeric' else nn.Conv2d(10,32,(8,12),(8,12))
            self.pos = nn.Parameter(torch.randn(1,20 if kind=='numeric' else 15,32)*.02)
            self.block = nn.TransformerEncoderLayer(32,4,64,dropout=0,batch_first=True)
        else:
            self.conv = nn.Sequential(nn.Conv2d(10,16,3,2,1),nn.BatchNorm2d(16),nn.GELU(),
                                      nn.Conv2d(16,32,3,2,1),nn.BatchNorm2d(32),nn.GELU())
            if kind=='resnet':
                self.res = nn.Sequential(nn.Conv2d(32,32,3,padding=1),nn.BatchNorm2d(32),
                                         nn.GELU(),nn.Conv2d(32,32,3,padding=1))
        self.head = nn.Linear(32,2)

    def forward(self,x):
        if self.kind in ('numeric','vit'):
            z = self.embed(x)
            if self.kind=='vit':
                z = z.flatten(2).transpose(1,2)
            return self.block(z+self.pos).mean(1)
        z = self.conv(x)
        if self.kind=='resnet':
            z = F.gelu(z+self.res(z))
        return z.mean((2,3))


def contrast(net,img):
    # Positive pairs share price geometry but randomly hide auxiliary overlays.
    def augment():
        mask = torch.rand(len(img),10,1,1,device=img.device)>.4
        mask[:,[0,1,2,5,6,7]] = True
        return F.normalize(net(img*mask),dim=1)
    logits = augment() @ augment().T / .1
    return F.cross_entropy(logits,torch.arange(len(img),device=img.device))


def pack(frames,days):
    raw,train,valid,tests = [],[],[],[]
    offset = 0
    rng = np.random.default_rng(37)
    for k,d in enumerate(frames):
        if d.empty:
            continue
        raw.append(d[['open','high','low','close','volume']].to_numpy('float32'))
        ix = days.get_indexer(d.date)
        eligible = (np.arange(len(d))>=59) & (d.volume.to_numpy()>0)
        end = np.flatnonzero(eligible & (ix+10<days.searchsorted(CUTOFF)))
        val = np.flatnonzero(eligible & (ix>=days.searchsorted(CUTOFF)) & (ix<days.searchsorted(TEST)))
        test = np.flatnonzero(eligible & (ix>=days.searchsorted(TEST)))
        a = end[rng.random(len(end))<.035]
        b = val[rng.random(len(val))<.1]
        y = np.column_stack([targets(d,days,h) for h in H])
        train.append(np.column_stack([a+offset,y[a]]).astype('int32'))
        valid.append(b+offset)
        tests.append(np.column_stack([test+offset,ix[test],np.full(len(test),k),y[test]]).astype('int32'))
        offset += len(d)
    return (torch.as_tensor(np.concatenate(raw),device='cuda'),np.concatenate(train),
            np.concatenate(valid),np.concatenate(tests))


def fit(raw,train):
    path = STATE/'v1.pt'
    torch.manual_seed(37)
    nets = nn.ModuleDict({name:Encoder(name) for name in NAMES}).cuda()
    if path.exists():
        nets.load_state_dict(torch.load(path,weights_only=True))
    else:
        data = torch.as_tensor(train,device='cuda')
        opt = torch.optim.AdamW(nets.parameters(),lr=.002)
        for i in range(600):
            batch = data[torch.randint(len(data),(384,),device='cuda')]
            x = raw[batch[:,:1]+torch.arange(-59,1,device='cuda')]
            img = views(x)
            loss = 0
            for name,net in nets.items():
                if name=='contrastive' and i<150:
                    loss = loss+contrast(net,img)
                else:
                    z = net(numeric(x) if name=='numeric' else img)
                    loss = loss+F.binary_cross_entropy_with_logits(net.head(z),batch[:,1:].float())
            opt.zero_grad()
            loss.backward()
            opt.step()
            if i%100==0:
                print(i,loss.item(),flush=True)
        if not torch.isfinite(loss):
            raise ValueError('Training diverged')
        torch.save(nets.state_dict(),path.with_suffix('.tmp'))
        path.with_suffix('.tmp').replace(path)
    return nets.eval(),hashlib.sha256(path.read_bytes()).hexdigest()


@torch.inference_mode()
def score(raw,ends,nets):
    result = []
    for batch in torch.as_tensor(ends,device='cuda').split(2048):
        x = raw[batch[:,None]+torch.arange(-59,1,device='cuda')]
        img = views(x)
        logits = [net.head(net(numeric(x) if name=='numeric' else img)) for name,net in nets.items()]
        result.append(torch.stack(logits,1).sigmoid().cpu().numpy())
    a = np.concatenate(result)
    if not np.isfinite(a).all():
        raise ValueError('Invalid predictions')
    return a


def main():
    device = gpu.require_gpu()
    STATE.mkdir(parents=True,exist_ok=True)
    codes = closed_tickers(HERE.parent)
    paths = [HERE.parent/'StockData'/(c+'.csv') for c in codes]
    calendar = set()
    for path in paths:
        with path.open('rb') as source:
            next(source)
            calendar.update(row[:10].decode() for row in source if row.strip())
    days = pd.Index(sorted(calendar))
    print('Loaded',len(codes),days[-1],flush=True)
    raw,train,val,test = pack((pd.read_csv(p) for p in paths),days)
    print('Packed',len(raw),len(train),len(val),len(test),flush=True)
    nets,key = fit(raw,train)
    limits = STATE/(key+'.json')
    if not limits.exists():
        from forward import freeze
        cal = score(raw,val,nets)
        freeze(limits,dict(n=len(val),cutoffs=np.quantile(cal,.99,axis=0).tolist(),
                           agreement=np.quantile(cal[:,1:].mean(1),.95,axis=0).tolist()))
    scores = score(raw,test[:,0],nets)
    np.savez(STATE/'scores.tmp.npz',scores=scores,test=test,codes=codes,days=days.to_numpy(str),
             key=key,gpu=device['gpu'],train=len(train))
    (STATE/'scores.tmp.npz').replace(STATE/'scores.npz')
    print('Scored',len(scores),flush=True)


if __name__=='__main__':
    main()
