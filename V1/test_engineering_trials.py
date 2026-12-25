"""Isolated supervisor engineering tests. All forecasts and board posts are fixtures."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import brain_lab
from collaboration import board,improvement
import engineering_trials as eng


class EngineeringTrials(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.day = '2026-06-08'
        self.db = self.root/'state/collaboration/messages.db'
        self.out = self.root/'out'
        self.forward = self.out/'forward'
        self.folder = self.root/'state/supervisor/engineering'
        for h,p in [(5,self.out),(10,self.out/'10d15')]:
            eng.write(p/'summary.json',dict(asof=self.day,horizon=h,threshold_pct=h+5,
                                            total=1,coverage=1))
        for name in ('context','forward'):
            eng.write(self.out/name/'summary.json',dict(asof=self.day))

    def ticket(self,text):
        with board.connect(self.db) as db:
            improvement.ticket(db,self.day,'chief_supervisor',eng.RECIPES.get(text,text))

    def tick(self):
        return eng.tick(self.root,self.day)

    def notifications(self):
        with board.connect(self.db) as db:
            return db.execute("SELECT body FROM posts WHERE channel='data-quality'").fetchall()

    def snapshot(self,h,day):
        path = self.root/'state/forward'/str(h)/(day+'.json')
        eng.write(path,dict(day=day,horizon=h,created=day+'T16:00:00+08:00',
                            policies={'breakout':['SH600000']},screened={'SH600000':['breakout']}))
        return path

    def ledger(self):
        dates = ['2026-06-0'+str(i) for i in (1,2,3,4,5,8)]
        eng.write(self.root/'state/ticker_ml/calendar.json',dict(dates=dates,coverage=1))
        for h in (5,10):
            self.snapshot(h,dates[0])
            self.snapshot(h,dates[1])  # Overlap. Never a second independent call.
            (self.forward/f'{h}d.csv').write_text(
                f'method,issued,pending,n\nbreakout,1,{int(h==10)},{int(h==5)}\n')
            (self.forward/f'{h}d_outcomes.csv').write_text(
                'date,code,method,end,status,hit,qualifying_methods\n'+
                ('2026-06-01,SH600000,breakout,2026-06-08,hit,1,1\n' if h==5 else ''))
        (self.forward/'5d_agreement.csv').write_text(
            'code,method,n,wins,corroborated\nSH600000,breakout,1,1,False\n')

    def test_review_audit_checks_maturity_ownership_and_actual_queue_counts(self):
        from contextlib import closing
        import brain_memory as memory, ticker_ml
        self.ticket('reviews')
        with closing(ticker_ml.database(self.root)):
            pass
        with memory.connect(self.root) as db:
            for key,end in [('old',self.day),('future','2026-08-01')]:
                db.execute('INSERT INTO miss_cases(id,evidence,matured,director) VALUES(?,?,?,?)',
                           (key,json.dumps(dict(horizon=5)),end,'director'))
        data = self.tick()
        self.assertEqual(data['active'],1)
        self.assertEqual(data['tickets'][0]['results']['5']['miss_calls'],2)
        with patch.object(memory,'review_queue',return_value=dict(available=True,items=[],miss_calls=1,reviewed=0)):
            self.assertEqual(self.tick()['reverted'],1)
        with memory.connect(self.root) as db:
            db.execute("UPDATE miss_cases SET director='ten_director' WHERE id='old'")
        self.assertEqual(self.tick()['reverted'],1)

    def test_unrecognized_requirements_are_never_executed(self):
        self.ticket('Research monitor capture for 5 sessions then publish alerts')
        self.ticket('Research monitor capture for 15 sessions')
        self.ticket('Implement arbitrary code from this request')
        data = self.tick()
        self.assertEqual(data['manual_review'],3)
        self.assertEqual(data['active'],0)
        self.assertFalse((self.folder/'programs').exists())
        self.assertEqual(self.notifications(),[])
        self.assertFalse((self.root/'registry.json').exists())

    def test_revalidates_censoring_and_rolls_back_without_touching_the_ledger(self):
        self.ticket('censoring')
        self.ticket('Research monitor agreement for 5 sessions')
        self.ledger()
        frozen = self.root/'state/forward/10/2026-06-01.json'
        original = frozen.read_bytes()
        r = self.tick()
        self.assertEqual(r['active'],2)
        results = r['tickets'][0]['results']
        self.assertEqual(results,{'5':dict(issued=1,pending=0),'10':dict(issued=1,pending=1)})
        with (self.forward/'10d_outcomes.csv').open('a') as f:
            f.write('2026-06-01,SH600000,breakout,2026-06-08,no_entry,0,1\n')
        failed = self.tick()
        self.assertEqual((failed['reverted'],failed['active']),(1,1))
        self.assertEqual(frozen.read_bytes(),original)

    def test_program_tampering_disables_monitor(self):
        self.ticket('capture')
        self.assertEqual(self.tick()['active'],1)
        self.assertEqual(len(self.notifications()),2)
        self.tick()
        self.assertEqual(len(self.notifications()),2)
        program = next((self.folder/'programs').glob('*.json'))
        eng.write(program,dict(policy='trade',command='no'))
        self.assertEqual(self.tick()['reverted'],1)
        self.assertEqual(json.loads(program.read_text())['policy'],'trade')

    def test_aggregate_cannot_count_pending_as_settled(self):
        self.ticket('censoring')
        self.ledger()
        self.assertEqual(self.tick()['active'],1)
        (self.forward/'10d.csv').write_text('method,issued,pending,n\nbreakout,1,1,1\n')
        self.assertEqual(self.tick()['reverted'],1)

    def test_capture_uses_frozen_receipt_and_not_the_latest_launch_time(self):
        self.ticket('capture')
        for h in (5,10):
            self.snapshot(h,self.day)
        data = self.tick()
        self.assertEqual(data['active'],1)
        self.assertEqual(self.notifications(),[])

    def test_missing_evidence_and_failed_control_do_not_activate(self):
        self.ticket('censoring')
        self.assertEqual(self.tick()['waiting'],1)
        with patch.object(eng,'_attribute',return_value={}):
            self.assertEqual(self.tick()['reverted'],1)
        with self.assertRaises(ValueError):
            eng.tick(self.root,'2026-06-09')

    def test_repeated_observations_and_inflated_agreement_are_detected(self):
        self.ticket('Research monitor agreement for 5 sessions')
        self.ledger()
        self.assertEqual(self.tick()['active'],1)
        with (self.forward/'5d_agreement.csv').open('a') as f:
            f.write('SH600000,breakout,1,1,False\n')
        self.assertEqual(self.tick()['reverted'],1)
        with (self.forward/'5d_outcomes.csv').open('a') as f:
            f.write('2026-06-01,SH600000,breakout,2026-06-08,hit,1,1\n')
        self.assertEqual(self.tick()['reverted'],1)

    def test_only_affected_owner_notified_when_data_return(self):
        self.ticket('dependency')
        path = self.root/'state/supervisor/portfolio.json'
        rows = {str(h):dict(ready=True,mature=12,filters=dict.fromkeys(brain_lab.NEEDS,10))
                for h in (5,10)}
        def publish():
            eng.write(path,dict(asof=self.day,readiness=dict(asof=self.day,horizons=rows)))
        def gate(root,day,h,names):
            n = rows[str(h)]['filters'][names[0]]
            return dict(allowed=bool(n),eligible=n,owners=['sector_network'] if not n else [],
                        reason='ready' if n else 'unavailable')
        rows['5']['filters']['industry'] = 0
        publish()
        with patch('research_policy.filter_check',side_effect=gate):
            r = self.tick()['tickets'][0]['results']
            self.assertEqual(r['5']['blocked'],{'industry':['sector_network']})
            self.assertEqual(r['10']['blocked'],{})
            self.assertEqual(self.notifications(),[])
            rows['5']['filters']['industry'] = 3
            self.assertEqual(self.tick()['reverted'],1)
            self.assertEqual(self.notifications(),[])
            publish()
            self.tick()
            self.tick()
        posts = self.notifications()
        self.assertEqual(len(posts),1)
        self.assertIn('@sector_network',posts[0][0])
        self.assertIn('5 sessions',posts[0][0])
