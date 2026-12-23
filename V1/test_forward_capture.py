"""Forward snapshots keep their original predictions when late studies finish."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from collaboration import experiments
import forward as f


class ForwardCaptureTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.out, self.store = self.root/'out', self.root/'ledger'
        self.days = pd.bdate_range('2027-01-04',periods=13).strftime('%Y-%m-%d')
        self.day = self.days[0]
        self.start = datetime.fromisoformat(self.day+'T15:15:00+08:00')
        self.frames = {code:pd.DataFrame(dict(date=self.days,open=10.,close=10.,low=9.,
                       high=10.5,volume=10)) for code in ['A','B']}
        self.frames['A'].loc[2,'high'] = 12.
        self.path = self.store/'5'/(self.day+'.json')
        for context in (patch.multiple(f,OUT=self.out,HERE=self.root,STORE=self.store),
                        patch.object(experiments,'shadow_policies',return_value={})):
            context.start()
            self.addCleanup(context.stop)
        self.base(self.day)

    def write(self,path,**data):
        path.parent.mkdir(exist_ok=True,parents=True)
        path.write_text(json.dumps(data),encoding='utf8')

    def base(self,day,code='A'):
        for h,base in [(5,self.out),(10,self.out/'10d15')]:
            self.write(base/'summary.json',asof=day,horizon=h,threshold_pct=h+5,coverage=2,total=2)
            self.write(base/'shadow.json',asof=day,horizon=h,identities={'42':'frozen'})
            pd.DataFrame(dict(date=day,code=code,method=['breakout','challenger_42'])).to_csv(
                base/'latest.csv',index=False)

    def context(self,day,code='A'):
        folder = self.out/'context'
        self.write(folder/'summary.json',asof=day,sector_coverage=2)
        for h in ('5d10','10d15'):
            (folder/h).mkdir(exist_ok=True)
            rows = pd.DataFrame([dict(date=day,code=code,breakout=True,breadth=.65,
                strength=.99,peer_excess=.04,regime='expansion',**dict.fromkeys(f.POLICIES,True))])
            for name in ('latest_research','decisions'):
                rows.to_csv(folder/h/(name+'.csv'),index=False)
        return rows

    def neural(self,source,day,code='A'):
        folder = self.out/source
        self.write(folder/'summary.json',asof=day,stocks=2,pretrained={'new_signals':1})
        self.write(folder/'hardware.json',asof=day,checkpoint='current')
        pd.DataFrame([dict(date=day,code=code,method='pretrained',new_signal=True)]).to_csv(
            folder/'latest_research.csv',index=False)

    def record(self,now=None,early=False,h=5):
        return f.record(self.store,now or self.start,self.days[:1],self.frames,h,early=early)

    def test_early_and_late_captures_are_independently_frozen(self):
        live = self.context(self.day)
        self.neural('generative',self.day)
        self.write(self.root/'memory'/'ten'/'2027-01-03.json',date='2027-01-03',complete=True,
                   ten_engineer={'filters':['peer_strength','relative_strength']})
        self.write(self.root/'memory'/'ten'/(self.day+'.json'),date=self.day,complete=True,
                   ten_engineer={'filters':['expansion','relative_strength']})
        pair = {'board_test':live,'board_test_control':live}
        with patch.object(experiments,'shadow_policies',return_value=pair):
            status = self.record(early=True)
            self.record(early=True,h=10)
        self.assertEqual(status['generative'],'deferred')
        self.assertEqual(status['collaboration'],self.start.isoformat())
        early = f.snapshot(self.path,5)['policies']
        for name in ('board_test','board_test_control','industry','breakout','shadow_frozen'):
            self.assertEqual(early[name],['A'])
        self.assertNotIn('legacy24',early)
        ten = f.snapshot(self.store/'10'/self.path.name,10)['policies']
        self.assertEqual(ten['ten_peer_strength_relative_strength'],['A'])
        self.assertNotIn('ten_expansion_relative_strength',ten)
        frozen = {p:p.read_bytes() for p in self.store.rglob('*.json')}
        self.base(self.day,'B')
        self.context(self.day,'B')
        self.neural('financial_transformer',self.day,'B')
        later = self.start+timedelta(hours=2)
        status = self.record(later)
        self.assertEqual(status['generative'],later.isoformat())
        self.neural('generative',self.day,'B')
        self.neural('financial_transformer',self.day,'A')
        self.record(later+timedelta(minutes=1))
        combined = f.snapshot(self.path,5)['policies']
        self.assertEqual({k:combined[k] for k in early},early)
        self.assertEqual(combined['legacy24'],['A'])
        self.assertEqual(combined['gpu_current'],['B'])
        for p,before in frozen.items():
            self.assertEqual(p.read_bytes(),before)

    def test_missing_wrong_or_stale_source_can_retry_but_no_backfill(self):
        self.neural('generative','2026-12-31')
        self.neural('financial_transformer',self.day)
        self.write(self.out/'financial_transformer'/'hardware.json',asof='2026-12-31',checkpoint='old')
        self.context(self.day,'B')
        status = self.record()
        self.assertEqual(status['generative'],'unavailable')
        self.assertTrue(status['financial_transformer'].startswith('invalid'))
        self.assertTrue(status['context'].startswith('invalid'))
        self.assertEqual(f.snapshot(self.path,5)['policies']['breakout'],['A'])
        self.context(self.day)
        self.neural('financial_transformer',self.day)
        self.record(self.start+timedelta(hours=1))
        self.neural('generative',self.day)
        self.record(self.start+timedelta(days=1))
        calls = f.snapshot(self.path,5)['policies']
        self.assertIn('gpu_current',calls)
        self.assertIn('industry',calls)
        self.assertNotIn('legacy24',calls)

    def test_late_method_overlap_and_outcomes_preserve_first_call(self):
        for i in (0,1):
            day = self.days[i]
            self.base(day)
            self.neural('generative',day)
            f.record(self.store,self.start+timedelta(days=i),self.days[:i+1],self.frames,5)
        table,events = f.settle(self.store,self.days[:5],self.frames,5)
        self.assertTrue(events.empty)
        self.assertEqual(table.loc['legacy24','pending'],1)
        table,events = f.settle(self.store,self.days,self.frames,5)
        self.assertEqual(table.loc['legacy24',['closes','issued','overlaps','wins']].tolist(),[2,1,1,1])
        self.assertFalse(events.duplicated(['method','code','date']).any())

    def test_reject_cross_date_and_duplicate_supplements(self):
        self.context(self.day)
        self.record()
        path = f._part(self.path,'context')
        row = f.read(path)
        for changes in [dict(created=(self.start+timedelta(days=1)).isoformat()),
                        dict(policies={'breakout':['B']}),dict(base_created='unrelated'),
                        dict(source='generative')]:
            self.write(path,**dict(row,**changes))
            with self.assertRaises(ValueError):
                f.settle(self.store,self.days,self.frames,5)

    def test_ticker_screen_frozen_before_outcomes_and_never_retagged(self):
        path = self.out/'latest.csv'
        live = pd.DataFrame(dict(date=self.day,code='A',method=['breakout','pullback'],
                                 alert=True,wins=[3,4],n=[3,4],qualifying_methods=2))
        live.to_csv(path,index=False)
        self.write(self.out/'summary.json',asof=self.day,horizon=5,total=2,coverage=2,
                   alerts=1,alert_pairs=2)
        self.record()
        live.assign(alert=False,qualifying_methods=0).to_csv(path,index=False)
        self.record()
        self.assertEqual(f.snapshot(self.path,5)['screened'],{'A':['breakout','pullback']})
        _,done = f.settle(self.store,self.days,self.frames,5)
        self.assertEqual(done[done.method.isin(['breakout','pullback'])].qualifying_methods.tolist(),[2,2])

    def test_legacy_close_is_never_extended(self):
        self.write(self.path,day=self.day,horizon=5,created=self.start.isoformat(),policies={'breakout':['B']})
        self.neural('generative',self.day)
        self.record()
        self.assertEqual(f.snapshot(self.path,5)['policies'],{'breakout':['B']})
        table,_ = f.settle(self.store,self.days,self.frames,5)
        self.assertEqual(table.loc['breakout','wins'],0)

    def test_early_report_contains_both_targets_and_receipt_times(self):
        frames = {c:d.iloc[:1] for c,d in self.frames.items()}
        self.context(self.day)
        report = self.out/'forward'/'summary.json'
        with patch.object(f,'load_market',return_value=(frames,self.days[:1])), \
                patch.object(f,'datetime',wraps=datetime) as clock:
            clock.now.return_value = self.start
            f.main(early=True)
            initial = f.read(report)
            self.assertEqual(initial['asof'],self.day)
            for h in ('5','10'):
                self.assertEqual(initial['capture'][h]['base'],self.start.isoformat())
                self.assertEqual(initial[h]['shadow_frozen']['pending'],1)
            self.assertNotIn('legacy24',initial['5'])
            self.neural('generative',self.day)
            later = self.start+timedelta(hours=1)
            clock.now.return_value = later
            f.main()
            completed = f.read(report)
            self.assertEqual(completed['capture']['5']['generative'],later.isoformat())
            self.assertEqual(completed['5']['legacy24']['issued'],1)
            self.assertEqual(completed['5']['shadow_frozen'],initial['5']['shadow_frozen'])
            self.assertEqual(completed['10'],initial['10'])

    def test_capture_window_uses_shanghai_clock_and_rejects_bad_coverage(self):
        self.record((self.start-timedelta(minutes=1)).astimezone(timezone.utc))
        self.assertFalse(self.path.exists())
        self.write(self.out/'summary.json',asof=self.day,horizon=5,coverage=1,total=2)
        with self.assertRaises(ValueError):
            self.record()
        self.base(self.day)
        self.record(self.start.astimezone(timezone.utc))
        self.assertEqual(f.read(self.path)['created'],self.start.isoformat())
