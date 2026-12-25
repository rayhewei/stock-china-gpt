import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import agents
import supervisor
from collaboration import board as b, dashboard, discussion, improvement as imp


class ImprovementTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patcher = patch.object(b,'DB',self.home/'test.db')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.day = '2026-12-23'
        self.plan = dict(problem='Duplicate plans',analyst='failure_analyst',designer='research_architect',
                         channel='lab-new-routing',mission='Measure new evidence',engineering='')
        self.vote = dict(approve=True,reason='Reduce duplication')

    def test_workflow_review_reason_validation(self):
        for i,(approve,size,valid) in enumerate([(True,694,True),(True,901,False),('true',30,False)]):
            response = dict(approve=approve,reason='x'*size)
            with patch.object(agents,'ask',side_effect=[json.dumps(self.plan),json.dumps(response)]):
                day = '2026-12-'+str(21+i)
                if valid:
                    self.assertEqual(imp.design(agents,day,{})[1],response)
                else:
                    with self.assertRaises(ValueError):
                        imp.design(agents,day,{})

    def test_permission_boundaries(self):
        for bad in [dict(analyst='reviewer'),dict(analyst='market'),dict(designer='experiment'),
                    dict(analyst='feature_engineer'),dict(channel='knowledge-base'),dict(shell='command')]:
            with self.assertRaises(ValueError):
                imp.validate(dict(self.plan,**bad))
        with b.connect() as db:
            imp.start(db,self.day,self.plan,dict(self.vote,approve=False))
            self.assertFalse(imp.get(db,'active'))
            with self.assertRaises(PermissionError):
                b.post(db,'failure_analyst',self.day,self.plan['channel'],'hello','fixture')

    def test_initiative(self):
        (self.home/'out').mkdir()
        agents.save(self.home/'out/summary.json',dict(asof=self.day))
        plan = dict(self.plan,engineering='Collect missing handoffs with a weekly report and test counts.')
        with patch.object(agents,'HERE',self.home),patch.object(agents,'ask',side_effect=[
                json.dumps(plan),json.dumps(self.vote)]) as ask:
            for _ in range(2):
                state = imp.tick(agents,dict(pending=[]),{},{})
            self.assertEqual(ask.call_count,2)
            self.assertEqual(state['active'],self.day)
            self.assertEqual(len(state['engineering']),1)
        with b.connect() as db:
            self.assertEqual(imp.assign(db,self.day)['team'],imp.DEFAULT)
            self.assertIn('lab-new-routing',dashboard.workflow_view(db))
            with self.assertRaises(PermissionError):
                b.post(db,'quant',self.day,plan['channel'],'hello','fixture')
            imp.assess(db,'2027-01-07')
            self.assertEqual(imp.history(db)[0]['state'],'expired')

    def test_actual_handoff(self):
        day = '2026-12-24'
        folder = self.home/'context'
        folder.mkdir()
        row = dict(policy='expansion',precision=.3,baseline=.2)
        agents.save(folder/'summary.json',{'5d10':[row],'10d15':[row]})
        with b.connect() as db:
            imp.start(db,self.day,self.plan,self.vote)
        with patch.object(agents,'MEM',self.home),patch.object(discussion.experiments,'snapshot',return_value=self.home),patch.object(
                agents,'ask',side_effect=['reply','{"filters":["expansion","high_peer"],"stress":"recent","rationale":"trial"}',
                '{"approve":false,"priority":1,"reason":"reject"}']) as ask:
            discussion.step(day,'complete',lambda:discussion.discussion(agents,day))
            self.assertEqual([c.args[0] for c in ask.call_args_list],['failure_analyst','research_architect','chief_supervisor'])
        with b.connect() as db:
            imp.assess(db,day)
            self.assertEqual(imp.history(db)[0]['rounds'][0]['outcome']['state'],'declined')
            self.assertEqual(imp.assign(db,day)['arm'],'trial')
            self.assertEqual(imp.assign(db,'2026-12-25')['arm'],'control')

    def test_retention_and_reversion(self):
        for wins,expected in [([1,0,1,1],'retained'),([1,1,1,1],'reverted'),([1,0,1,0],'reverted'),([0,1,1,0],'reverted')]:
            with self.subTest(wins=wins),b.connect(self.home/str(wins)) as db:
                imp.start(db,self.day,self.plan,self.vote)
                for i,ok in enumerate(wins):
                    day = '2026-12-'+str(24+i)
                    route = imp.assign(db,day)
                    self.assertEqual(route['arm'],('trial','control')[i%2])
                    outcome = dict(useful=bool(ok),scores={h:dict(precision=.4,coverage=.1) for h in ['5','10']})
                    with patch.object(imp,'result',return_value=outcome):
                        imp.assess(db,day)
                self.assertEqual(imp.history(db)[0]['state'],expected)
                self.assertEqual(imp.assign(db,'2026-12-28')['team'],self.plan if expected=='retained' else imp.DEFAULT)

    def test_relay(self):
        spec = dict(source='sector_network',recipient='ten_quant',why='Measure peer divergence')
        for recipient in ['reviewer','chief_supervisor','research_explorer','news_events']:
            self.assertFalse(imp.valid_relay(dict(spec,recipient=recipient)))
        safe = supervisor.validate('chief_supervisor',dict(brief='review',focus='regime',relay=spec,approve=True))
        self.assertNotIn('approve',safe)
        with b.connect() as db:
            imp.subscribe(db,self.day,spec)
            b.post(db,'sector_network',self.day,'market-regimes','observations','report')
            self.assertEqual(imp.routed(db,'ten_quant',self.day)[0]['body'],'observations')
            self.assertFalse(imp.routed(db,'ten_quant','2026-12-30'))
        self.assertEqual(b.brief('ten_quant','test',self.day)[0]['body'],'observations')

    def test_two_independent_teams_get_exactly_one_design_per_close(self):
        (self.home/'out').mkdir()
        second = dict(self.plan,analyst='sector_network',designer='ten_quant',channel='lab-sector')
        replies = [json.dumps(item) for item in (self.plan,self.vote,second,self.vote)]
        with patch.object(agents,'HERE',self.home),patch.object(agents,'ask',side_effect=replies) as ask:
            for date in (self.day,'2026-12-24','2026-12-25'):
                agents.save(self.home/'out/summary.json',dict(asof=date))
                for _ in range(2):
                    state = imp.tick(agents,dict(pending=[]),{}, {})
            self.assertEqual([c.args[0] for c in ask.call_args_list],
                             ['organization_architect','chief_supervisor']*2)
            self.assertNotIn('failure_analyst',json.loads(ask.call_args_list[2].args[2])['eligible'])
            self.assertEqual(len(state['active_trials']),2)
        with b.connect() as db:
            # The first discussion never returns. Its retry stays frozen and
            # a different team gets the next close without consuming extra turns.
            a = imp.assign(db,'2026-12-25')
            self.assertEqual(a['team'],self.plan)
            self.assertEqual(imp.assign(db,'2026-12-26')['team'],second)
            self.assertEqual(imp.assign(db,'2026-12-25'),a)
            self.assertEqual(imp.assign(db,'2026-12-27')['trial'],self.day)
            trial = imp.get(db,'trial/'+self.day)
            self.assertEqual(trial['rounds'][0]['outcome']['state'],'incomplete')
            self.assertEqual(len(imp.get(db,'trial/2026-12-24')['rounds']),1)
            # No fresh market close is needed for calendar expiry.
            imp.assess(db,'2026-12-27','2027-01-06')
            self.assertEqual(imp.summary(db)['active_trials'],['2026-12-24'])
            self.assertEqual(imp.get(db,'trial/'+self.day)['state'],'expired')
            self.assertEqual(imp.summary(db)['current'],imp.DEFAULT)

    def test_conflicting_roles_and_unapproved_groups_are_never_routed(self):
        with b.connect() as db:
            imp.start(db,self.day,self.plan,self.vote)
            for i,plan in enumerate([dict(analyst='sector_network',designer='failure_analyst'),
                                     dict(analyst='regime_analyst'),dict(analyst='sector_network')]):
                day = '2026-12-'+str(24+i)
                imp.start(db,day,dict(self.plan,channel='lab-group-'+str(i),**plan),
                          dict(self.vote,approve=i!=2))
                self.assertEqual(imp.get(db,'trial/'+day)['state'],'declined')
            self.assertEqual(imp.summary(db)['active_trials'],[self.day])

    def test_post_retention_control_rollback(self):
        with b.connect() as db:
            imp.start(db,self.day,self.plan,self.vote)
            for i,p in enumerate((.4,.3,.4,.3,.2,.3)):
                day = '2026-12-'+str(24+i)
                route = imp.assign(db,day)
                if i>=4:
                    self.assertEqual(route['phase'],'followup')
                    self.assertEqual(imp.summary(db)['probation'],self.day)
                scores = {h:dict(precision=p,coverage=.2) for h in ('5','10')}
                with patch.object(imp,'result',return_value=dict(state='done',useful=True,scores=scores)):
                    imp.assess(db,day)
            self.assertEqual(imp.summary(db)['current'],imp.DEFAULT)
            self.assertIsNone(imp.summary(db)['probation'])
            trial = imp.get(db,'trial/'+self.day)
            self.assertEqual(trial['state'],'rolled_back')
            self.assertEqual((len(trial['rounds']),len(trial['followup'])),(4,2))

    def test_stale_control_does_not_overwrite_a_retained_team(self):
        with b.connect() as db:
            imp.start(db,self.day,self.plan,self.vote)
            replacement = dict(self.plan,analyst='sector_network',designer='ten_quant')
            imp.put(db,'current',replacement)
            imp.assess(db,'2026-12-24')
            self.assertEqual(imp.summary(db)['current'],replacement)
            self.assertEqual(imp.get(db,'trial/'+self.day)['state'],'superseded')

    def test_binding_and_independent_recount(self):
        import organization as org
        import pandas as pd
        day = '2026-12-24'
        snapshot = self.home/'snapshots'/day
        spec = dict(filters=['expansion','top_decile'],stress='recent')
        reports = {}
        for h,label in ((5,'5d10'),(10,'10d15')):
            folder = snapshot/'context'/label
            folder.mkdir(parents=True)
            dates = pd.bdate_range('2026-05-01',periods=100).strftime('%Y-%m-%d')
            frame = pd.DataFrame(dict(date=dates,end='2026-12-01',hit=[0,1]*50,method='breakout',
                breakout=True,breadth=.6,regime='expansion',expansion=True,strength=.95,
                peer_excess=.05,observed=None,NOTICE_DATE=None,price_hit=1))
            frame.to_csv(folder/'decisions.csv',index=False)
            reports[str(h)] = org.replay(snapshot,day,spec['filters'],spec['stress'],h)
            meta = snapshot if h==5 else snapshot/'10d15'
            meta.mkdir(exist_ok=True)
            agents.save(meta/'summary.json',dict(asof=day,horizon=h,total=100,coverage=100))
        agents.save(snapshot/'context'/'summary.json',dict(asof=day))
        with b.connect() as db,patch.object(b,'STATE',self.home):
            imp.start(db,self.day,self.plan,self.vote)
            route = imp.assign(db,day)
            parent = b.post(db,self.plan['analyst'],day,self.plan['channel'],'reply','fixture')
            req = b.post(db,self.plan['designer'],day,'experiment-requests',json.dumps(spec),'fixture',parent)
            discussion.experiments.enqueue(db,'chief_supervisor',req,spec,1)
            db.execute("INSERT INTO steps VALUES(?,?)",(day+'/complete',json.dumps(dict(approved=True,request=req))))
            db.execute("UPDATE tasks SET status='done',result=?",(json.dumps(reports),))
            verified = imp.result(db,day)
            self.assertTrue(verified['verified'] and verified['useful'])
            reports['10']['trials']['expansion+top_decile']['full']['wins'] = 51
            db.execute("UPDATE tasks SET result=?",(json.dumps(reports),))
            with self.assertRaises(ValueError):
                imp.result(db,day)
            imp.put(db,'route/'+day,dict(route,trial='2026-12-19'))
            imp.assess(db,day)
            self.assertEqual(imp.get(db,'trial/'+self.day)['rounds'][0]['outcome']['state'],'invalid')

    def test_outage_is_not_a_win(self):
        good = dict(useful=True,state='done',scores={h:dict(precision=.4,coverage=.5) for h in ('5','10')})
        rounds = [dict(arm=arm,outcome=good) for arm in ['trial','control','trial','control']]
        rounds[1]['outcome'] = dict(useful=False,state='incomplete')
        self.assertEqual(imp.decide(rounds),'reverted')
        rounds[1]['outcome'] = dict(useful=False,state='declined')
        rounds[3]['outcome'] = dict(good,scores={h:dict(precision=.4,coverage=.8) for h in ('5','10')})
        self.assertEqual(imp.decide(rounds),'reverted')
