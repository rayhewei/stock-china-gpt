"""Controlled GPU architecture study. All model artifacts stay outside production."""
import argparse
import json
import time
import gpu_transformer as gpu
from gpu_transformer import torch, nn, F, np, SIZES, HERE
from market_data import load_market,training_blocks

ROOT = HERE/'state'/'architecture_study'
CONFIGS = {
    'transformer60': ('attention',60,64,2),
    'transformer120': ('attention',120,64,2),
    'wide60': ('attention',60,128,3),
    'wide120': ('attention',120,128,3),
    'tcn120': ('tcn',120,96,6),
    'gru120': ('gru',120,96,2),
    'transformer240': ('attention',240,64,2),
}
SEEDS = (351,782)


class Attention(nn.Module):
    def __init__(self,width):
        super().__init__()
        self.qkv = nn.Sequential(nn.LayerNorm(width),nn.Linear(width,3*width))
        self.proj = nn.Linear(width,width)
        self.ff = nn.Sequential(nn.LayerNorm(width),nn.Linear(width,width*4),
                                nn.GELU(),nn.Linear(width*4,width))

    def forward(self,x):
        b,t,w = x.shape
        q,k,v = self.qkv(x).reshape(b,t,3,w//16,16).permute(2,0,3,1,4)
        z = F.scaled_dot_product_attention(q,k,v,is_causal=True)
        h = x+self.proj(z.transpose(1,2).reshape(b,t,w))
        return h+self.ff(h)


class Temporal(nn.Module):
    def __init__(self,w,dilation):
        super().__init__()
        self.norm = nn.LayerNorm(w)
        self.pad = dilation*2
        self.conv = nn.Conv1d(w,w,3,dilation=dilation)
        self.out = nn.Linear(w,w)

    def forward(self,x):
        z = F.pad(self.norm(x).transpose(1,2),(self.pad,0))
        return x+self.out(F.gelu(self.conv(z).transpose(1,2)))


class Network(nn.Module):
    def __init__(self,kind,length,width,depth):
        super().__init__()
        self.kind = kind
        self.embed = nn.Linear(8,width)
        if kind=='attention':
            self.position = nn.Parameter(torch.randn(length,width)*.02)
            self.layers = nn.Sequential(*(Attention(width) for _ in range(depth)))
        elif kind=='gru':
            self.layers = nn.GRU(width,width,depth,batch_first=True)
        elif kind=='tcn':
            self.layers = nn.Sequential(*(Temporal(width,2**i) for i in range(depth)))
        else:
            raise ValueError(kind)
        self.norm = nn.LayerNorm(width)
        self.generate = nn.Linear(width,sum(SIZES))
        self.classify = nn.Linear(width,1)

    def forward(self,x,pretrain=False):
        h = self.embed(x)
        if self.kind=='attention':
            h = h+self.position[:x.shape[1]]
        h = self.layers(h)
        h = self.norm(h[0] if self.kind=='gru' else h)
        return self.generate(h) if pretrain else self.classify(h).squeeze(-1)


def train(seed,name,blocks,device,folder,horizon=5):
    config = CONFIGS[name]
    length = config[1]
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    net = Network(*config).cuda()
    data = [a.reshape(-1,length,*a.shape[2:]) for a in blocks]
    info = dict(horizon=horizon,seed=seed,name=name,config=config,parameters=sum(p.numel() for p in net.parameters()),
                bars=data[0].shape[0]*length,device=device)
    print(info,flush=True)
    start = time.perf_counter()
    for stage in ('pretrain','finetune'):
        info[stage] = gpu.fit(net,data,stage=='pretrain',15360//length,2)
    net.eval()
    with torch.inference_mode():
        x = data[0][:4]
        # Hold kernel shapes constant so CUDA algorithm selection cannot mimic leakage.
        changed = x.clone()
        changed[:,30:] = -changed[:,30:]+1
        torch.testing.assert_close(net(x)[:,:30],net(changed)[:,:30],rtol=1e-4,atol=2e-5)
    info.update(seconds=time.perf_counter()-start,peak_mib=torch.cuda.max_memory_allocated()//2**20)
    np.savez_compressed(folder/(name+'.npz'),**{k:v.detach().cpu().numpy() for k,v in net.state_dict().items()})
    (folder/(name+'.json')).write_text(json.dumps(info,indent=2))
    print('done',name,info['seconds'],flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seeds',nargs='+',type=int,default=SEEDS)
    parser.add_argument('--models',nargs='+',choices=list(CONFIGS),default=list(CONFIGS))
    parser.add_argument('--resume',action='store_true',help='Reuse completed runs only with unchanged data and settings')
    parser.add_argument('--horizon',type=int,choices=[5,10],default=5)
    args = parser.parse_args()
    root = ROOT if args.horizon==5 else ROOT/'10d15'
    device = gpu.require_gpu()['gpu']
    torch.set_num_threads(3)
    frames,days = load_market()
    sets = [s for d in frames.values() if (s:=training_blocks(d,days,240,args.horizon)) is not None]
    blocks = [torch.from_numpy(np.concatenate(a)).cuda() for a in zip(*sets)]
    blocks[2] = blocks[2].float()
    for seed in args.seeds:
        folder = root/str(seed)
        folder.mkdir(parents=True,exist_ok=True)
        for name in args.models:
            if not args.resume or not all((folder/(name+ext)).exists() for ext in ('.json','.npz')):
                train(seed,name,blocks,device,folder,args.horizon)


if __name__=='__main__':
    main()
