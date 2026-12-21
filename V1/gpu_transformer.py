"""Local CUDA research model. No silent CPU fallback and no Slack publication."""
import argparse
import copy
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE/'state'
sys.path[:0] = [str(STATE/'cu118'),str(STATE/'torchlib')]
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
from market_data import SIZES, features, load_market, training_blocks
import gpt_eval

CONTEXT, WIDTH, HEADS, DEPTH = 60,64,4,2
DEST = STATE/'financial_transformer'
OUT = HERE/'out'/'financial_transformer'


class Block(nn.Module):
    def __init__(self):
        super().__init__()
        self.qkv = nn.Sequential(nn.LayerNorm(WIDTH),nn.Linear(WIDTH,3*WIDTH))
        self.proj = nn.Linear(WIDTH,WIDTH)
        self.ff = nn.Sequential(nn.LayerNorm(WIDTH),nn.Linear(WIDTH,WIDTH*4),
                                nn.GELU(),nn.Linear(WIDTH*4,WIDTH))

    def forward(self,x):
        b,t,_ = x.shape
        q,k,v = self.qkv(x).reshape(b,t,3,HEADS,WIDTH//HEADS).permute(2,0,3,1,4)
        z = F.scaled_dot_product_attention(q,k,v,is_causal=True)
        x = x+self.proj(z.transpose(1,2).reshape(b,t,WIDTH))
        return x+self.ff(x)


class FinancialTransformer(nn.Module):
    def __init__(self):
        super().__init__()
        self.embed = nn.Linear(8,WIDTH)
        self.positions = nn.Parameter(torch.randn(CONTEXT,WIDTH)*.02)
        self.blocks = nn.Sequential(*(Block() for _ in range(DEPTH)),nn.LayerNorm(WIDTH))
        self.generate = nn.Linear(WIDTH,sum(SIZES))
        self.classify = nn.Linear(WIDTH,1)

    def forward(self,x,pretrain=False):
        h = self.blocks(self.embed(x)+self.positions[:x.size(1)])
        return self.generate(h) if pretrain else self.classify(h).squeeze(-1)


def require_gpu():
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA unavailable. Run V1/setup_gpu.ps1 and check the NVIDIA driver.')
    indices = [i for i in range(torch.cuda.device_count()) if 'RTX 3060' in torch.cuda.get_device_name(i)]
    if not indices:
        raise RuntimeError('RTX 3060 not detected')
    torch.cuda.set_device(indices[0])
    props = torch.cuda.get_device_properties(indices[0])
    print(props.name,torch.__version__,torch.version.cuda,flush=True)
    return dict(gpu=props.name,torch=str(torch.__version__),cuda=torch.version.cuda,
                vram_mib=props.total_memory//2**20,context=CONTEXT,width=WIDTH,heads=HEADS,depth=DEPTH)


def fit(net,data,pretrain,batch,epochs):
    x,t,y,mask = data
    opt = torch.optim.AdamW(net.parameters(),lr=.001 if pretrain else .0005)
    rng = torch.Generator(device='cuda').manual_seed(781)
    scaler = torch.amp.GradScaler('cuda',init_scale=1024.)
    losses = []
    for epoch in range(epochs):
        total = torch.zeros((),device='cuda')
        for idx in torch.randperm(len(x),device='cuda',generator=rng).split(batch):
            opt.zero_grad(set_to_none=True)
            with torch.autocast('cuda',dtype=torch.float16):
                logits = net(x[idx],pretrain)
                if pretrain:
                    parts = logits.split(SIZES,-1)
                    loss = sum(F.cross_entropy(a.flatten(0,1),t[idx,:,j].flatten()) for j,a in enumerate(parts))
                else:
                    errors = F.binary_cross_entropy_with_logits(logits,y[idx],reduction='none')
                    loss = (errors*mask[idx]).sum()/mask[idx].sum().clamp_min(1)
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            nn.utils.clip_grad_norm_(net.parameters(),1.)
            scaler.step(opt)
            scaler.update()
            total += loss.detach()*len(idx)
        value = total.item()/len(x)
        if not np.isfinite(value):
            raise RuntimeError('Nonfinite training loss')
        print('epoch',epoch+1,value,flush=True)
        losses.append(value)
    return losses


def train(frames,cal,info,batch,epochs,dest):
    sets = [s for d in frames.values() if (s:=training_blocks(d,cal,CONTEXT)) is not None]
    data = [torch.from_numpy(np.concatenate(a)).cuda() for a in zip(*sets)]
    data[2] = data[2].float()
    torch.manual_seed(351)
    base = FinancialTransformer().cuda()
    net = copy.deepcopy(base)
    info.update(seed=351,batch=batch,epochs=epochs,stocks=len(sets),precision='FP16 autocast with FP32 weights',
                parameters=sum(p.numel() for p in base.parameters()),examples=len(data[0])*CONTEXT,
                supervised=int(data[-1].sum()))
    print(info,flush=True)
    torch.cuda.synchronize()
    start = time.perf_counter()
    for name,model in [('generative',net),('pretrained',net),('scratch',base)]:
        print('training',name,flush=True)
        info[name] = fit(model,data,name=='generative',batch,epochs)
        np.savez_compressed(dest/(name+'.npz'),**{k:v.detach().cpu().numpy() for k,v in model.state_dict().items()})
    torch.cuda.synchronize()
    info['fit_seconds'] = time.perf_counter()-start
    info['peak_allocated_mib'] = torch.cuda.max_memory_allocated()//2**20
    (dest/'training.json').write_text(json.dumps(info,indent=2)+'\n')


def restore(dest,name,device='cuda'):
    model = FinancialTransformer()
    with np.load(dest/(name+'.npz'),allow_pickle=False) as f:
        model.load_state_dict({k:torch.from_numpy(v) for k,v in f.items()})
    return model.to(device).eval()


@torch.inference_mode()
def score_frame(d,models,start):
    end = np.flatnonzero((d.date>=start)&(d.volume>0))
    end = end[end>=CONTEXT]
    if not len(end):
        return end,{}
    x = features(d)[0]
    batch = torch.from_numpy(x[end[:,None]+np.arange(1-CONTEXT,1)]).cuda()
    scores = {k:torch.cat([m(a)[:,-1].sigmoid() for a in batch.split(512)]).cpu().numpy()
              for k,m in models.items()}
    return end,scores


@torch.inference_mode()
def benchmark(model):
    """Time resident FP32 batches, excluding transfer and preprocessing."""
    cpu = copy.deepcopy(model).cpu()
    x = torch.randn(256,CONTEXT,8,generator=torch.Generator().manual_seed(123))
    gpu_x = x.cuda()
    ref = cpu(x)
    result = model(gpu_x)
    torch.testing.assert_close(result.cpu(),ref,rtol=1e-4,atol=2e-5)
    torch.testing.assert_close(model(gpu_x[:,:30]),result[:,:30],rtol=1e-4,atol=2e-5)
    def timing(net,inputs):
        for _ in range(3):
            net(inputs)
        torch.cuda.synchronize()
        start = time.perf_counter()
        for _ in range(20):
            net(inputs)
        torch.cuda.synchronize()
        return (time.perf_counter()-start)*50
    return dict(batch=len(x),cpu_threads=torch.get_num_threads(),cpu_ms=timing(cpu,x),
                cuda_ms=timing(model,gpu_x),max_logit_error=(result.cpu()-ref).abs().max().item())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--train',action='store_true')
    parser.add_argument('--batch',type=int,default=256)
    parser.add_argument('--epochs',type=int,default=2)
    args = parser.parse_args()
    if min(args.batch,args.epochs)<1:
        parser.error('positive batch and epochs required')
    torch.set_num_threads(3)
    info = require_gpu()
    frames,cal = load_market()
    if sum(d.date.iloc[-1]==cal[-1] for d in frames.values())<.95*len(frames):
        raise RuntimeError('incomplete snapshot')
    DEST.mkdir(exist_ok=True,parents=True)
    if args.train:
        dest = DEST/time.strftime('%Y%m%d-%H%M%S')
        dest.mkdir()
        train(frames,cal,info,args.batch,args.epochs,dest)
    else:
        dest = DEST/(DEST/'current.txt').read_text().strip()
    nets = {name:restore(dest,name) for name in gpt_eval.NAMES}
    info.update(checkpoint=dest.name,benchmark=benchmark(nets['pretrained']))
    print(info['benchmark'],flush=True)
    start = time.perf_counter()
    summary = gpt_eval.evaluate(frames,cal,OUT,freeze=args.train,models=nets,scorer=score_frame,dest=dest)
    info.update(asof=summary['asof'],evaluation_seconds=time.perf_counter()-start)
    (OUT/'hardware.json').write_text(json.dumps(info,indent=2)+'\n')
    if args.train:
        tmp = DEST/'current.tmp'
        tmp.write_text(dest.name)
        tmp.replace(DEST/'current.txt')


if __name__=='__main__':
    main()
