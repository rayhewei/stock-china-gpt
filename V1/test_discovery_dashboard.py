"""The supervisor dashboard consumes public discovery summaries without running a scan."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from collaboration import board, dashboard


class DiscoveryDashboardTests(unittest.TestCase):
    def test_read_only_even_before_first_oversight_review(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            css = root/'collaboration'/'board.css'
            css.parent.mkdir()
            css.write_bytes((board.HOME/'collaboration'/'board.css').read_bytes())
            with patch.multiple(board,HOME=root,DB=root/'state'/'board.db'):
                self.assertIn('Waiting for the first scan',dashboard.render({'view':'supervisor'}))
                self.assertFalse((root/'state').exists())
                summary = root/'state'/'supervisor'/'discovery'/'summary.json'
                summary.parent.mkdir(parents=True)
                data = json.dumps(dict(state='paused',next_action='Resume after approval'))
                summary.write_text(data,encoding='utf8')
                page = dashboard.render({'view':'supervisor'})
                self.assertIn('Organizational discovery · Paused',page)
                self.assertIn('Resume after approval',page)
                self.assertIn('Waiting for the first supervisor review',page)
                self.assertEqual(summary.read_text(encoding='utf8'),data)
                self.assertFalse(board.DB.exists())

    def test_active_trial_first_and_preserve_fractional_measurements(self):
        trial = dict(id='a',day='2026-12-21',title='Reduce review lag',status='testing',
                     kind='handoff',owner='operations_manager',partner='director',post=8,
                     evidence='Repeated delays',hypothesis='Reviewers lack context',
                     change='Include the ledger',metric='review_lag',baseline=1.25,
                     direction='decrease',min_delta=0.125,stop='Abort on a missed deadline',
                     review=dict(role='performance_auditor',approve=True,reason='Measurable'),
                     results=[dict(day='2026-12-22',arm='control',value=1.125,exposed=False),
                              dict(day='2026-12-23',arm='trial',value=0,exposed=True),
                              dict(day='2026-12-24',arm='followup',value=None,exposed=False)])
        ended = dict(id='b',day='2026-12-22',title='Other request',status='rolled_back',effect=0,reason='No improvement')
        page = dashboard.discovery_view(dict(state='ready',active='a',observations=4,metrics=12,
            changes=[dict(metric='pending_reviews',previous=8,current=5,delta=-3)],proposals=[ended,trial]))
        self.assertEqual(page.count('<details open>'),1)
        self.assertLess(page.index('Reduce review lag'),page.index('Other request'))
        for term in ('4 distinct closes','12 workflow metrics','Owner Operations Manager · Partner Director',
                     'Repeated delays','Reviewers lack context','Include the ledger','Review Lag',
                     'Baseline 1.25','Minimum decrease of 0.125','Abort on a missed deadline',
                     'Performance Auditor · Approved · Measurable','href="/?thread=8"',
                     'Control</td><td>1.125</td><td>No','Trial</td><td>0</td><td>Yes',
                     'Follow-up</td><td>—','Pending Reviews','<td>-3</td>','Rolled Back','Measured effect · 0','No improvement'):
            self.assertIn(term,page)

    def test_untrusted_content_private_reviews_and_invalid_links(self):
        attack = '<img src=x onerror="bad()">'
        item = dict(title=attack,status=attack,owner=attack,metric=attack,stop=attack,
                    results=[dict(day=attack,value=attack)],post='1" onclick="oops',
                    review=dict(role='performance_auditor',approve=False,reason=attack))
        private = dict(review=dict(role='reviewer',approve=True,reason='private vote'),post=True)
        page = dashboard.discovery_view(dict(state='error',next_action=attack,
            proposals=[private,item,dict(status='proposed')],changes=[dict(metric=attack)]))
        self.assertNotIn('<img',page.lower())
        self.assertIn('&lt;img',page)
        self.assertNotIn('href=',page)
        self.assertIn('Private review',page)
        self.assertNotIn('private vote',page)
        self.assertNotIn('Approved',page)
        self.assertIn('Performance Auditor · Declined',page)
        self.assertIn('Pending',page)

    def test_chief_record_and_evidence(self):
        page = dashboard.discovery_view(dict(state='ready',asof='2026-12-24',
            track_record=dict(closes=4,abstentions=1,incomplete=0,missed_turns=0,
                              passed_probation=1,statuses=dict(declined=2)),
            measurements=dict(declined_handoffs=2,completed_handoffs=0)))
        for term in ('4 recent closes','1 passed probation','Latest observations · 2026-12-24',
                     'Declined Handoffs','Completed Handoffs'):
            self.assertIn(term,page)
