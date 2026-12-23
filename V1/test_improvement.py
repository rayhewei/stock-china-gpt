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

    def test_outage_is_not_a_win(self):
        good = dict(useful=True,state='done',scores={h:dict(precision=.4,coverage=.5) for h in ('5','10')})
        rounds = [dict(arm=arm,outcome=good) for arm in ['trial','control','trial','control']]
        rounds[1]['outcome'] = dict(useful=False,state='incomplete')
        self.assertEqual(imp.decide(rounds),'reverted')
        rounds[1]['outcome'] = dict(useful=False,state='declined')
        rounds[3]['outcome'] = dict(good,scores={h:dict(precision=.4,coverage=.8) for h in ('5','10')})
        self.assertEqual(imp.decide(rounds),'reverted')
