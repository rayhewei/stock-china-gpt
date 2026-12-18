import unittest
import numpy as np
import pandas as pd
import market_data as md
import gpt_eval


class GPTTests(unittest.TestCase):
    def setUp(self):
        dates = pd.bdate_range('2024-01-01','2026-01-15').strftime('%Y-%m-%d')
        self.frame = pd.DataFrame(dict(date=dates,open=10.,close=10.,high=11.,low=9.,volume=100.))
        self.days = pd.Index(dates)

    def test_split(self):
        blocks = md.training_blocks(self.frame,self.days)
        self.frame.loc[self.frame.date>=md.CUTOFF,'high'] = 99
        for a,b in zip(blocks,md.training_blocks(self.frame,self.days)):
            np.testing.assert_array_equal(a,b)
        self.assertEqual(blocks[0].shape[1:],(24,8))

    def test_label(self):
        d = self.frame.iloc[:15].copy()
        d.loc[6,'high'] = 11.01
        self.assertEqual(np.flatnonzero(md.targets(d,self.days[:15])).tolist(),[1,2,3,4])
        d.loc[2,'high'] = d.loc[2,'low']
        self.assertFalse(md.targets(d,self.days[:15])[1])
        self.assertFalse(md.targets(d.drop(6),self.days[:15]).any())

    def test_prefix(self):
        w = {k:gpt_eval.weights(k) for k in gpt_eval.NAMES}
        _,short = gpt_eval.score_frame(self.frame.iloc[:-5],w,md.TEST)
        self.frame.loc[len(self.frame)-3,'close'] = 11.
        _,full = gpt_eval.score_frame(self.frame,w,md.TEST)
        for name in w:
            np.testing.assert_allclose(short[name],full[name][:-5],atol=1e-6)

    def test_torch_parity(self):
        try:
            import train_gpt as g
        except ModuleNotFoundError as exc:
            if exc.name=='torch':
                self.skipTest('PyTorch only needed for training')
            raise
        x = np.random.default_rng(1).normal(size=(32,24,8)).astype('float32')
        for name in gpt_eval.NAMES:
            w = gpt_eval.weights(name)
            m = g.MarketGPT().eval()
            m.load_state_dict({k:g.torch.tensor(a) for k,a in w.items()})
            with g.torch.no_grad():
                out = m(g.torch.tensor(x)).sigmoid()
                short = m(g.torch.tensor(x[:,:12])).sigmoid()
            np.testing.assert_allclose(out[:,:12],short,atol=1e-6)
            np.testing.assert_allclose(gpt_eval.predict(x,w),out[:,-1],atol=1e-6)

    def test_budget(self):
        days = self.days[:10]
        panel = pd.DataFrame([(day,code,float(code),float(code),True) for day in days for code in range(6)],
                             columns=['date','code','scratch','pretrained','hit'])
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            selected = gpt_eval.equal_budget(panel,days,Path(tmp),k=1)
            self.assertEqual(len(selected),20)
            self.assertEqual(gpt_eval.paired_interval(selected),[0.,0.])
            for _,group in selected.groupby(['method','code']):
                self.assertTrue((np.diff(days.get_indexer(group.date))>=5).all())
