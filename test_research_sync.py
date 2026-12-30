from contextlib import ExitStack
from datetime import date, timedelta
from unittest.mock import patch

from aslite import db
import benchmarks
import classics
from discovery import item
import surveys
import sync
from test_library import LibraryTest


class ResearchJobs(LibraryTest):
    def setUp(self):
        super().setUp()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(sync.progress, running=True, done=0, total=0, error=''))
        for name in ('refresh','refresh_team','refresh_affiliations','refresh_adapters','works','find_models'):
            self.stack.enter_context(patch.object(benchmarks, name, return_value=2 if name.startswith('refresh') else []))
        for name in ('discover','refresh','works'):
            self.stack.enter_context(patch.object(surveys, name, return_value=1 if name=='refresh' else []))
        for name in ('read','metadata'):
            self.stack.enter_context(patch.object(classics, name, return_value=[]))

    def test_targeted_sync_refreshes_after_lists_and_does_not_touch_main_schedule(self):
        with patch('sync.sync_topics') as topics, patch('sync.write_reports') as digest:
            sync.sync(research_only=True)
        self.assertFalse(sync.status()['running'])
        self.assertEqual(sync.status()['done'],sync.status()['total'])
        self.assertFalse(sync.status()['error'])
        topics.assert_not_called()
        digest.assert_not_called()
        self.assertEqual(db.setting('last_sync'),'')
        self.assertEqual({c.args[0] for c in classics.read.call_args_list},set(classics.ROBOT_LISTS))
        self.assertEqual(benchmarks.refresh.call_count,2)
        benchmarks.refresh_adapters.assert_called_once()
        surveys.refresh.assert_called_once()
        surveys.works.assert_called_once()
        self.assertEqual(sync.sources()['RoboDojo']['count'],2)

    def test_regular_sync_isolates_board_failure_and_refreshes_surveys(self):
        benchmarks.refresh.side_effect=lambda name: (_ for _ in ()).throw(ValueError('offline')) if name=='dojo' else 8
        with patch('sync.INSTITUTIONS',[]),patch('sync.recent',return_value=[]), \
                patch('sync.reference_papers',return_value=[]),patch('sync.enrich',return_value=[]), \
                patch('sync.daily_papers',return_value=[]), self.assertLogs(level='WARNING'):
            sync.sync()
        self.assertIn('offline',sync.sources()['RoboDojo']['error'])
        self.assertEqual(sync.sources()['RoboTwin 2.0']['count'],8)
        self.assertEqual(sync.status()['done'],sync.status()['total'])
        self.assertTrue(db.setting('last_sync'))
        surveys.refresh.assert_called_once()

    def test_classics_only_and_concurrent_requests(self):
        self.assertFalse(sync.start(research_only=True))
        sync.sync(classics_only=True)
        benchmarks.refresh.assert_not_called()
        benchmarks.refresh_adapters.assert_not_called()
        surveys.refresh.assert_not_called()
        self.assertEqual(sync.status()['done'],sync.status()['total'])
        with patch('sync.start',return_value=True) as start:
            self.assertTrue(self.post('/api/sync',{'researchOnly':True}).json['started'])
            self.assertTrue(start.call_args.kwargs['research_only'])
        self.assertEqual(self.post('/api/sync',{'researchOnly':True,'classicsOnly':True}).status_code,400)

    def test_backfilled_references_do_not_take_over_daily_digest(self):
        old=(date.today()-timedelta(days=100)).isoformat()
        record=item('Robot history','https://arxiv.org/abs/2601.54321',old,'论文',
                    arxiv='2601.54321', research_backfill=True)
        db.store([record])
        self.assertEqual(sync.digest(7),[])
