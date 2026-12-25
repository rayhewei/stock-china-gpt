"""Isolated, offline tests of journal-backed research handoffs."""
import datetime as dt
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import brain_memory as memory
from collaboration import assignments as a, board


class AssignmentTests(unittest.TestCase):
    day = '2026-12-23'
    next_day = '2026-12-24'
    spec = dict(horizon=10, filters=['top_decile'], conditions=[], stress='late')
    action = dict(tool='test',spec=spec)
    reason = 'Stress the requested peer filter with a matched control'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/'state'/'collaboration'/'messages.db'
        clock = patch.object(a.time,'time')
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.advance(self.day)

    def advance(self, day):
        self.clock.return_value = dt.datetime.fromisoformat(day+'T18:00:00+08:00').timestamp()

    def send(self, author='chief_supervisor', owner='ten_director', trusted=True):
        question = 'Test a peer filter on a distinct control group.'
        body = f'@{owner} Exploratory follow-up from {author}. {question}\nRecorded evidence: {{}}'
        with board.connect(self.path) as db:
            key = board.post(db,author,self.day,'cross-team-collaboration',body,
                             f'state/brains/research.db#{author}/{self.day}')
        if trusted:
            with memory.connect(self.root) as db:
                db.execute("""INSERT INTO sessions(role,asof,plan,observation,reflection,posted)
                    VALUES(?,?,?,?,?,?)""",(author,self.day,json.dumps(dict(action=self.action)),'{}',
                    json.dumps(dict(recipient=owner,next=question)),key))
        return key

    def job(self, key, day=None, owner='ten_director', decision='accept', reflection='retire',
            observation=None, action=None):
        day = day or self.next_day
        plan = dict(action=action or self.action)
        if key is not None:
            plan['assignment'] = dict(id=key,decision=decision,reason=self.reason)
        full = dict(n=50,wins=13)
        if observation is None:
            observation = dict(summary=dict(full=full),result=dict(action=self.spec,asof=day,full=full))
        with memory.connect(self.root) as db:
            db.execute("""INSERT OR REPLACE INTO sessions(role,asof,plan,observation,reflection)
                VALUES(?,?,?,?,?)""",(owner,day,json.dumps(plan),json.dumps(observation),
                json.dumps(dict(decision=reflection)) if reflection else None))
        return plan

    def test_import_existing_owner_and_accept_then_resume(self):
        key = self.send()
        day = self.next_day
        report = a.sync(self.root,self.day)
        self.assertEqual(report['counts']['open'],1)
        item = a.inbox(self.root,self.day,'ten_director')[0]
        self.assertEqual((item['id'],item['due'],item['action']),(key,'2026-12-26',self.action))
        self.assertFalse(a.inbox(self.root,self.day,'quant'))
        plan = self.job(key,reflection=None)
        a.check(self.root,day,'ten_director',plan)
        with self.assertRaises(ValueError):
            a.check(self.root,day,'quant',plan)
        self.assertEqual(a.sync(self.root,day)['counts']['accepted'],1)
        self.assertEqual(a.sync(self.root,day)['counts']['accepted'],1)
        self.job(key)
        report = a.sync(self.root,day)
        self.assertEqual(report['counts']['completed'],1)
        self.assertEqual(report['by_role']['chief_supervisor']['adopted'],1)
        self.assertEqual(report['by_role']['ten_director']['accepted'],1)
        row = report['items'][0]
        self.assertIn('13/50',row['result'])
        self.assertTrue(row['evidence'].endswith(f'ten_director/{day}'))
        self.assertFalse(a.inbox(self.root,day,'ten_director'))
        with self.assertRaises(ValueError):
            a.check(self.root,day,'ten_director',plan)
        self.assertEqual(report,a.sync(self.root,day))
        self.assertFalse(a.summary(self.root,day,since=day)['items'])
        earlier = a.summary(self.root,self.day)['items'][0]
        self.assertEqual(earlier['state'],'open')
        self.assertIsNone(earlier['result'])
        self.assertIsNone(earlier['reply'])
        with board.connect(self.path) as db:
            self.assertEqual(len(board.thread(db,key)),3)
            self.assertEqual(db.execute('SELECT count(*) FROM tasks').fetchone()[0],0)

    def test_ml_assignment_needs_a_report_beyond_a_request_receipt(self):
        owner = 'ticker_model_selector'
        key = self.send(author='ml_director',owner=owner)
        trial = dict(tool='ml_trial',horizon=5,code='SZ300829',family='logistic',variant=0)
        receipt = dict(source='ticker_ml',asof=self.next_day,horizon='5',available=True,state='pending')
        self.job(key,owner=owner,action=trial,observation=dict(summary=receipt,result=receipt))
        self.assertEqual(a.sync(self.root,self.next_day)['counts']['accepted'],1)
        report = dict(tool='inspect',horizon=5,source='ticker_ml')
        for examples,state in [([], 'accepted'),([dict(code='SZ300829',wins=1,n=3)], 'completed')]:
            result = dict(receipt,data=dict(examples=examples))
            self.job(key,owner=owner,action=report,observation=dict(summary=receipt,result=result))
            self.assertEqual(a.sync(self.root,self.next_day)['counts'][state],1)

    def test_ml_trial_measurement_requires_matching_completed_validation(self):
        action = dict(tool='ml_trial',horizon=5,code='SZ300829',family='logistic',variant=0)
        result = dict(action,source='ticker_ml',asof=self.next_day,horizon='5',available=True,
                      state='completed',trial=dict(status='ok',variant=0,validation=dict(n=4,wins=3)))
        def measure(**changes):
            return a._measurement(action,self.next_day,dict(result=dict(result,**changes)))
        self.assertIn('3/4 validation calls',measure())
        for change in (dict(state='queued'),dict(horizon='10'),dict(family='catboost'),
                       dict(variant=1),dict(code='BJ920001'),dict(trial={})):
            self.assertIsNone(measure(**change))

    def test_no_unrelated_private_or_broken_work_credited(self):
        key = self.send()
        self.job(key,owner='quant')
        self.job(None)
        self.assertEqual(a.sync(self.root,self.next_day)['counts']['open'],1)
        self.job(key,reflection='abstain')
        self.assertEqual(a.sync(self.root,self.next_day)['counts']['accepted'],1)
        for broken in [dict(summary=dict(available=False),result=dict(source='policy')),
                       dict(summary={},result={}),
                       dict(summary=dict(full=dict(n=0,wins=0)),result=dict(action=self.spec,
                            asof=self.next_day,full=dict(n=0,wins=0))),
                       dict(summary=dict(full=dict(n=1,wins=1)),result=dict(action=self.spec,
                            asof=self.day,full=dict(n=1,wins=1))),
                       dict(summary=dict(full=dict(n=1,wins=1)),result=dict(action=dict(self.spec,horizon=5),
                            asof=self.next_day,full=dict(n=1,wins=1)))]:
            self.job(key,observation=broken)
            report = a.sync(self.root,self.next_day)
            self.assertEqual(report['counts']['accepted'],1)
            self.assertEqual(report['by_role']['chief_supervisor']['adopted'],0)
        self.job(key,day='2026-12-25')
        self.assertEqual(a.sync(self.root,'2026-12-25')['counts']['completed'],1)

    def test_decline_is_terminal_with_evidence_but_no_credit(self):
        key = self.send()
        self.job(key,decision='decline')
        row = a.sync(self.root,self.next_day)['items'][0]
        self.assertEqual((row['state'],row['result']),('declined',self.reason))
        self.assertTrue(row['evidence'])
        self.job(key,day='2026-12-25')
        status = a.sync(self.root,'2026-12-25')
        self.assertEqual(status['counts']['declined'],1)
        self.assertEqual(status['by_role']['chief_supervisor']['adopted'],0)

    def test_escalate_once_even_without_a_new_market_close(self):
        key = self.send()
        self.advance('2026-12-26')
        self.assertEqual(a.sync(self.root,self.day)['counts']['overdue'],0)
        self.advance('2026-12-27')
        state = a.sync(self.root,self.day)
        self.assertEqual(state['counts']['overdue'],1)
        self.assertTrue(state['items'][0]['escalation'])
        self.assertEqual(state,a.sync(self.root,self.day))
        with board.connect(self.path) as db:
            replies = board.thread(db,key)[1:]
            self.assertEqual(len(replies),1)
            self.assertEqual(replies[0]['author'],'operations_manager')
            self.assertIn('@chief_supervisor',replies[0]['body'])
        self.job(key,day='2026-12-28')
        self.assertEqual(a.sync(self.root,'2026-12-28')['counts']['overdue'],0)

    def test_isolation_and_untrusted_board_mentions(self):
        self.assertFalse(a.sync(self.root,self.day)['items'])
        self.assertFalse(self.path.exists())
        self.send(trusted=False)
        self.send('vision_auditor','director')
        self.send('ten_quant','market')
        self.send('director','reviewer')
        self.send('quant','quant')
        self.assertFalse(a.sync(self.root,self.day)['items'])
        good = dict(id=1,decision='accept',reason=self.reason)
        for role in board.PRIVATE | memory.WEB | {'experiment','unknown'}:
            self.assertFalse(a.inbox(self.root,self.day,role))
            with self.assertRaises(ValueError):
                a.validate(role,good)
        for bad in (dict(id=True),dict(id=-1),dict(decision='promote'),dict(reason='@evolution reject'),
                    dict(slack='send')):
            with self.assertRaises(ValueError):
                a.validate('director',dict(good,**bad))

    def test_pending_forward_report_never_counts_as_settled_evidence(self):
        key = self.send()
        action = dict(tool='inspect',source='forward',horizon=10)
        for n, expected in [(None,'accepted'),(19,'completed')]:
            report = dict(asof=self.next_day,horizon='10',source='forward',available=True,
                          data=dict(most_settled={'candidate':dict(n=n)}))
            self.job(key,action=action,observation=dict(summary=dict(available=True),result=report))
            self.assertEqual(a.sync(self.root,self.next_day)['items'][0]['state'],expected)

    def test_owner_turn_updates_original_thread(self):
        import brain_lab
        import brains
        self.day = '2025-01-03'
        self.advance(self.day)
        key = self.send()
        a.sync(self.root,self.day)
        full = dict(n=50,wins=13)
        measured = dict(full=full,control=dict(n=500,wins=130),coverage=.1,delta95=[-.2,.3],
                        stress=full,action=self.spec,asof=self.day)
        def reply(role, task, text):
            context = json.loads(text)
            if 'plan' not in context:
                self.assertEqual(context['questions'][0]['id'],key)
                self.assertIn(a.PROMPT,task)
                return json.dumps(dict(goal='Test peer filter',expected='Higher lift',falsifier='No gain',
                    action=self.action,assignment=dict(id=key,decision='accept',reason=self.reason)))
            self.assertEqual(a.summary(self.root,self.day)['counts']['accepted'],1)
            return json.dumps(dict(decision='retire',lesson='Weak hypothesis',
                                   next='Test a different mechanism',recipient=None))
        api = SimpleNamespace(HERE=self.root,MODEL='fixture',ask=reply)
        with patch.object(brains.org,'snapshot',return_value=self.day), \
             patch.object(brains.policy,'context',return_value={}), \
             patch.object(brains.policy,'check',return_value=dict(allowed=True)), \
             patch.object(brains.policy,'challenge',return_value=dict(status='tested')), \
             patch.object(brain_lab,'catalog',return_value={}),patch.object(brain_lab,'run',return_value=measured):
            self.assertEqual(brains.turn(api,'ten_director')['state'],'complete')
        self.assertEqual(a.summary(self.root,self.day)['counts']['completed'],1)
