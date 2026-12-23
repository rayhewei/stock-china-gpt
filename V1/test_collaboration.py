import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import agents
import organization
from collaboration import board as b, dashboard, discussion, experiments as ex


class BoardTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.day = '2026-12-22'
        override = patch.multiple(b,DB=self.root/'messages.db',STATE=self.root)
        override.start()
        self.addCleanup(override.stop)

    def test_search_and_threads(self):
        with b.connect() as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0],'wal')
            args = ('director',self.day,'new-hypotheses','Sector divergence @quant','source')
            root = b.post(db,*args)
            self.assertEqual(b.post(db,*args),root)
            reply = b.post(db,'quant',self.day,'research-findings','<script>alert(0)</script>','source',root)
            self.assertEqual(len(b.thread(db,reply)),2)
            self.assertEqual(b.search(db,'industry')[0]['id'],root)
            self.assertEqual(b.search(db,'sector')[0]['id'],root)
            self.assertFalse(b.search(db,'sector',day='2026-12-21'))
        self.assertEqual(b.brief('quant','unrelated',self.day)[0]['id'],root)
        for role in [*b.PRIVATE,'market','research_explorer']:
            self.assertFalse(b.brief(role,'industry',self.day))
        self.assertNotIn('<script>',dashboard.render({'thread':str(root)}))
        self.assertIn('&lt;script&gt;',dashboard.render({'thread':str(reply)}))

    def test_privacy(self):
        p = self.root/'audit.json'
        r = {k:dict(approve=False,reason='hidden dissent') for k in organization.AUDITS}
        with b.connect() as db:
            for complete in (False,True):
                p.write_text(json.dumps(dict(r,date=self.day,complete=complete,decision='veto')))
                discussion.checkpoint(db,self.root,p,'validation',self.day)
                posts = b.search(db)
                self.assertEqual(len(posts),int(complete))
                self.assertNotIn('hidden dissent',str(posts))
            for channel in ('peer-review','supervisor-directives','knowledge-base'):
                with self.assertRaises(PermissionError):
                    b.post(db,'quant',self.day,channel,'wrong','ref')
            with self.assertRaises(ValueError):
                b.post(db,'quant',self.day,'research-findings','unverified','')

    def test_priority_duplicate_lease(self):
        with b.connect() as db:
            def add(filters,priority,role='chief_supervisor'):
                spec = dict(filters=sorted(filters),stress='recent',rationale='trial')
                request = b.post(db,'research_synthesis',self.day,'experiment-requests',json.dumps(spec),'evidence')
                return ex.enqueue(db,role,request,spec,priority)
            f = ['weak_breadth','peer_strength']
            with self.assertRaises(PermissionError):
                add(f,1,'quant')
            with self.assertRaises(ValueError):
                add(['hit','peer_strength'],1)
            a = add(f,1)
            self.assertEqual(add(f[::-1],3),a)
            c = add(['expansion','peer_strength'],2)
            self.assertEqual(ex.claim(db)['id'],c)
            self.assertEqual(ex.claim(db)['id'],a)
            self.assertIsNone(ex.claim(db))
            db.execute("UPDATE tasks SET changed=1,attempts=3")
            self.assertIsNone(ex.claim(db))
            self.assertEqual(db.execute("SELECT count(*) FROM tasks WHERE status='failed'").fetchone()[0],2)
        self.assertEqual(b.metrics()['duplicates'],1)

    def test_moderation_and_resume(self):
        ctx = self.root/'context'
        ctx.mkdir()
        rows = [dict(policy='expansion',precision=.2,baseline=.3)]
        (ctx/'summary.json').write_text(json.dumps({'5d10':rows,'10d15':rows}))
        for approve in (False,True):
            day = '2026-12-21' if not approve else self.day
            with patch.object(ex,'snapshot',return_value=self.root),patch.object(agents,'MEM',self.root),patch.object(
                    agents,'ask',side_effect=['@research_synthesis compare',
                    '{"filters":["expansion","high_peer"],"stress":"recent","rationale":"test"}',
                    json.dumps(dict(approve=approve,priority=2,reason='audit'))]) as ask:
                for _ in range(2):
                    discussion.step(day,'complete',lambda:discussion.discussion(agents,day))
                self.assertEqual(ask.call_count,3)
                self.assertEqual(b.metrics()['experiments'].get('queued',0),int(approve))

    def test_dual_replay(self):
        import pandas as pd
        snapshot = self.root/'snapshots'/self.day
        for label in ('5d10','10d15'):
            folder = snapshot/'context'/label
            folder.mkdir(parents=True)
            pd.DataFrame(dict(date=['2026-01-05',self.day],end=['2026-01-20',None],hit=[int(label=='5d10'),None],
                method='breakout',breakout=True,breadth=.6,regime='expansion',expansion=True,
                strength=.95,peer_excess=.05,observed=None,NOTICE_DATE=None,price_hit=[1,None])).to_csv(folder/'decisions.csv',index=False)
        with b.connect() as db:
            plan = dict(filters=['expansion','top_decile'],stress='early',rationale='test')
            pid = b.post(db,'research_synthesis',self.day,'experiment-requests',json.dumps(plan),'ref')
            ex.enqueue(db,'chief_supervisor',pid,plan,1)
        with patch.object(ex,'snapshot',return_value=snapshot):
            self.assertIsNotNone(ex.run_one())
            self.assertIsNone(ex.run_one())
        self.assertEqual([r['wins'] for r in b.metrics()['recent_results']],[1,0])
        self.assertIn('Combined',dashboard.render({'view':'experiments'}))
        folder = snapshot/'context'/'5d10'
        d = pd.read_csv(folder/'decisions.csv')
        d['code'] = 'A'
        d.to_csv(folder/'decisions.csv',index=False)
        with b.connect() as db:
            db.execute('UPDATE tasks SET changed=1')
        self.assertFalse(ex.shadow_policies(folder,self.day,['A']))
        d.loc[1,'date']='2026-12-23'
        d.to_csv(folder/'decisions.csv',index=False)
        self.assertEqual(len(ex.shadow_policies(folder,'2026-12-23',['A'])),2)
        with b.connect() as db:
            db.execute('UPDATE tasks SET changed=9999999999')
        self.assertFalse(ex.shadow_policies(folder,'2026-12-23',['A']))
