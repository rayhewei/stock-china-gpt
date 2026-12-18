"""Reproduce paired training. PyTorch required only for this script."""
import copy
import json
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/'state'/'torchlib'))
import torch
from torch import nn
import torch.nn.functional as F
import numpy as np
from market_data import HERE,LENGTH,WIDTH,SIZES,load_market,training_blocks


class MarketGPT(nn.Module):
    def __init__(self):
        super().__init__()
        self.input = nn.Linear(8,WIDTH)
        self.position = nn.Parameter(torch.randn(LENGTH,WIDTH)*.02)
        self.norm1 = nn.LayerNorm(WIDTH)
        self.qkv = nn.Linear(WIDTH,3*WIDTH)
        self.out = nn.Linear(WIDTH,WIDTH)
        self.norm2 = nn.LayerNorm(WIDTH)
        self.ff = nn.Sequential(nn.Linear(WIDTH,64),nn.ReLU(),nn.Linear(64,WIDTH))
        self.norm3 = nn.LayerNorm(WIDTH)
        self.generate = nn.Linear(WIDTH,sum(SIZES))
        self.classify = nn.Linear(WIDTH,1)

    def forward(self,x,pretrain=False):
        b,t,_ = x.shape
        h = self.input(x)+self.position[:t]
        q,k,v = self.qkv(self.norm1(h)).reshape(b,t,3,4,WIDTH//4).permute(2,0,3,1,4)
        z = F.scaled_dot_product_attention(q,k,v,is_causal=True)
        h = h+self.out(z.transpose(1,2).reshape(b,t,WIDTH))
        h = self.norm3(h+self.ff(self.norm2(h)))
        return self.generate(h) if pretrain else self.classify(h).squeeze(-1)


def fit(model,data,pretrain,epochs=2):
    rng = torch.Generator().manual_seed(781)
    opt = torch.optim.AdamW(model.parameters(),lr=.002 if pretrain else .001)
    x,t,y,valid = data
    losses = []
    for epoch in range(epochs):
        total = 0
        for idx in torch.randperm(len(x),generator=rng).split(256):
            logits = model(x[idx],pretrain)
            if pretrain:
                parts = logits.split(SIZES,-1)
                loss = sum(F.cross_entropy(a.flatten(0,1),t[idx,:,j].flatten()) for j,a in enumerate(parts))
            else:
                mask = valid[idx]
                loss = F.binary_cross_entropy_with_logits(logits[mask],y[idx][mask])
            opt.zero_grad(set_to_none=True)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(),1.)
            opt.step()
            total += loss.item()*len(idx)
        losses.append(total/len(x))
        print('epoch',epoch+1,losses[-1],flush=True)
    return losses


def main():
    torch.manual_seed(351)
    torch.set_num_threads(3)
    frames,cal = load_market()
    sets = [s for d in frames.values() if (s:=training_blocks(d,cal)) is not None]
    data = [torch.from_numpy(np.concatenate(a)) for a in zip(*sets)]
    data[2] = data[2].float()
    info = dict(seed=351,stocks=len(sets),next_bar_examples=data[0].shape[0]*LENGTH,
                supervised_examples=int(data[-1].sum()),torch=torch.__version__)
    print(info,flush=True)
    base = MarketGPT()
    model = copy.deepcopy(base)
    info['pretraining'] = fit(model,data,True)
    dest = HERE/'checkpoints'
    dest.mkdir(exist_ok=True)
    def save(net,name):
        weights = {k:v.detach().numpy() for k,v in net.state_dict().items()}
        np.savez_compressed(dest/(name+'.npz'),**weights)
    save(model,'generative')
    for name,net in [('pretrained',model),('scratch',base)]:
        print(name,flush=True)
        info[name] = fit(net,data,False)
        save(net,name)
    (dest/'training.json').write_text(json.dumps(info,indent=2)+'\n')


if __name__=='__main__':
    main()
