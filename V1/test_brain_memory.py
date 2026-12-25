"""Exercise the research journal with a temporary database and a simulated Shanghai clock."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import brain_memory as memory
from collaboration import board


class BrainMemoryTests(unittest.TestCase):
    day = '2026-12-22'
    tomorrow = '2026-12-23'
    model = 'fixture'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = dt.datetime.fromisoformat(self.day+'T12:00:00+08:00').timestamp()
        clock = patch.object(memory, 'time')
        clock.start().time.side_effect = lambda: self.now
        self.addCleanup(clock.stop)
        # Keep WAL files open on Windows. Calls still use independent connections and commits.
        self.enterContext(memory.connect(self.root))

    def claim(self, role=None, day=None):
        return memory.claim(self.root, day or self.day, self.model, role)

    def status(self):
        return memory.status(self.root, self.model)

    def role_status(self, role):
        return next(r for r in self.status()['roles'] if r['role']==role)

    def complete(self, job, text):
        memory.save(self.root, job, 'plan', dict(goal=text))
        memory.save(self.root, job, 'observation', dict(summary=text, detail='raw data'))
        memory.save(self.root, job, 'reflection', dict(lesson=text, decision=text, next=text))

    def test_rotation_prefers_unserved_and_oldest_close(self):
        self.assertEqual(len(memory.ORDER), len(board.ROLES))
        self.assertEqual(set(memory.ORDER), set(board.ROLES))
        first = self.claim()
        self.assertEqual(first['role'], memory.ORDER[0])
        self.complete(first, 'first close')
        self.assertEqual(self.claim(first['role']), 'idle')
        # A new market close must not restart the roster before the other roles get a turn.
        for role in memory.ORDER[1:]:
            job = self.claim(day=self.tomorrow)
            self.assertEqual(job['role'], role)
            self.complete(job, 'second close')
        job = self.claim(day=self.tomorrow)
        self.assertEqual(job['role'], first['role'])
        self.complete(job, 'second close')
        self.assertEqual(self.claim(day=self.tomorrow), 'idle')
        self.assertEqual(self.role_status(first['role'])['completed'], 2)
        with self.assertRaises(ValueError):
            self.claim('unregistered')

    def test_recall_scoped_to_role_completed_work_and_close(self):
        self.assertEqual(memory.recall(self.root, 'director', self.day), [])
        self.complete(self.claim('reviewer'), 'other identity')
        self.complete(self.claim('director'), 'earlier')
        job = self.claim('director', self.tomorrow)
        memory.save(self.root, job, 'plan', dict(goal='later'))
        records = memory.recall(self.root, 'director', self.tomorrow)
        self.assertEqual([r['lesson'] for r in records], ['earlier'])
        memory.save(self.root, job, 'observation', dict(summary='later'))
        memory.save(self.root, job, 'reflection', dict(lesson='later'))
        records = memory.recall(self.root, 'director', self.day)
        self.assertEqual([r['evidence'] for r in records], ['earlier'])
        self.assertNotIn('raw data', str(records))
        self.assertEqual(memory.recall(self.root, 'director', '2026-12-21'), [])
        self.assertEqual(memory.recall(self.root, 'unknown', self.tomorrow), [])
        latest = memory.recall(self.root, 'director', self.tomorrow, limit=1)
        self.assertEqual([r['lesson'] for r in latest], ['later'])

    def test_full_roster_rotates_across_the_unchanged_daily_call_budget(self):
        self.assertEqual(memory.DAILY_LIMIT,88)
        served = set(memory.ORDER[:43])
        with memory.connect(self.root) as db:
            db.executemany('INSERT INTO sessions(role,asof,reflection) VALUES(?,?,?)',
                           [(r,self.day,'{}') for r in served])
            db.executemany('INSERT INTO calls VALUES(?,?,?,?,?)',
                           [(self.day,r,self.day,s,self.now) for r in served for s in ('plan','reflection')])
        job = self.claim()
        served.add(job['role'])
        for stage in ('plan','reflection'):
            self.assertTrue(memory.charge(self.root,job,stage))
        self.complete(job,'first close')
        self.assertEqual(self.claim(),'budget')
        remaining = set(board.ROLES)-served
        self.assertEqual(len(remaining),4)
        self.now += 86400
        for _ in range(4):
            job = self.claim(day=self.tomorrow)
            remaining.remove(job['role'])
            self.complete(job,'second close')
        self.assertFalse(remaining)

    def test_status_redacts_all_private_roles(self):
        self.assertTrue(all(r['state']=='waiting' for r in self.status()['roles']))
        for role in board.PRIVATE:
            self.complete(self.claim(role), 'private finding')
            row = self.role_status(role)
            self.assertTrue(row['private'])
            self.assertEqual((row['completed'], row['state']), (1, 'complete'))
            self.assertEqual(memory.recall(self.root, role, self.day)[0]['lesson'], 'private finding')
        self.complete(self.claim('director'), 'public finding')
        self.assertEqual(self.role_status('director')['lesson'], 'public finding')
        self.assertNotIn('private finding', json.dumps(self.status()))
        self.assertNotIn('raw data', json.dumps(self.status()))

    @patch.object(memory, 'DAILY_LIMIT', 1)
    def test_budget_at_call_boundary_and_shanghai_midnight(self):
        self.now = dt.datetime.fromisoformat(self.day+'T23:59:59+08:00').timestamp()
        job = self.claim('director')
        self.assertTrue(memory.charge(self.root, job, 'plan'))
        memory.save(self.root, job, 'plan', dict(goal='inspect'))
        memory.save(self.root, job, 'observation', dict(summary='saved'))
        self.assertFalse(memory.charge(self.root, job, 'reflection'))
        self.assertEqual(self.claim('quant'), 'budget')
        self.assertEqual(self.status()['calls_today'], 1)
        self.now += 1
        self.assertEqual(self.status()['calls_today'], 0)
        resumed = self.claim('director', self.tomorrow)
        self.assertEqual(resumed['asof'], self.day)
        self.assertEqual(json.loads(resumed['observation'])['summary'], 'saved')
        self.assertTrue(memory.charge(self.root, resumed, 'reflection'))

    def test_expired_lease_fences_old_worker_and_preserves_checkpoint(self):
        job = self.claim('director')
        self.assertEqual(self.claim('quant'), 'busy')
        self.now += 500
        self.assertTrue(memory.charge(self.root, job, 'plan'))
        memory.save(self.root, job, 'plan', dict(goal='resume'))
        self.now += 101
        self.assertEqual(self.claim('director'), 'busy')
        self.now += 500
        new = self.claim('director')
        self.assertNotEqual(new['owner'], job['owner'])
        self.assertEqual((new['failures'], new['plan']), (1, job['plan']))
        with self.assertRaises(RuntimeError):
            memory.save(self.root, job, 'observation', dict(summary='stale'))
        with self.assertRaises(RuntimeError):
            memory.charge(self.root, job, 'reflection')
        self.assertEqual(self.status()['calls_today'], 1)
        self.now += 601
        self.assertEqual(self.claim('director'), 'idle')
        self.assertEqual(self.role_status('director')['state'], 'failed')

    def test_retry_preserves_experiment_and_bounds_failures(self):
        job = self.claim('director')
        memory.save(self.root, job, 'plan', dict(goal='test'))
        memory.save(self.root, job, 'observation', dict(summary='frozen'))
        self.assertEqual(self.role_status('director')['state'], 'review')
        memory.fail(self.root, job, ValueError('malformed response'))
        self.assertEqual(self.role_status('director')['state'], 'retry')
        self.now += 899
        self.assertEqual(self.claim('director'), 'idle')
        self.now += 1
        retry = self.claim('director')
        self.assertEqual(retry['observation'], job['observation'])
        memory.fail(self.root, retry, ValueError('malformed again'))
        self.now += 901
        self.assertEqual(self.claim('director'), 'idle')
        self.assertEqual(self.role_status('director')['state'], 'failed')
        self.assertEqual(self.claim('director', self.tomorrow)['asof'], self.tomorrow)

    def test_manual_pause_and_manager_cooldown(self):
        job = self.claim('director')
        flag = memory.home(self.root)/'PAUSE'
        flag.touch()
        self.assertTrue(self.status()['paused'])
        self.assertFalse(memory.charge(self.root, job, 'plan'))
        self.assertEqual(self.claim(), 'paused')
        flag.unlink()
        quota = self.root/'state'/'supervisor'/'quota.json'
        quota.parent.mkdir()
        quota.write_text(json.dumps(dict(retry_after=self.now+20)), encoding='utf8')
        self.assertEqual(self.claim(), 'paused')
        self.now += 20
        self.assertFalse(self.status()['paused'])
        self.assertEqual(self.status()['calls_today'], 0)
        self.assertEqual(self.claim('director')['failures'], 0)

    def test_llm_quota_pauses_all_roles_without_exhausting_retries(self):
        job = self.claim('director')
        self.assertTrue(memory.charge(self.root, job, 'plan'))
        memory.fail(self.root, job, RuntimeError('Usage limit reached'))
        self.assertTrue(self.status()['paused'])
        self.now += 3599
        self.assertEqual(self.claim('quant'), 'paused')
        self.now += 1
        self.assertFalse(self.status()['paused'])
        self.assertEqual(self.claim('director')['failures'], 0)
        self.assertEqual(self.status()['calls_today'], 1)
