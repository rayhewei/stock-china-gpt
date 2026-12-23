"""Synthetic breakouts, isolated journals and scripted independent challenge replies."""
from copy import deepcopy
import datetime as dt
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pandas as pd

import brain_lab
import brain_memory as memory
import challengers as c
from collaboration import board, experiments
import research_policy as policy


class ChallengerTests(unittest.TestCase):
    day = '2026-12-23'
    next_day = '2026-12-24'
    evaluation = '2027-03-30'
    yes = json.dumps(dict(observe=True,reason='private challenge rationale'))
    no = json.dumps(dict(observe=False,reason='private veto rationale'))

    @staticmethod
    def stamp(day, hour=17):
        return dt.datetime.fromisoformat(f'{day}T{hour:02}:00:00+08:00').timestamp()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.base = c.directory(self.root)
        self.api = SimpleNamespace(HERE=self.root,MODEL='fixture',ask=Mock())
        self.clock = self.stub(patch.object(c.time,'time',return_value=self.stamp(self.day)))
        self.stub(patch.object(board,'DB',self.root/'state'/'collaboration'/'messages.db'))
        self.spec = brain_lab.validate(dict(horizon=5,stress='late',filters=['top_decile']))
        self.plan = dict(goal='Test high strength',expected='Positive uplift',falsifier='Loss of precision',
                         action=dict(tool='test',spec=self.spec))
        self.notes = dict(decision='replicate',lesson='private journal text',next='new control')
        self.method = 'board_lab_'+policy.signature(self.spec)[:24]
        self.approval = self.base/'approved'/(self.method+'.json')
        self.retirement = self.base/'retired'/self.approval.name
        archive = self.root/'state'/'collaboration'/'snapshots'/self.day
        for h,base in [(5,archive),(10,archive/'10d15')]:
            self.write(base/'summary.json',dict(asof=self.day,horizon=h,threshold_pct=h+5,total=200,coverage=200))
        self.write(archive/'context'/'summary.json',dict(asof=self.day,regime='mixed'))
        rows = []
        for date in pd.bdate_range('2026-08-03',periods=40).strftime('%Y-%m-%d'):
            for i in range(5):
                rows.append(dict(code='S'+str(len(rows)),method='breakout',breakout=True,date=date,
                    observed=None,NOTICE_DATE=None,end=self.day,strength=.95 if i<3 else .5,
                    breadth=.5,regime='mixed',peer_excess=.01,
                    status='hit' if i<2 else 'below_threshold',hit=int(i<2),price_hit=int(i<2)))
        panel = archive/'context'/'5d10'
        panel.mkdir()
        pd.DataFrame(rows).to_csv(panel/'decisions.csv',index=False)
        result = brain_lab.run(self.root,self.day,self.spec)
        self.observation = dict(result=result,summary=dict(full=result['full']))

    def stub(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    @staticmethod
    def write(path, data):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(data),encoding='utf8')

    def reproduce(self, role='quant'):
        return c.reproduce(self.root,self.day,role,self.plan,self.observation,self.notes)

    def approve(self):
        self.assertEqual(self.reproduce()['state'],'review')
        self.api.ask.side_effect = [self.yes,self.yes]
        c.review_one(self.api,self.day)
        self.assertFalse(self.approval.exists())
        self.assertEqual(c.review_one(self.api,self.day)['state'],'forward_only')
        return json.loads(self.approval.read_text(encoding='utf8'))

    def test_replay_uses_the_exact_archive_and_rejects_changed_measurements(self):
        self.assertEqual(c.reproduce(self.root,'2026-12-22','quant',self.plan,
                                     self.observation,self.notes)['state'],'no_archive')
        check = self.reproduce()
        self.assertTrue(check['reproduced'])
        self.assertEqual(check['challenge'],'replicate_only')
        self.assertEqual(check['method'],self.method)
        self.assertEqual(check['evidence']['measurement']['full']['n'],120)
        with patch.object(brain_lab,'run',side_effect=AssertionError('duplicate replay')):
            self.assertEqual(self.reproduce(),check)
        self.observation['result']['full']['wins'] -= 1
        failed = self.reproduce()
        self.assertEqual(failed['state'],'mismatch')
        self.assertFalse(failed['reproduced'])
        self.assertNotIn('evidence',failed)
        self.assertIsNone(c.review_one(self.api,self.day))
        self.api.ask.assert_not_called()

    def test_abstention_and_private_roles_cannot_enter_the_review_queue(self):
        for role in board.PRIVATE:
            self.reproduce(role)
            self.assertFalse((self.base/'checks'/self.day/(role+'.json')).exists())
        self.notes['decision'] = 'abstain'
        self.assertEqual(self.reproduce()['state'],'research_only')
        self.assertIsNone(c.review_one(self.api,self.day))
        self.api.ask.assert_not_called()
        self.assertFalse(board.DB.exists())

    def test_blinded_double_review_and_later_only_shadow_capture(self):
        receipt = self.approve()
        self.assertIs(receipt['reviewer'],True)
        self.assertIs(receipt['chief_supervisor'],True)
        self.assertEqual(receipt['method'],self.method)
        self.assertNotIn('private',json.dumps(receipt))
        self.assertIsNone(c.review_one(self.api,self.day))
        calls = self.api.ask.call_args_list
        self.assertEqual([call.args[0] for call in calls],['reviewer','chief_supervisor'])
        self.assertEqual(json.loads(calls[0].args[2]),json.loads(calls[1].args[2]))
        for call in calls:
            self.assertTrue(call.args[1].startswith('Autonomous research.'))
            self.assertNotIn('private',call.args[2])
            self.assertNotIn('reviewer',call.args[2])
        with memory.connect(self.root) as db:
            self.assertEqual([tuple(r) for r in db.execute('SELECT role,stage FROM calls ORDER BY rowid')],
                             [('reviewer','challenge'),('chief_supervisor','challenge')])
        folder = self.root/'out'/'context'/'5d10'
        folder.mkdir(parents=True)
        self.assertEqual(experiments.shadow_policies(folder,self.day,[]),{})
        self.assertEqual(experiments.shadow_policies(folder.parent/'10d15',self.next_day,[]),{})
        live = pd.DataFrame(dict(date=self.next_day,code=['A','B','C'],breakout=True,
                                 strength=[.95,.5,None],breadth=.5,regime='mixed',peer_excess=.01))
        live.to_csv(folder/'decisions.csv',index=False)
        arms = experiments.shadow_policies(folder,self.next_day,['A','B','C'])
        self.assertEqual(arms[self.method].code.tolist(),['A'])
        self.assertEqual(arms[self.method+'_control'].code.tolist(),['A','B'])

    def test_independent_veto_prevents_chief_review(self):
        self.reproduce()
        self.api.ask.return_value = self.no
        c.review_one(self.api,self.day)
        self.assertIsNone(c.review_one(self.api,self.next_day))
        self.api.ask.assert_called_once()
        self.assertEqual(self.api.ask.call_args.args[0],'reviewer')
        self.assertFalse(self.approval.exists())

    def test_chief_veto_cannot_be_overridden_by_another_attempt(self):
        self.reproduce()
        self.api.ask.side_effect = [self.yes,self.no]
        c.review_one(self.api,self.day)
        c.review_one(self.api,self.day)
        self.assertIsNone(c.review_one(self.api,self.next_day))
        self.assertEqual(self.api.ask.call_count,2)
        self.assertFalse(self.approval.exists())

    def test_malformed_votes_fail_closed_and_are_bounded(self):
        self.reproduce()
        self.api.ask.side_effect = ['[]',json.dumps(dict(observe=True,reason='ok',promote=True)),
                                    json.dumps(dict(observe=1,reason='not a bool'))]
        for _ in range(3):
            with self.assertRaises(ValueError):
                c.review_one(self.api,self.day)
            self.clock.return_value += 601
        self.assertIsNone(c.review_one(self.api,self.day))
        self.assertFalse(self.approval.exists())
        self.assertEqual([call.args[0] for call in self.api.ask.call_args_list],['reviewer']*3)

    def test_identity_and_implementation_are_bound_before_any_review(self):
        check = self.reproduce()
        alias = dict(horizon=5,stress='early',conditions=[dict(field='strength',op='>=',value=.9)])
        self.assertEqual(policy.signature(alias),check['signature'])
        self.assertNotEqual(policy.signature(dict(alias,horizon=10)),check['signature'])
        self.assertIsNone(c.review_one(self.api,'2026-12-22'))
        with patch.object(experiments,'implementation',return_value='different implementation'):
            self.assertIsNone(c.review_one(self.api,self.day))
        self.write(self.base/'checks'/self.day/'quant.json',dict(check,method='board_lab_changed'))
        with self.assertRaises(ValueError):
            c.review_one(self.api,self.day)
        self.api.ask.assert_not_called()

    def test_shared_quota_and_active_research_take_precedence(self):
        self.reproduce()
        with patch.object(memory,'DAILY_LIMIT',0):
            self.assertIsNone(c.review_one(self.api,self.day))
        memory.claim(self.root,self.day,self.api.MODEL,'director')
        self.assertIsNone(c.review_one(self.api,self.day))
        self.api.ask.assert_not_called()

    def test_retirement_requires_settled_matched_controls_and_negative_upper_bound(self):
        self.approve()
        self.clock.return_value = self.stamp(self.evaluation)
        arm = dict(n=100,wins=30,dates=30,closes=40,last_close=self.evaluation,precision=.3)
        base = dict(arm,n=200,wins=90,dates=40,precision=.45)
        comparison = dict(status='measured',delta=-.15,coverage=.5,change95=[-.2,-.1],
                          dates=30,control_dates=40)
        key = self.method
        report = {'asof':self.evaluation,'5':{key:arm,key+'_control':base},
                  'board':{'5':{key:comparison}}}
        self.assertEqual(c.evaluate(self.root,self.day,report),[])
        for n,dates,upper in [(99,30,-.1),(100,29,-.1),(100,30,0),(100,30,None)]:
            pending = deepcopy(report)
            pending['5'][key].update(n=n,dates=dates)
            pending['board']['5'][key]['change95'][1] = upper
            c.evaluate(self.root,self.evaluation,pending)
            self.assertFalse(self.retirement.exists())
        for bad in [None,dict(n=90),dict(last_close=self.day),dict(closes=39)]:
            unmatched = deepcopy(report)
            if bad is None:
                del unmatched['5'][key+'_control']
            else:
                unmatched['5'][key+'_control'].update(bad)
            c.evaluate(self.root,self.evaluation,unmatched)
            self.assertFalse(self.retirement.exists())
        for status in ('pending','waiting','mismatch','abstained'):
            unresolved = deepcopy(report)
            unresolved['board']['5'][key]['status'] = status
            c.evaluate(self.root,self.evaluation,unresolved)
            self.assertFalse(self.retirement.exists())
        stale = dict(report,asof=self.day)
        c.evaluate(self.root,self.evaluation,stale)
        self.assertFalse(self.retirement.exists())
        summary = c.evaluate(self.root,self.evaluation,report)[0]
        self.assertEqual((summary['state'],summary['n'],summary['wins']),('retired',100,30))
        original = self.retirement.read_bytes()
        self.clock.return_value += 86400
        c.evaluate(self.root,self.evaluation,report)
        self.assertEqual(self.retirement.read_bytes(),original)
        self.assertFalse(experiments._challengers(5,'2027-03-31',self.clock.return_value))
