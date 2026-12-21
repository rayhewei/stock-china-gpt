"""Optional CUDA tests run in a clean interpreter to avoid mixing PyTorch builds."""
import subprocess
import sys
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from market_data import training_blocks

HERE = Path(__file__).resolve().parent


class FinancialTests(unittest.TestCase):
    def test_sixty_bar_horizon(self):
        dates = pd.bdate_range('2024-01-01','2025-02-01').strftime('%Y-%m-%d')
        d = pd.DataFrame(dict(date=dates,open=10.,high=10.9,low=9.,close=10.,volume=100))
        a = training_blocks(d,dates,60)
        self.assertEqual(a[0].shape[1:],(60,8))
        d.loc[d.date>='2025-01-01','high'] = 20
        b = training_blocks(d,dates,60)
        for x,y in zip(a,b):
            np.testing.assert_array_equal(x,y)

    @unittest.skipUnless((HERE/'state'/'cu118'/'torch'/'__init__.py').exists(),'requires local CUDA runtime')
    def test_cuda(self):
        subprocess.run([sys.executable,'-c',"""
import gpu_transformer as g
import torch
g.require_gpu()
torch.set_num_threads(3)
model = g.FinancialTransformer().cuda()
x = torch.randn(8,60,8,device='cuda')
labels = torch.randint(0,2,(8,60),device='cuda').float()
data = (x,torch.zeros((8,60,3),device='cuda',dtype=torch.long),labels,labels>=0)
for stage in (True,False):
    before = model.embed.weight.detach().clone()
    g.fit(model,data,stage,8,1)
    assert not torch.equal(model.embed.weight,before)
g.benchmark(model.eval())
"""],cwd=HERE,check=True,timeout=180)
