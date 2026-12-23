"""Only frozen, separately approved and timely challengers enter the local ledger."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import brain_lab
import organization
import research_policy
from collaboration import board, experiments


class PortfolioShadowTests(unittest.TestCase):
    day = '2027-01-05'
    design = '2027-01-04'

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.home = root/'state'/'supervisor'/'challengers'
        setting = patch.object(board,'DB',root/'state'/'collaboration'/'messages.db')
        setting.start()
        self.addCleanup(setting.stop)
        self.five = root/'out'/'context'/'5d10'
        self.ten = root/'out'/'context'/'10d15'
        self.live = pd.DataFrame(dict(date=self.day,code=['A','B','C'],method='breakout',breakout=True,
            regime='expansion',expansion=True,breadth=[.7,.2,None],strength=.95,peer_excess=.04,
            observed=[self.day,self.day,None],NOTICE_DATE=[self.design,self.design,None],
            industry_excess=[.05,-.04,.10]))
        for path in (self.five,self.ten):
            path.mkdir(parents=True)
            self.live.to_csv(path/'decisions.csv',index=False)
        self.open = datetime.fromisoformat(self.day+'T09:30:00+08:00').timestamp()
        self.digest = experiments.implementation()

    def receipt(self,h=5,field='breadth',value=.6,**changes):
        spec = brain_lab.validate(dict(horizon=h,stress='recent',
            conditions=[dict(field=field,op='>=',value=value)]))
        item = dict(role='quant',day=self.design,horizon=h,spec=spec,approved=self.open-1,
                    reviewer=True,chief_supervisor=True,implementation=self.digest,
                    method='board_lab_'+research_policy.signature(spec)[:24])
        return dict(item,**changes)

    def write(self,item,folder='approved',name=None):
        path = self.home/folder/((name or item['method'])+'.json')
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(item),encoding='utf8')
        return path

    def read(self,folder=None):
        return experiments.shadow_policies(folder or self.five,self.day,['A','B','C'])

    def test_matched_arms_no_database_and_separate_horizons(self):
        self.assertEqual(self.digest,experiments.implementation())
        for h,folder in [(5,self.five),(10,self.ten)]:
            item = self.receipt(h)
            self.write(item)
            method = item['method']
            arms = self.read(folder)
            self.assertEqual(set(arms),{method,method+'_control'})
            self.assertEqual(arms[method].code.tolist(),['A'])
            self.assertEqual(arms[method+'_control'].code.tolist(),['A','B'])
        self.assertFalse(board.DB.exists())
        self.assertEqual(len(self.read()),2)
        with self.assertRaises(ValueError):
            experiments.shadow_policies(self.five,self.day,['A'])

    def test_invalid_receipts_never_enroll(self):
        plan = self.receipt()
        changed = self.receipt(value=.1)['spec']
        for invalid in (dict(role='reviewer'),dict(role='vision_auditor'),dict(role='market'),
                dict(role='experiment'),dict(role='chief_supervisor'),dict(role='invented'),
                dict(approved=self.open),dict(approved=True),dict(approved=float('nan')),
                dict(approved=1),dict(day=self.day),dict(day='2027-01-06'),dict(horizon=10),
                dict(reviewer=1),dict(chief_supervisor=False),dict(implementation='old'),
                dict(spec=changed),dict(method='board_lab_bad'),dict(extra='denied')):
            with self.subTest(invalid=invalid):
                self.write(dict(plan,**invalid),name=plan['method'])
                self.assertFalse(self.read())
        self.write(plan,name='board_lab_renamed')
        self.assertFalse(self.read())

    def test_disclosure_timing_and_retirement(self):
        item = self.receipt(field='industry_excess',value=0)
        self.write(item)
        method = item['method']
        self.assertEqual(self.read()[method+'_control'].code.tolist(),['A','B'])
        for key in ('observed','NOTICE_DATE'):
            bad = self.live.copy()
            bad.loc[0,key] = '2027-01-06'
            bad.to_csv(self.five/'decisions.csv',index=False)
            self.assertFalse(self.read())
        self.live.to_csv(self.five/'decisions.csv',index=False)
        self.write(dict(method=method,retired=self.open+1),'retired')
        self.assertIn(method,self.read())
        self.write(dict(method=method,retired=self.open-.5),'retired')
        self.assertFalse(self.read())

    def test_original_board_keeps_priority_over_equivalent_lab_spec(self):
        filters = ['strong_breadth','top_decile']
        token = organization.fingerprint(filters)
        plan = dict(filters=filters,stress='late')
        self.write(self.receipt(spec=brain_lab.validate(dict(horizon=5,**plan)),
            method='board_lab_'+research_policy.signature(dict(horizon=5,**plan))[:24]))
        with board.connect() as db:
            db.execute("""INSERT INTO tasks(token,asof,plan,status,changed)
                VALUES(?,?,?,'done',?)""",(token,self.design,json.dumps(plan),self.open-10))
        key = 'board_'+token[:24]
        self.assertEqual(set(self.read()),{key,key+'_control'})
        self.assertEqual(self.read()[key+'_control'].code.tolist(),['A','B','C'])
        item = self.receipt()
        self.write(item)
        self.assertEqual(len(self.read()),4)

    def test_bound_is_per_horizon_and_orders_by_actual_approval(self):
        for i in reversed(range(31)):
            self.write(self.receipt(value=i/100,approved=self.open-40+i))
        self.write(self.receipt(10))
        arms = self.read()
        self.assertEqual(len(arms),60)
        self.assertNotIn(self.receipt(value=0)['method'],arms)
        self.assertIn(self.receipt(value=.30)['method'],arms)
        self.assertEqual(len(self.read(self.ten)),2)
