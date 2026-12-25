"""Organization, causal ten-session experiments and independent promotion gates."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import pandas as pd
import agents
import discovery
import organization as org
import promotion
import run
import supervisor
import synthesis
import vision


class OrganizationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.day = '2026-12-22'

    def test_roster(self):
        roles = ' '.join(org.TEAMS.values()).split()
        self.assertEqual(len(roles),48)
        self.assertEqual(len(set(roles)),48)
        wired = set().union(dict(agents.ROLES),discovery.TASKS,synthesis.TASKS,vision.TASKS,
                            supervisor.TASKS,org.AUDITS,org.TASKS)
        self.assertEqual(set(roles),wired)
        self.assertEqual(set(org.AUDITS),set(org.TEAMS['validation'].split()))
        self.assertIn('>15%',org.rules('ten_director',agents.RULES))
        self.assertNotIn('>10%',org.rules('ten_engineer',agents.RULES))
        self.assertEqual(set(org.TEAMS['ticker_ml'].split()),set(org.ML_TASKS))
        self.assertEqual(len(org.ML_ROLES),8)
        for role in org.ML_ROLES:
            self.assertIn('>10%',org.rules(role,agents.RULES))
            self.assertIn('>15%',org.rules(role,agents.RULES))

    def test_resume_and_veto(self):
        def reply(role,task,context):
            if role in org.AUDITS:
                self.assertNotIn('approve',context)
                return json.dumps(dict(approve=role!='execution_auditor',reason='test'))
            if role=='experiment':
                return '{"stress":"early"}'
            if role=='ten_engineer':
                return '{"filters":["high_peer","top_decile"]}'
            return 'hypothesis'
        with patch.multiple(agents,MEM=self.home,HERE=self.home),patch.object(
                org,'snapshot',return_value=self.day),patch.object(org,'evidence',return_value={}),patch.object(
                org,'replay',return_value=dict(horizon=10)) as replay,patch.object(agents,'ask') as ask,patch(
                'research_policy.filter_check',return_value=dict(allowed=True)):
            ask.side_effect = ['completed',RuntimeError('usage limit')]
            with self.assertRaises(RuntimeError):
                org.daily(agents)
            ask.side_effect = reply
            org.daily(agents)
            org.daily(agents)
            self.assertEqual(sum(c.args[0]=='capital_flow' for c in ask.call_args_list),1)
            replay.assert_called_once()
            self.assertEqual(org.read(self.home/'validation'/(self.day+'.json'))['decision'],'veto')
            self.assertEqual(set(org.notes(self.home,self.day)),set(org.TRACKS))

    def test_feed_time(self):
        p = self.home/'events.csv'
        self.assertFalse(org.feed(p,self.day)['available'])
        p.write_text('code,published_at,observed_at,value\nA,2026-12-22T01:00:00Z,2026-12-22T03:00:00Z,1\n'
                     'B,2026-12-22T02:00:00Z,2026-12-22T08:00:00Z,-1\n')
        self.assertEqual(org.feed(p,self.day)['records'],1)

    def test_replay(self):
        root = self.home/'context'/'10d15'
        root.mkdir(parents=True)
        rows = pd.DataFrame(dict(date=['2026-01-05',self.day],end=['2026-01-19',None],
            hit=[1,None],method='breakout',breakout=True,breadth=.7,regime='expansion',
            strength=[.95,.4],peer_excess=.05,observed=None,NOTICE_DATE=None,price_hit=[1,None]))
        path = root/'decisions.csv'
        rows.to_csv(path,index=False)
        filters = ['high_peer','top_decile']
        r = org.replay(self.home,self.day,filters,'early')
        self.assertEqual(r['trials'][r['primary']]['full']['n'],1)
        self.assertEqual(r['latest'],0)
        rows.loc[0,'observed']='2026-05-01'
        rows.to_csv(path,index=False)
        with self.assertRaises(ValueError):
            org.replay(self.home,self.day,filters,'early')
        for invalid in [['hit','strength'],['high_peer']*2,['high_peer']]:
            with self.assertRaises(ValueError):
                org.choose(dict(filters=invalid))

    def test_receipts(self):
        args = (10,'20261001','2026-10-01','')
        token = promotion.identity(*args)
        votes = dict.fromkeys(org.AUDITS,True)
        r = dict(identity=token,horizon=10,asof=self.day,settled=dict(n=100,wins=99,dates=30),votes=votes)
        def check(data):
            return promotion.authorized(*args,self.day,{token:data})
        self.assertTrue(check(r))
        for role in votes:
            self.assertFalse(check(dict(r,votes=dict(votes,**{role:False}))))
        for changes in [dict(asof='2026-12-01'),dict(asof='2026-12-23'),dict(horizon=5),dict(votes={}),
                        dict(settled=dict(n=100,wins=91,dates=30)),dict(settled=dict(n=100,wins=100,dates=29))]:
            self.assertFalse(check(dict(r,**changes)))
        self.assertFalse(promotion.authorized(5,*args[1:],self.day,{token:r}))
        self.assertFalse(promotion.authorized(*args[:3],'changed',self.day,{token:r}))

    def test_no_registry_bypass(self):
        key='20261001'
        events=pd.DataFrame([dict(date=d,method=m,hit=int(m!='breakout'),price_hit=1)
                             for d in pd.bdate_range('2026-10-02',periods=31).strftime('%Y-%m-%d')
                             for m in ['breakout']+['challenger_'+key]*4])
        with patch.multiple(run,MODE='nightly',NOW=dt.date.fromisoformat(self.day),
                            REG=self.home/'registry.json'),patch.object(promotion,'REVIEWS',self.home/'missing'):
            for h in (5,10):
                reg=dict(week='other',month='2026-12',pool={self.day.replace('-',''):.4},
                         active={},shadow={key:'2026-10-01'})
                run.research(reg,events,self.day,h)
                self.assertFalse(reg['active'])
                self.assertIn(key,reg['shadow'])

    def test_candidate_receipt(self):
        out = self.home/'out'
        (out/'forward').mkdir(parents=True)
        key = '20261001'
        token = promotion.identity(5,key,'2026-10-01','')
        method = 'shadow_'+token
        agents.save(out/'shadow.json',dict(asof=self.day,horizon=5,identities={key:token},
                    starts={key:'2026-10-01'},sources={key:''}))
        dates = pd.bdate_range('2026-10-05',periods=30).strftime('%Y-%m-%d')
        rows = pd.DataFrame([dict(date=d,code=f'S{i}_{j}',method=method,hit=1,end=self.day,status='hit')
                             for i,d in enumerate(dates) for j in range(4)])
        rows.to_csv(out/'forward'/'5d_outcomes.csv',index=False)
        summary = {'asof':self.day,'5':{method:dict(n=120.,wins=120.,dates=30.)}}
        agents.save(out/'forward'/'summary.json',summary)
        with patch.multiple(agents,HERE=self.home,MEM=self.home/'memory'),patch.object(
                agents,'ask',return_value='{"approve":true,"reason":"fixture"}') as ask,patch(
                'publish.receipt') as publish:
            promotion.review(agents,self.day)
            promotion.review(agents,self.day)
            self.assertEqual(ask.call_count,5)
            publish.assert_called_once()
            receipt = publish.call_args.args[1]
            self.assertTrue(promotion.authorized(5,key,'2026-10-01','',self.day,{token:receipt}))

    def test_close_scoped(self):
        (self.home/'out').mkdir()
        agents.save(self.home/'out/summary.json',dict(asof=self.day))
        with patch.object(agents,'HERE',self.home):
            paths = supervisor.paths(agents.SLOT,self.home)
            for track in org.TRACKS:
                self.assertEqual(paths[track].stem,self.day)
            self.assertEqual(paths['quant'].stem,agents.SLOT.strftime('%Y-%m-%d-%H%M'))
