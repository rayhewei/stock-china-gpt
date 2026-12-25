"""Temporary offline operational evidence, never a production DB."""
from contextlib import closing
import datetime as dt
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import brain_memory
from collaboration import assignments, board
import org_signals as signals


class Observations(unittest.TestCase):
    now = dt.datetime.fromisoformat('2026-12-25T09:00:00+08:00')
    stamp = int(now.timestamp())
    day,prior = '2026-12-24','2026-12-23'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def db(self,name,schema):
        path = self.root/'state'/name
        path.parent.mkdir(parents=True,exist_ok=True)
        db = sqlite3.connect(path)
        db.executescript(schema)
        return db

    def observe(self,day=None):
        metrics = signals.observe(self.root,day or self.day,self.now)
        for key,value in metrics.items():
            self.assertRegex(key,'^[a-z][a-z0-9_]*$')
            self.assertIn(type(value),(float,int))
        self.assertNotIn('secret',json.dumps(metrics,allow_nan=False))
        return metrics

    def test_absent_or_partial(self):
        self.assertEqual(self.observe(),{})
        self.assertEqual(list(self.root.iterdir()),[])
        with closing(self.db('collaboration/messages.db',board.SCHEMA)) as db, db:
            self.post(db,1,'director')
        metrics = self.observe()
        self.assertEqual(metrics['close_public_posts'],1)
        self.assertNotIn('close_cross_team_reply_share',metrics)
        self.assertNotIn('close_handoffs',metrics)
        self.assertNotIn('public_llm_ok_share',metrics)
        self.assertEqual(self.observe('2026-12-26'),{})

    def test_call_and_registration_boundaries(self):
        day,t = self.day,self.stamp
        with closing(self.db('brains/research.db',brain_memory.SCHEMA)) as db, db:
            db.executemany("INSERT INTO calls VALUES('2026-12-25',?,?,?,?)",[
                ('director',day,'plan',t-30),('director',day,'plan',t-20),
                ('director',day,'reflection',t-5),('quant',day,'reflection',t-5),
                ('ten_quant',day,'reflection',t+1),('ten_quant',day,'plan',t-6),
                ('reviewer',day,'reflection',t-1),('experiment',day,'plan',t-8),
                ('market','2026-12-25','plan',t-1),('quant',self.prior,'plan',t-12),
                ('secret',day,'plan',t-6),('ten_quant',self.prior,'plan',t-signals.WEEK-1)])
            db.execute('CREATE TABLE registrations(role,asof,identity,stamp,gate)')
            for role,sig,reason in [('director','A','ready'),('quant','A','ready'),
                                    ('reviewer','B','ready'),('ten_quant','C','ready'),
                                    ('market','A','duplicate')]:
                gate = json.dumps(dict(signature=sig,reason=reason,allowed=reason=='ready'))
                db.execute('INSERT INTO registrations VALUES(?,?,?,?,?)',(role,day,'secret',t-10,gate))
        metrics = self.observe()
        self.assertEqual(metrics['public_research_calls'],6)
        self.assertEqual(metrics['close_call_count'],5)
        self.assertEqual(metrics['close_plan_roles'],2)
        self.assertEqual(metrics['close_five_calls'],4)
        self.assertEqual(metrics['close_reflection_roles'],2)
        self.assertEqual(metrics['close_repeat_call_share'],.2)
        self.assertEqual(metrics['close_registered_tests'],4)
        self.assertEqual(metrics['close_distinct_registrations_reviewed'],1)
        self.assertEqual(metrics['close_duplicate_test_share'],.25)
        self.assertEqual(self.observe(self.prior)['close_call_count'],2)

    def post(self,db,key,author,parent=None,age=60,channel='cross-team-collaboration',day=None):
        db.execute("INSERT INTO posts VALUES(?,?,?,?,?,?,'secret','secret',?)",
                   (key,self.stamp-age,day or self.day,channel,author,parent,str(key)))

    def test_board_handoffs_and_queues(self):
        with closing(self.db('collaboration/messages.db',board.SCHEMA+';'+assignments.SCHEMA)) as db, db:
            self.post(db,1,'director',age=90000,day=self.prior)
            self.post(db,2,'ten_quant',1)
            self.post(db,3,'quant',1)
            self.post(db,4,'director',age=87000)
            self.post(db,5,'ten_quant',4,age=-1)
            self.post(db,6,'reviewer',1,channel='peer-review')
            self.post(db,7,'quant',6)
            self.post(db,8,'director',1)
            self.post(db,9,'director',4,day='2026-12-25')
            db.executemany('INSERT INTO mentions VALUES(?,?)',
                           [(1,'ten_quant'),(1,'reviewer'),(4,'ten_quant')])
            db.executemany("""INSERT INTO assignments(id,asof,author,owner,due,closed,outcome,reply)
                VALUES(?,?,'director','ten_quant','2026-12-24',?,'completed',?)""",
                [(1,self.prior,self.day,2),(4,self.day,self.day,5)])
            for key,status,age in [(10,'queued',7200),(11,'running',901),(12,'done',40),(13,'done',-1)]:
                self.post(db,key,'quant',age=8000,channel='experiment-requests')
                db.execute('INSERT INTO tasks(token,request,asof,status,changed) VALUES(?,?,?,?,?)',
                           (str(key),key,self.day,status,self.stamp-age))
        metrics = self.observe()
        self.assertEqual(metrics['close_public_posts'],8)
        self.assertEqual(metrics['close_replies'],2)
        self.assertEqual(metrics['close_cross_team_reply_share'],.5)
        self.assertEqual(metrics['reply_pair_concentration'],.5)
        self.assertEqual(metrics['day_old_mentions'],2)
        self.assertEqual(metrics['unanswered_mentions'],1)
        self.assertEqual(metrics['close_handoffs'],1)
        self.assertEqual(metrics['close_completed_handoffs'],1)
        self.assertEqual(metrics['overdue_handoffs'],1)
        self.assertEqual(metrics['handoff_completion_share'],1)
        self.assertEqual(metrics['close_distinct_tests'],1)
        self.assertEqual(metrics['oldest_queued_task_hours'],2)
        self.assertEqual(metrics['stalled_running_tasks'],1)
        self.assertEqual(self.observe(self.prior)['close_completed_handoffs'],0)

    def test_declined_handoffs_are_settled(self):
        with closing(self.db('collaboration/messages.db',board.SCHEMA+';'+assignments.SCHEMA)) as db, db:
            for key,day in [(1,self.prior),(3,self.day)]:
                self.post(db,key,'director',age=90000,day=day)
                self.post(db,key+1,'ten_quant',key,day=day)
                db.execute("""INSERT INTO assignments(id,asof,author,owner,due,closed,outcome,reply)
                    VALUES(?,?,'director','ten_quant','2026-12-28',?,'declined',?)""",
                    (key,day,day,key+1))
        metrics = self.observe()
        self.assertEqual(metrics['settled_handoffs'],2)
        self.assertEqual(metrics['completed_handoffs'],0)
        self.assertEqual(metrics['declined_handoffs'],2)
        self.assertEqual(metrics['close_declined_handoffs'],1)
        self.assertEqual(metrics['handoff_completion_share'],0)
        self.assertEqual(metrics['open_handoffs'],0)

    def test_finished_usage_and_dispatch_only(self):
        with closing(self.db('supervisor/usage.db','CREATE TABLE usage(stamp,role,kind,seconds,outcome)')) as db, db:
            t = self.stamp
            db.executemany('INSERT INTO usage VALUES(?,?,?,?,?)',[
                (t-60,'quant','autonomous',30,'ok'),(t-90,'director','llm',30,'quota'),
                (t-1,'director','llm',120,'ok'),(t-120,'vision_auditor','llm',10,'ok'),
                (t-130,'vision','gpu_job',40,'ok')])
        folder = self.root/'state'/'supervisor'/'dispatch'
        folder.mkdir()
        start = (self.now-dt.timedelta(minutes=5)).isoformat()
        data = dict(started=start,runs=[dict(started=start,state=s,seconds=60)
                    for s in ('returned','failed')],unstarted=['quant','synthesis'])
        for file in ('latest','2026-12-25-085500'):
            (folder/(file+'.json')).write_text(json.dumps(data))
        (folder/'2026-12-25-invalid.json').write_text('{')
        data['runs'][1]['seconds'] = 600
        (folder/'2026-12-25-future.json').write_text(json.dumps(data))
        metrics = self.observe()
        self.assertEqual(metrics['public_llm_minutes'],1)
        self.assertEqual(metrics['public_llm_ok_share'],.5)
        self.assertEqual(metrics['public_llm_quota_errors'],1)
        self.assertEqual(metrics['dispatch_failures'],1)
        self.assertEqual(metrics['dispatch_unstarted'],2)
        self.assertEqual(metrics['dispatch_return_share'],.25)


if __name__=='__main__':
    unittest.main()
