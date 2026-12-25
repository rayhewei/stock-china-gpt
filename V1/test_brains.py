"""Offline integration tests for the LLM boundary, memory, scheduler and local tools."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import json
import tempfile
import unittest

import agents
import brain_lab
import brain_memory as memory
import brains
from collaboration import board


class BrainTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.api = SimpleNamespace(HERE=self.root, MODEL='fixture', ask=Mock())
        self.day = '2025-10-14'
        self.plan = dict(goal='Compare an earnings filter', expected='Positive difference',
                         falsifier='No improvement',
                         action=dict(tool='test',spec=dict(horizon=5,stress='late',filters=['fundamental'])))
        self.notes = dict(lesson='Previous evidence was weak', next='Test a distinct control',
                          decision='revise', recipient='quant')
        self.result = dict(full=dict(n=20,wins=7), control=dict(n=50,wins=15),
                           coverage=.4, delta95=[-.2,.3], stress=dict(n=10,wins=3))
        self.close = self.enter_patch(patch.object(brains.org,'snapshot',return_value=self.day))
        self.enter_patch(patch.object(brain_lab,'catalog',return_value={}))
        self.enter_patch(patch.object(brains.policy,'context',return_value={}))
        self.gate = self.enter_patch(patch.object(brains.policy,'check',return_value=dict(allowed=True)))
        self.run_lab = self.enter_patch(patch.object(brain_lab,'run',return_value=self.result))

    def enter_patch(self, item):
        result = item.start()
        self.addCleanup(item.stop)
        return result

    def respond(self, *values):
        self.api.ask.side_effect = [json.dumps(v) for v in values]

    def test_agent_chooses_rule_executes_reviews_remembers_and_hands_off(self):
        def reply(role, task, context):
            self.assertTrue(task.startswith(brains.START))
            data = json.loads(context)
            if 'plan' not in data:
                self.assertEqual(data['own_journal'],[])
                return json.dumps(self.plan)
            self.assertEqual(data['result'],self.result)
            return json.dumps(self.notes)
        self.api.ask.side_effect = reply
        def run(root, day, spec):
            with memory.connect(root) as db:
                row = db.execute('SELECT plan,observation FROM sessions WHERE asof=?',(day,)).fetchone()
                self.assertEqual(json.loads(row['plan'])['action']['spec'],spec)
                self.assertIsNone(row['observation'])
            return self.result
        self.run_lab.side_effect = run
        self.assertEqual(brains.tick(self.api,{})['state'],'complete')
        self.assertEqual(brains.turn(self.api,'director')['state'],'idle')
        self.assertEqual(self.api.ask.call_count,2)
        summary = memory.findings(self.root,self.day)
        self.assertEqual(summary[0]['decision'],'revise')
        self.assertEqual(summary[0]['measurement']['full']['n'],20)
        self.assertEqual(memory.findings(self.root,'2025-10-13'),[])
        brains.share(self.root)
        with board.connect(self.root/'state'/'collaboration'/'messages.db') as db:
            self.assertEqual(db.execute('SELECT count(*) FROM posts').fetchone()[0],1)
            self.assertIn('@quant',db.execute('SELECT body FROM posts').fetchone()[0])
            self.assertEqual(db.execute('SELECT count(*) FROM tasks').fetchone()[0],0)
        self.close.return_value = later = '2025-10-15'
        other = brains.planning_context(self.root,later,'quant')
        self.assertFalse(other['own_journal'])
        self.assertEqual(other['questions'][0]['question'],self.notes['next'])
        self.respond(self.plan,dict(self.notes,recipient=None))
        self.assertEqual(brains.turn(self.api,'director')['state'],'complete')
        prior = json.loads(self.api.ask.call_args_list[-2].args[2])['own_journal']
        self.assertEqual(prior[0]['evidence']['full']['wins'],7)
        self.assertEqual(prior[0]['lesson'],self.notes['lesson'])

    def test_resume_only_review_after_invalid_answer(self):
        self.respond(self.plan,dict(self.notes,recipient='reviewer'),self.notes)
        self.assertEqual(brains.turn(self.api,'director')['state'],'error')
        self.assertEqual(memory.recall(self.root,'director',self.day),[])
        with memory.connect(self.root) as db:
            db.execute('UPDATE sessions SET retry=0')
        self.close.return_value = '2025-10-15'
        status = brains.turn(self.api,'director')
        self.assertEqual((status['asof'],status['state']),(self.day,'complete'))
        self.run_lab.assert_called_once()
        self.assertEqual(self.api.ask.call_count,3)

    def test_blocked_plan_is_registered_but_cannot_execute_or_issue_work(self):
        self.gate.return_value = dict(allowed=False,reason='unavailable',horizon=5)
        self.respond(self.plan,self.notes)
        self.assertEqual(brains.turn(self.api,'director')['state'],'complete')
        self.run_lab.assert_not_called()
        with memory.connect(self.root) as db:
            frozen = db.execute('SELECT identity,gate FROM registrations').fetchone()
            job = db.execute('SELECT plan,observation,reflection FROM sessions').fetchone()
        self.assertEqual(frozen['identity'],brains.org.fingerprint(json.loads(job['plan'])))
        self.assertFalse(json.loads(frozen['gate'])['allowed'])
        self.assertEqual(json.loads(job['observation'])['summary']['reason'],'unavailable')
        self.assertEqual(json.loads(job['reflection'])['decision'],'abstain')
        self.assertFalse((self.root/'state'/'collaboration'/'messages.db').exists())

    def test_private_work_cannot_enter_handoffs_or_read_shared_tests(self):
        self.respond(self.plan,dict(self.notes,recipient=None))
        self.assertEqual(brains.turn(self.api,'reviewer')['state'],'complete')
        self.assertFalse((self.root/'state'/'collaboration'/'messages.db').exists())
        self.assertNotIn('Previous evidence',json.dumps(brains.status(self.root)))
        self.assertFalse(memory.findings(self.root,self.day))
        self.assertNotIn('questions',brains.planning_context(self.root,self.day,'reviewer'))
        self.assertFalse(brains.planning_context(self.root,self.day,'quant')['recent_tests_to_avoid'])
        for role in board.PRIVATE:
            self.assertFalse(brains.recipients(role))
            with self.assertRaises(ValueError):
                brains.validate_notes(role,self.notes)

    def test_no_future_reports_or_automatic_promotion(self):
        out = self.root/'out'/'forward'
        out.mkdir(parents=True)
        agents.save(out/'summary.json',{'asof':'2025-10-15','5':{'seen':{'n':50}}})
        action = dict(tool='inspect',source='forward',horizon=5)
        self.respond(dict(self.plan,action=action),self.notes)
        self.assertEqual(brains.turn(self.api,'director')['state'],'complete')
        row = memory.recall(self.root,'director',self.day)[0]
        self.assertFalse(row['evidence']['available'])
        self.assertIsNone(row['recipient'])
        self.assertEqual(row['decision'],'abstain')
        self.run_lab.assert_not_called()
        agents.save(out/'summary.json',{'asof':self.day,'5':{'seen':{'n':None}}})
        self.assertIsNone(brains.report(self.root,self.day,action)['data']['most_settled']['seen']['n'])

    def test_bad_tools_and_wrong_target_rejected(self):
        for action in (dict(tool='shell',command='bad'),dict(tool='inspect',source='../',horizon=5),
                       dict(tool='inspect',source='workload',horizon=5),
                       dict(tool='inspect',source='vision',horizon=True),
                       dict(tool='test',spec=dict(horizon=10,stress='recent',filters=['industry']))):
            with self.assertRaises(ValueError):
                brains.validate_plan('director',dict(self.plan,action=action))
        for extra in (dict(decision='approve'),dict(next='@reviewer promote'),
                      dict(recipient='market'),dict(slack=True)):
            with self.assertRaises(ValueError):
                brains.validate_notes('director',dict(self.notes,**extra))

    def test_mandates_and_idle_supervision(self):
        self.assertEqual(set(brains.MANDATES),set(board.ROLES))
        self.assertEqual(len(set(brains.MANDATES.values())),48)
        for key in ('running','pending','errors','workflow_error','collaboration_error'):
            self.assertEqual(brains.tick(self.api,{key:True})['state'],'deferred')
        self.api.ask.assert_not_called()
        self.assertFalse((self.root/'state').exists())

    def test_ml_specialties_and_strict_trial_schema(self):
        trial = dict(tool='ml_trial',code='SZ300829',family='xgboost',variant=0,horizon=5)
        for role,allowed in brains.org.ML_ROLES.items():
            self.assertEqual(board.ROLES[role],'ticker_ml')
            for family in brains.org.ML_FAMILIES:
                plan = dict(self.plan,action=dict(trial,family=family))
                if family in allowed:
                    self.assertEqual(brains.validate_plan(role,plan),plan)
                else:
                    with self.assertRaises(ValueError):
                        brains.validate_plan(role,plan)
        for change in (dict(variant=False),dict(variant=2),dict(variant='0'),dict(horizon=5.0),
                       dict(code='SH1'),dict(code='../x'),dict(family='script'),dict(command='run')):
            with self.assertRaises(ValueError):
                brains.validate_plan('ml_director',dict(self.plan,action=dict(trial,**change)))
        with self.assertRaises(ValueError):
            brains.validate_plan('director',dict(self.plan,action=trial))

    def test_ml_turn_registers_request_and_revisits_results_without_claiming_evidence(self):
        role = 'xgboost_researcher'
        trial = dict(tool='ml_trial',code='SZ300829',family='xgboost',variant=0,horizon=10)
        plan = dict(self.plan,action=trial)
        def request(root,day,owner,action):
            with memory.connect(root) as db:
                row = db.execute('SELECT identity FROM registrations WHERE asof=? AND role=?',
                                 (day,owner)).fetchone()
                self.assertEqual(row['identity'],brains.org.fingerprint(plan))
            return dict(action,available=True,asof=day,state='queued',role=owner)
        examples = []
        def brief(root,day,h):
            return dict(asof=day,horizon=h,codes=[trial['code']],examples=examples if h==10 else [])
        worker = SimpleNamespace(brief=brief,request=Mock(side_effect=request),history=Mock(return_value=[]))
        self.enter_patch(patch.dict('sys.modules',{'ticker_ml':worker}))
        self.respond(plan,self.notes)
        self.assertEqual(brains.turn(self.api,role)['state'],'queued')
        worker.request.assert_called_once_with(self.root,self.day,role,trial)
        self.run_lab.assert_not_called()
        self.assertEqual(memory.findings(self.root,self.day),[])
        self.assertEqual(memory.recall(self.root,role,self.day),[])
        self.assertEqual(self.api.ask.call_count,1)
        self.assertIn('ml_trial',self.api.ask.call_args_list[0].args[1])
        ctx = json.loads(self.api.ask.call_args_list[0].args[2])
        self.assertEqual(ctx['allowed_ml_families'],['xgboost'])
        self.assertIn(trial['code'],ctx['ticker_ml']['10']['codes'])
        examples.append(dict(code=trial['code'],family='xgboost',n=3,wins=1))
        next_day = '2025-10-15'
        self.close.return_value = next_day
        report = dict(tool='inspect',source='ticker_ml',horizon=10)
        self.assertEqual(brains.report(self.root,next_day,report)['data']['examples'],examples)
        worker.history.return_value = [dict(trial,state='completed',asof=self.day)]
        ctx = brains.planning_context(self.root,next_day,role)
        worker.history.assert_called_with(self.root,next_day,role)
        self.assertEqual(ctx['own_ml_requests'],worker.history.return_value)
        self.assertEqual(ctx['ticker_ml']['10']['examples'],examples)
        self.assertEqual(ctx['ticker_ml']['5']['examples'],[])

    def start_ml(self):
        import ticker_ml
        self.owner = 'ml_director'
        self.action = dict(tool='ml_trial',code='SH600006',family='lightgbm',variant=1,horizon=5)
        self.enter_patch(patch.object(ticker_ml,'universe',return_value=[self.action['code']]))
        self.enter_patch(patch.object(ticker_ml,'brief',side_effect=lambda root,day,h:
                                    dict(asof=day,horizon=h,codes=[self.action['code']])))
        self.respond(dict(self.plan,action=self.action))
        self.assertEqual(brains.turn(self.api,self.owner)['state'],'queued')
        self.assertEqual(self.api.ask.call_count,1)
        self.assertEqual(memory.review_queue(self.root,self.day)['queued'],1)
        with memory.connect(self.root) as db:
            row = db.execute('SELECT * FROM sessions').fetchone()
            self.assertIsNone(row['owner'])
            self.assertIsNone(row['reflection'])

    def finish_ml(self,**change):
        import ticker_ml
        trial = dict(status='ok',variant=1,validation=dict(n=44,wins=6,precision=6/44))
        other = dict(status='ok',variant=0,validation=dict(n=10,wins=10,precision=1.))
        report = dict(asof=self.day,horizon=5,status='ok',selected='lightgbm',
                      families={'lightgbm':dict(variant=0,trials=[other,trial],rolling=dict(n=3,wins=3))})
        report.update(change)
        with closing(ticker_ml.database(self.root)) as db,db:
            db.execute('INSERT INTO runs(day,code,h,result) VALUES(?,?,?,?)',
                       (self.day,self.action['code'],5,json.dumps(report)))

    def test_queued_trial_is_resumed_after_rollover_before_other_work(self):
        self.start_ml()
        self.assertEqual(brains.turn(self.api,self.owner)['state'],'queued')
        self.assertEqual(self.api.ask.call_count,1)
        self.finish_ml()
        self.close.return_value = '2025-10-15'
        self.assertEqual(memory.review_queue(self.root,self.close.return_value)['ready'],1)
        self.respond(dict(self.notes,recipient=None))
        with patch('challengers.review_one',side_effect=AssertionError('unexpected new review')):
            outcome = brains.tick(self.api,{})
        self.assertEqual((outcome['state'],outcome['asof'],outcome['role']),('complete',self.day,self.owner))
        evidence = json.loads(self.api.ask.call_args.args[2])['result']
        self.assertEqual(evidence['trial']['validation']['wins'],6)
        self.assertFalse(evidence['selected'])
        self.assertNotIn('rolling',evidence)
        self.assertEqual(self.api.ask.call_count,2)
        self.assertEqual(memory.findings(self.root,self.day)[0]['measurement']['validation']['n'],44)
        self.assertEqual(memory.review_queue(self.root,self.day)['reviewed'],1)
        self.close.return_value = self.day
        self.assertEqual(brains.turn(self.api,self.owner)['state'],'idle')

    def test_legacy_abstention_gets_one_separate_review_without_mutation(self):
        self.start_ml()
        self.finish_ml()
        with memory.connect(self.root) as db:
            db.execute('UPDATE sessions SET reflection=?,posted=0',
                       (json.dumps(dict(self.notes,decision='abstain',recipient=None)),))
            original = tuple(db.execute('SELECT observation,reflection,posted FROM sessions').fetchone())
        queue = memory.review_queue(self.root,self.day)
        self.assertEqual((queue['legacy'],queue['ready'],queue['reserved']),(1,1,1))
        self.respond(self.notes)
        self.assertEqual(brains.turn(self.api)['state'],'complete')
        self.assertEqual(brains.turn(self.api,self.owner)['state'],'idle')
        self.assertEqual(memory.recall(self.root,self.owner,self.day)[0]['decision'],'revise')
        self.assertEqual(memory.review_queue(self.root,self.day)['reviewed'],1)
        with memory.connect(self.root) as db:
            self.assertEqual(tuple(db.execute('SELECT observation,reflection,posted FROM sessions').fetchone()),
                             original)
            self.assertEqual(db.execute('SELECT count(*) FROM ml_reviews').fetchone()[0],1)

    def test_unavailable_expired_and_paused_requests_never_trigger_a_review(self):
        import ticker_ml
        self.start_ml()
        self.assertEqual(memory.review_queue(self.root,'2025-10-15')['expired'],1)
        self.finish_ml(horizon=10)
        self.assertEqual(memory.review_queue(self.root,self.day)['unavailable'],1)
        (ticker_ml.state(self.root)/'PAUSE').touch()
        self.assertEqual(brains.turn(self.api,self.owner)['state'],'paused')
        self.assertEqual(self.api.ask.call_count,1)

    def test_pending_reserve_and_miss_stages_stop_new_plans(self):
        self.start_ml()
        with memory.connect(self.root) as db:
            db.execute("INSERT INTO miss_cases(id,matured) VALUES('test',?)",(self.day,))
        with patch.object(memory,'DAILY_LIMIT',5):
            queue = memory.review_queue(self.root,self.day)
            self.assertEqual((queue['remaining'],queue['reserved'],queue['miss_calls']),(4,3,2))
            self.assertEqual(brains.turn(self.api,'quant')['state'],'reserved')
            with memory.connect(self.root) as db:
                db.execute("UPDATE miss_cases SET diagnosis='{}'")
            self.assertEqual(memory.review_queue(self.root,self.day)['miss_calls'],1)
            self.assertEqual(memory.claim(self.root,self.day,'fixture','quant')['role'],'quant')
        self.assertEqual(self.api.ask.call_count,1)

    def test_assigned_code_survives_example_rotation_for_its_specialist_only(self):
        role = 'lightgbm_researcher'
        case = dict(code='SH600006',horizon=5,specialists=[role])
        cases = [case,dict(case,code='SH600007',specialists=[]),dict(case,code='SH600008')]
        with patch('oversight.assignment',return_value=dict(cases=cases)), \
                patch('ticker_ml.universe',return_value=['SH600006','SH600007']), \
                patch('ticker_ml.brief',side_effect=lambda root,day,h:dict(asof=day,horizon=h,codes=[])):
            ctx = brains.planning_context(self.root,self.day,role)
        self.assertEqual(ctx['ticker_ml']['5']['codes'],['SH600006'])
        self.assertEqual(ctx['ticker_ml']['10']['codes'],[])

    def test_exact_measured_trial_counts_once_without_reproduction_credit(self):
        import portfolio
        self.start_ml()
        self.finish_ml()
        from collections import Counter
        def count():
            totals = Counter()
            portfolio._journals(self.root,self.day,self.day,{self.owner:totals})
            return tuple(totals[k] for k in ('ml_requests','measured','ml_measured','ml_reviewed',
                                             'closed','reproduced'))
        self.assertEqual(count(),(1,1,1,0,0,0))
        self.respond(dict(self.notes,recipient=None))
        self.assertEqual(brains.turn(self.api)['state'],'complete')
        self.assertEqual(count(),(1,1,1,1,1,0))

    def test_mutated_or_mismatched_queue_acknowledgements_stay_unavailable(self):
        self.start_ml()
        self.finish_ml()
        with memory.connect(self.root) as db:
            original = json.loads(db.execute('SELECT observation FROM sessions').fetchone()[0])
            for key,value in [('role','ticker_model_selector'), ('family','xgboost'),('variant',0),
                              ('code','SH600004'), ('horizon','10'), ('asof','2025-10-13')]:
                observation = dict(original,result=dict(original['result'],**{key:value}))
                db.execute('UPDATE sessions SET observation=?',(json.dumps(observation),))
                db.commit()
                self.assertEqual(memory.review_queue(self.root,self.day)['unavailable'],1,key)
        self.assertEqual(brains.turn(self.api,self.owner)['state'],'unavailable')
        self.assertEqual(self.api.ask.call_count,1)

    def test_ml_history_links_completed_trial_and_excludes_other_roles_and_future(self):
        import ticker_ml
        role = 'probability_calibrator'
        action = dict(tool='ml_trial',code='SZ300829',family='temporal',variant=1,horizon=5)
        self.assertEqual(ticker_ml.history(self.root,self.day,role),[])
        with patch.object(ticker_ml,'universe',return_value=[action['code']]):
            for day in ('2025-10-09','2025-10-10','2025-10-13',self.day,'2025-10-15'):
                receipt = ticker_ml.request(self.root,day,role,action)
                self.assertEqual(receipt['state'],'queued')
            ticker_ml.request(self.root,self.day,'ml_director',action)
            trial = dict(status='ok',variant=1,brier=.06)
            report = dict(selected='temporal',families=dict(temporal=dict(trials=[trial],variant=1)))
            with closing(ticker_ml.database(self.root)) as db,db:
                db.execute('INSERT INTO runs(day,code,h,result) VALUES(?,?,?,?)',
                           (self.day,action['code'],5,json.dumps(report)))
            obs = brains.observe(self.root,self.day,dict(action=action),role)
            self.assertEqual(obs['result']['trial'],trial)
            self.assertNotIn('full',obs['summary'])
        items = ticker_ml.history(self.root,self.day,role)
        self.assertEqual([x['asof'] for x in items],[self.day,'2025-10-13','2025-10-10'])
        self.assertEqual([x['state'] for x in items],['completed','expired','expired'])
        self.assertEqual(items[0]['trial'],trial)
        self.assertTrue(all(x['role']==role for x in items))

    def test_ml_turn_cannot_queue_an_invented_ticker(self):
        action = dict(tool='ml_trial',code='SZ300829',family='temporal',variant=1,horizon=5)
        self.respond(dict(self.plan,action=action))
        worker = SimpleNamespace(brief=lambda root,day,h:dict(asof=day,horizon=h,codes=['SH600000']),
                                 request=Mock(),history=Mock(return_value=[]))
        with patch.dict('sys.modules',{'ticker_ml':worker}):
            self.assertEqual(brains.turn(self.api,'ml_director')['state'],'error')
        worker.request.assert_not_called()
        self.gate.assert_not_called()

    def test_other_roles_can_work_after_recoveries_only_when_idle(self):
        self.api.SLOT = agents.SLOT
        folder = self.root/'state'/'supervisor'
        folder.mkdir(parents=True)
        now = brains.dt.datetime.now(memory.ZONE)
        health = dict(pending=['quant'])
        proof = dict(restarts=2,slot=self.api.SLOT.isoformat(),time=now.isoformat(),running=False)
        with patch.object(brains,'turn',return_value=dict(state='complete')) as worker:
            for changes in (dict(restarts=1),dict(running=True),dict(restart=True),dict(slot='old'),
                            dict(time=(now-brains.dt.timedelta(hours=1)).isoformat())):
                agents.save(folder/'health.json',dict(proof,**changes))
                self.assertEqual(brains.tick(self.api,health)['state'],'deferred')
            worker.assert_not_called()
            agents.save(folder/'health.json',proof)
            self.assertEqual(brains.tick(self.api,health)['state'],'complete')
            memory.defer_for_quota(self.root)
            self.assertEqual(brains.tick(self.api,health)['state'],'paused')
            worker.assert_called_once()

    def test_codex_boundary_and_ordinary_assignment_feedback(self):
        requests = []
        def execute(cmd, **kwargs):
            requests.append((cmd,kwargs['input'].decode()))
            Path(cmd[cmd.index('-o')+1]).write_text('ok')
            return SimpleNamespace(returncode=0)
        with patch.object(agents,'HERE',self.root),patch('shutil.which',return_value='codex'), \
                patch('subprocess.run',side_effect=execute), patch('builtins.print'), \
                patch.object(memory,'recall',return_value=['journal secret']), \
                patch.object(board,'brief',return_value=['board secret']), \
                patch('urllib.request.getproxies',return_value={}):
            agents.ask('director','Assignment','input')
            self.assertIn('journal secret',requests[-1][1])
            self.assertIn('board secret',requests[-1][1])
            for role in (*board.PRIVATE,*memory.WEB,'experiment'):
                agents.ask(role,'Assignment','input')
                self.assertNotIn('secret',requests[-1][1])
            agents.ask('director','Independent veto.','input')
            self.assertNotIn('secret',requests[-1][1])
            for role,task in (('chief_supervisor','Organizational discovery.'),
                              ('performance_auditor','Organizational review.')):
                agents.ask(role,task,'workflow counts')
                cmd,prompt = requests[-1]
                self.assertIn('web_search="disabled"',cmd)
                self.assertIn('shell_tool',cmd)
                self.assertIn('unified_exec',cmd)
                self.assertIn('read-only',cmd)
                self.assertIn('workflow counts',prompt)
                self.assertNotIn('secret',prompt)
            agents.ask('market',brains.START+'plan','input')
            cmd, prompt = requests[-1]
            self.assertIn('web_search="disabled"',cmd)
            self.assertIn('shell_tool',cmd)
            self.assertIn('read-only',cmd)
            self.assertIn('>15%',prompt)
            self.assertNotIn('secret',prompt)
