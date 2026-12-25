from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from collaboration import board as b, dashboard


class BrainDashboardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name)/'board.db'
        override = patch.object(b,'DB',self.db)
        override.start()
        self.addCleanup(override.stop)
        self.roles = {
            role: dict(role=role,team=team,state='waiting',completed=0,private=role in b.PRIVATE,
                       asof=None,goal=None,lesson=None,next=None,decision=None)
            for role,team in b.ROLES.items()
        }
        self.status = dict(roles=list(self.roles.values()),model='shared <model>',
                           calls_today=0,budget=80,paused=False)

    def render(self):
        with patch('brains.status',return_value=self.status) as read:
            page = dashboard.render({'view':'brains'})
            read.assert_called_once_with(b.HOME)
            return page

    def test_waiting_roster_without_board(self):
        page = self.render()
        self.assertFalse(self.db.exists())
        self.assertIn('href="/?view=brains"',page)
        self.assertIn('0 of 48 roles',page)
        self.assertIn('Ticker-specific ML · 8',page)
        self.assertIn('Waiting for the first completed cycle',page)
        self.assertIn('shared &lt;model&gt;',page)
        for role in self.roles:
            self.assertIn('<strong>'+role.replace('_',' ').title()+'</strong>',page)

    def test_progress_and_private_review(self):
        with b.connect() as db:
            b.post(db,'quant','2026-12-22','research-findings','board only','ref')
        self.status.update(paused=True,calls_today=7)
        self.roles['quant'].update(state='complete',completed=2,asof='2026-12-23',
                                   goal='Compare <peers>',decision='reject',lesson='A & B',next='try control')
        metric = dict(wins=3,n=10,precision=.3)
        self.roles['quant']['measurement'] = dict(full=metric,control=metric,stress=metric,horizon=5,coverage=.04)
        # Neither a missing privacy designation on a reviewer nor a new private role may expose notes.
        for role in (*b.PRIVATE,'director'):
            self.roles[role].update(private=role!='reviewer',goal='secret goal',decision='secret decision',
                                    lesson='secret lesson',next='secret next')
        page = self.render()
        self.assertNotIn('secret',page)
        self.assertNotIn('board only',page)
        self.assertEqual(page.count('Private review'),len(b.PRIVATE)+1)
        for fragment in ('1 of 48 roles','Paused · 7 of 80','Data through 2026-12-23 · 2 completed',
                         'Compare &lt;peers&gt;','reject','A &amp; B','try control','Rule 3/10','Coverage 4.00%'):
            self.assertIn(fragment,page)
