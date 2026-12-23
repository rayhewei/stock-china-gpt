import datetime as dt
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
import agents
import supervisor
import vision as v


class VisionTests(unittest.TestCase):
    def test_filter_and_cooldown(self):
        df = pd.DataFrame(dict(day=[0,1,5,6],code=['a','a','a','b'],hit=[1,1,0,0]),index=[4,5,7,8])
        scores = np.array([[.9]*5,[.99]*5,[.9]+[.1]*4,[.1]*5])
        rows,_ = v.evaluate(df,scores,dict(numeric=.8,agreement=.7),5)
        self.assertEqual(rows['numeric_q99']['calls'],2)
        self.assertEqual(rows['visual_filter']['calls'],1)
        self.assertEqual(rows['visual_filter']['hits'],1)
        self.assertEqual(rows['numeric']['calls'],3)

    def test_ledger(self):
        days = pd.Index(['2026-12-21','2026-12-22'])
        live = pd.DataFrame(dict(code=list('abcdef')))
        scores = np.ones((6,5))
        limit = dict(numeric=.8,agreement=.7)
        with tempfile.TemporaryDirectory() as tmp,patch.object(v.forward,'STORE',Path(tmp)):
            def capture(n,hour):
                now = dt.datetime.fromisoformat(days[n-1]).replace(hour=hour,tzinfo=v.forward.ZONE)
                return v.track(now,days[:n],5,'test',live,scores,limit)
            self.assertEqual(capture(1,14),{})
            self.assertEqual(capture(1,16)['cnn']['issued'],5)
            scores[:] = 0
            self.assertEqual(capture(1,17)['visual_filter']['issued'],6)
            self.assertEqual(capture(2,16)['cnn']['issued'],6)

    def test_separate_maturity(self):
        days = pd.bdate_range('2026-01-05',periods=15).strftime('%Y-%m-%d').to_numpy(str)
        test = np.zeros((15,5),dtype=int)
        test[:,1] = np.arange(15)
        test[5:,4] = 1  # All these ten-session labels are pending.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'out').mkdir()
            agents.save(root/'out/summary.json',dict(asof=days[-1],total=1,coverage=1))
            agents.save(root/'key.json',dict(n=20,cutoffs=[[.9,.9]],agreement=[.7,.7]))
            np.savez(root/'scores.npz',days=days,codes=['a'],test=test,scores=np.ones((15,5,2)),
                     key='key',gpu='synthetic',train=20)
            with patch.multiple(v,HERE=root,STATE=root,OUT=root/'reports'),patch.object(
                    v.forward,'STORE',root/'ledger'),patch('builtins.print'):
                results = v.report()
                self.assertEqual(results['10']['eligible'],5)
                self.assertEqual(results['5']['eligible'],10)
                self.assertEqual(results['10']['methods']['cnn']['hits'],0)
                self.assertEqual(results['5']['methods']['cnn']['calls'],2)

    def test_reviews(self):
        self.assertEqual(set(v.TASKS),set(supervisor.TRACKS['vision'].split()))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root/'out'/'vision'
            out.mkdir(parents=True)
            agents.save(out.parent/'summary.json',dict(asof='2026-12-22',total=10,coverage=10))
            agents.save(out/'summary.json',dict(asof='2026-12-22',universe=10))
            with patch.multiple(v,HERE=root,OUT=out),patch.object(agents,'MEM',root),patch.object(
                    agents,'ask',return_value='reject') as ask:
                v.daily(agents)
                v.daily(agents)
                self.assertEqual(ask.call_count,6)
                self.assertFalse(supervisor.inspect(agents.SLOT,root)['vision']['missing'])

    @unittest.skipUnless((v.HERE/'state/cu118/torch/__init__.py').exists(),'optional CUDA runtime')
    def test_render(self):
        subprocess.run([sys.executable,'-c',"""
import vision_gpu as g
import torch
import pandas as pd
import numpy as np
g.gpu.require_gpu()
x = torch.tensor([[[1.,3.,1.,2.,4.],[2.,3.,1.,1.,0.]]*30],device='cuda')
im = g.views(x)
assert im.shape==(1,10,24,60)
assert im[0,0,:,0].sum()>0 and im[0,1,:,0].sum()==0
assert im[0,1,:,1].sum()>0 and im[0,3,:,1].sum()==0
assert im[0,2,:,0].sum()==24 and not im[0,4,:,:4].any()
assert torch.equal(im,g.views(x*2))
assert g.NAMES==__import__('vision').NAMES
days=pd.bdate_range('2024-07-01','2026-01-10').strftime('%Y-%m-%d')
d=pd.DataFrame(dict(date=days,open=1.,high=1.05,low=.99,close=1.,volume=1))
raw,a,b,t=g.pack([d,d.tail(59)],days)
assert a[:,0].max()+10<days.searchsorted('2025-01-01')
assert np.all(t[:,2]==0) and t[:,1].min()==days.searchsorted('2026-01-01')
for name in g.NAMES:
    net=g.Encoder(name).cuda()
    assert net.head(net(g.numeric(x) if name=='numeric' else im)).shape==(1,2)
"""],check=True,cwd=v.HERE,timeout=240)
