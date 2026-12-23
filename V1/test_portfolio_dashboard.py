"""Portfolio rendering uses local supervisor files and only public evidence."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from collaboration import board as b, dashboard


class PortfolioDashboardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.home = self.root/'state'/'supervisor'
        self.db = self.root/'state'/'collaboration'/'messages.db'
        css = self.root/'collaboration'/'board.css'
        css.parent.mkdir()
        css.write_text((b.HOME/'collaboration'/'board.css').read_text(encoding='utf8'),encoding='utf8')
        replace = patch.multiple(b,HOME=self.root,DB=self.db)
        replace.start()
        self.addCleanup(replace.stop)

    def write(self,name,data):
        path = self.home/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(data),encoding='utf8')

    def test_fresh_start_no_new_state(self):
        page = dashboard.render({'view':'portfolio'})
        self.assertIn('href="/?view=portfolio"',page)
        self.assertIn('Waiting for the first supervisor portfolio report',page)
        self.assertFalse((self.root/'state').exists())

    def test_scoped_fields_safe_links_and_missing_data(self):
        roles = [dict(role=k,team=v,calls=4,seconds=23,quota=0,audit_checks=11,audit_errors=2,
                      lesson='private vote',approve='private vote',retired=900 if k in b.PRIVATE else 2)
                 for k,v in b.ROLES.items()]
        tasks = dict(counts=dict(open=1,accepted=0,completed=0,declined=0,overdue=1),
            items=[dict(id=125,owner='ten_director',author='chief_supervisor',question='Try <breadth>',
                        due='2026-12-26',state='open',overdue=True),
                   dict(id=126,owner='reviewer',author='chief_supervisor',question='private vote'),
                   dict(id='1"><script>',owner='quant',author='director')])
        ready = dict(horizons={'5':dict(mature=34427,filters={'industry':0},reports={'forward':False}),
                               '10':dict(error='Stale <report>')},
                     feeds={'news_events':dict(available=False)})
        candidate = dict(method='board<algo>',role='director',horizon=5,state='measured',n=34,wins=12,
                         delta=.012,change95=[-.01,.02])
        report = dict(asof='2026-12-23',since='2026-12-17',time='2026-12-23T17:00:00+08:00',
            roster=roles,assignments=tasks,allocation=['quant','director'],readiness=ready,
            gpu_job_seconds=dict(vision=78),forward=dict(asof='2026-12-22',settled={'5':0,'10':0},ready=False),
            candidates=[candidate,dict(candidate,role='vision_auditor',method='private vote')])
        self.write('portfolio.json',report)
        self.write('dispatch/latest.json',dict(requested='quant',order=['promotion','quant','vision'],
            runs=[dict(track='promotion',state='returned',seconds=1),dict(track='quant',state='<started>')]))
        page = dashboard.render({'view':'portfolio'})
        for label in ('Research portfolio','Quant requested','promotion → quant → vision','&lt;started&gt;',
                      'Weekly scorecard','Quota','Forward ledger · 2026-12-22 · Pending update',
                      'board&lt;algo&gt;','12 / 34','+1.20','-1.00 to +2.00','34,427',
                      'News Events · unavailable','Stale &lt;report&gt;','11 / 2','GPU job time',
                      'href="/?thread=125"','Overdue','Try &lt;breadth&gt;'):
            self.assertIn(label,page)
        for role in b.ROLES:
            self.assertIn(role.replace('_',' ').title(),page)
        for label in ('<script>', 'private vote','/ 900','href="/?thread=126"'):
            self.assertNotIn(label,page)
        self.assertFalse(self.db.exists())

    def test_normal_board_does_not_replace_portfolio(self):
        self.write('portfolio.json',dict(asof='2026-12-23',forward=dict(ready=True,asof='2026-12-23')))
        with b.connect(self.db) as db:
            b.post(db,'quant','2026-12-23','research-findings','board message','source')
        page = dashboard.render({'view':'portfolio'})
        self.assertIn('Forward ledger · 2026-12-23 · Current',page)
        self.assertNotIn('board message',page)
        self.assertIn('board message',dashboard.render({}))
        trial = dashboard.render({'view':'workflows'})
        self.assertIn('With equal throughput',trial)
        self.assertIn('Forward results are scored separately',trial)
