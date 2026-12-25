"""Offline regression tests. No library or live API credentials are used."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aslite import db
import translation as tr


class TermChecks(unittest.TestCase):
    def test_domain_terms_and_notation(self):
        fields = dict(title='Vision–language action models for generalist robot policies',
                      summary='GR00T N1, π₁, VLM, 23.5%, $L = x^2$ and KV caches')
        masked, _, replacements, used = tr.protect(fields, tr.parse_terms(tr.DEFAULT_TERMS))
        self.assertEqual(used['Vision–language action models'], '视觉语言动作模型')
        self.assertEqual(used['generalist robot policies'], '通用机器人策略')
        self.assertEqual(masked['summary'], '[[T2]] [[T3]], [[T4]], [[T5]], [[T6]], [[T7]] and [[T8]]')
        translated = dict(masked, title='用于[[T1]]的[[T0]]')
        result = tr.restore(masked, translated, replacements)
        self.assertEqual(result['title'], '用于通用机器人策略的视觉语言动作模型')
        self.assertEqual(result['summary'], fields['summary'].replace('KV caches', 'KV 缓存'))

    def test_reject_changed_quantities_missing_repeated_or_moved_tokens(self):
        masked, _, replacements, _ = tr.protect(dict(title='VLA', summary='23%'), {})
        for title, summary in [('VLA', '[[T1]]'), ('[[T0]][[T0]]', '[[T1]]'),
                               ('[[T1]]', '[[T0]]'), ('[[T0]]', '[[T1]] 和 42%')]:
            with self.subTest(title=title, summary=summary), self.assertRaises(ValueError):
                tr.restore(masked, dict(title=title, summary=summary), replacements)

    def test_reject_duplicate_entries_and_reserved_markers(self):
        for text in ['VLM = a\nvlm = b', 'no translation', 'name = [[T0]]']:
            with self.subTest(text=text), self.assertRaises(ValueError):
                tr.parse_terms(text)


class LocalTranslation(unittest.TestCase):
    def test_persistent_key_and_removal(self):
        if not tr.vault.win32cred:
            self.skipTest('Windows Credential Manager unavailable')
        self.addCleanup(tr.vault.write,'deepseek','')
        tr.configure(dict(self.settings,remember=True,key='offline-fake'))
        tr._session_keys.clear()
        self.assertEqual(tr.credential('deepseek'),'offline-fake')
        self.assertTrue(tr.config()['providers']['deepseek']['managed'])
        self.assertNotIn('offline-fake',db.setting('translation')+str(tr.config()))
        tr.configure(dict(self.settings,removeSaved=True))
        self.assertFalse(tr.credential('deepseek'))

    def test_connection_and_custom_origin_binding(self):
        settings = dict(self.settings,provider='custom',endpoint='https://example.com/v1',key='test-key')
        tr.configure(settings)
        with patch('translation.requests.post') as post:
            post.return_value.status_code=200
            post.return_value.json.return_value={'choices':[dict(finish_reason='stop',message=dict(content='{"ok":true}'))]}
            tr.check_connection(dict(settings,key=''))
            self.assertEqual(post.call_args.args[0],'https://example.com/v1/chat/completions')
            self.assertFalse(post.call_args.kwargs['allow_redirects'])
            for url in ('http://example.com','https://user@sample.org','https://other.example.com',
                        'https://example.com?secret=abcd'):
                with self.assertRaises(ValueError):
                    tr.check_connection(dict(settings,endpoint=url,key=''))
            post.assert_called_once()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        for context in (patch.multiple(db, DATA=folder, PDF=folder/'pdf', THUMBS=folder/'thumbs',
                                       REPORTS=folder/'reports'),
                        patch.dict(os.environ, {}, clear=True), patch.object(tr, '_file_keys', {}),
                        patch.object(tr, '_session_keys', {})):
            context.start()
            self.addCleanup(context.stop)
        db.init()
        with db.database() as conn:
            conn.execute("INSERT INTO papers(id,meta) VALUES(1,'{}')")
        self.paper = dict(id=1, title='VLM', summary='flow matching', note='private note')
        self.settings = dict(provider='deepseek', model='test-model', terms='flow matching = 流匹配')
        tr.configure(dict(self.settings, key='temporary-test-secret'))

    def test_secret_is_temporary_and_scoped(self):
        self.assertNotIn('temporary-test-secret', db.setting('translation'))
        self.assertNotIn('temporary-test-secret', json.dumps(tr.config()))
        self.assertEqual(tr.credential('deepseek'), 'temporary-test-secret')
        self.assertFalse(any(tr.credential(p) for p in ('minimax', 'minimax_io', 'openai')))
        tr.configure(dict(self.settings, forget=True))
        self.assertFalse(tr.credential('deepseek'))
        os.environ.update(ANTHROPIC_AUTH_TOKEN='test', ANTHROPIC_BASE_URL='https://example.org')
        self.assertFalse(tr.credential('deepseek'))
        os.environ['ANTHROPIC_BASE_URL'] = 'https://api.deepseek.com/anthropic/'
        self.assertEqual(tr.credential('deepseek'), 'test')

    def use_minimax(self, fallback=True):
        tr._file_keys['MINIMAX_API_KEY'] = 'file-test-secret'
        tr.configure(dict(self.settings, provider='minimax', model='MiniMax-M3.1-Flash', fallback=fallback))

    @patch('translation.complete')
    def test_fallback_and_recovery_use_separate_caches(self, complete):
        self.use_minimax()
        valid = dict(title='[[T0]]', summary='[[T1]]')
        complete.side_effect = [tr.requests.Timeout(), valid, valid]
        first = tr.translate(self.paper)
        self.assertTrue(first['fallback'])
        self.assertEqual(first['provider'], 'DeepSeek')
        self.assertEqual(first['summary'], '流匹配')
        self.assertEqual([c.args[:3] for c in complete.call_args_list], [
            ('minimax', 'MiniMax-M3.1-Flash', 'file-test-secret'),
            ('deepseek', 'test-model', 'temporary-test-secret')])
        self.assertTrue(tr.translate(self.paper, cached_only=True)['fallback'])
        self.assertFalse(tr.translate(self.paper)['fallback'])
        self.assertEqual(complete.call_count, 3)
        self.assertEqual(complete.call_args.args[0], 'minimax')
        self.assertTrue(tr.translate(self.paper)['cached'])
        self.assertNotIn('file-test-secret', db.setting('translation') + json.dumps(tr.config()))

    @patch('translation.complete')
    def test_invalid_terms_fall_back_but_local_input_errors_do_not(self, complete):
        self.use_minimax()
        with self.assertRaises(ValueError):
            tr.translate(self.paper, passage='invalid [[T0]]')
        complete.assert_not_called()
        complete.side_effect = [dict(title='', summary='漏译'), dict(title='', summary='[[T0]]')]
        result = tr.translate(self.paper, passage='flow matching')
        self.assertTrue(result['fallback'])
        self.assertEqual(result['summary'], '流匹配')
        self.assertEqual(complete.call_args_list[0].args[3], complete.call_args_list[1].args[3])
        self.assertIsNone(tr.translate(self.paper, cached_only=True))

    @patch('translation.complete', side_effect=ValueError('HTTP 429'))
    def test_fallback_can_be_disabled_and_both_failures_are_reported(self, complete):
        self.use_minimax(fallback=False)
        with self.assertRaisesRegex(ValueError, 'MiniMax 国内 HTTP 429'):
            tr.translate(self.paper)
        self.assertEqual(complete.call_count, 1)
        self.use_minimax()
        with self.assertRaisesRegex(ValueError, 'MiniMax 国内 HTTP 429.*DeepSeek HTTP 429'):
            tr.translate(self.paper)
        self.assertIsNone(tr.translate(self.paper, cached_only=True))

    @patch('translation.complete', side_effect=lambda provider, model, key, payload: payload)
    def test_cache_invalidation_and_passage_privacy(self, complete):
        self.assertIsNone(tr.translate(self.paper, cached_only=True))
        complete.assert_not_called()
        self.assertEqual(tr.translate(self.paper)['summary'], '流匹配')
        self.assertNotIn('private note', str(complete.call_args))
        self.assertTrue(tr.translate(self.paper)['cached'])
        self.assertEqual(complete.call_count, 1)
        self.assertIsNone(tr.translate(dict(self.paper, summary='new version'), cached_only=True))
        for change in (dict(provider='openai'), dict(model='other-model'), dict(terms='flow matching = 自定义')):
            tr.configure(dict(self.settings, **change))
            self.assertIsNone(tr.translate(self.paper, cached_only=True))
        self.assertEqual(tr.translate(self.paper)['summary'], '自定义')
        tr.translate(self.paper, passage='private excerpt')
        self.assertNotIn('VLM', str(complete.call_args))
        with db.database() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM translations').fetchone()[0], 2)
            self.assertNotIn('private excerpt', '\n'.join(conn.iterdump()))

    @patch('translation.requests.post')
    def test_provider_routing_and_response_wrappers(self, post):
        post.return_value.status_code = 200
        content = '<think>internal</think>\n```json\n{"title":"测试","summary":""}\n```'
        post.return_value.json.return_value = dict(choices=[dict(finish_reason='stop', message=dict(content=content))])
        for name, origin in [('minimax', 'api.minimax.cn'), ('minimax_io', 'api.minimax.io'),
                             ('openai', 'api.openai.com'), ('deepseek', 'api.deepseek.com')]:
            with self.subTest(provider=name):
                self.assertEqual(tr.complete(name, 'model', 'fake-key', {})['title'], '测试')
                self.assertTrue(post.call_args.args[0].startswith('https://' + origin + '/'))
                self.assertFalse(post.call_args.kwargs['allow_redirects'])
        tr.complete('minimax', 'MiniMax-M3.1-Flash', 'fake-key', {})
        self.assertEqual(post.call_args.kwargs['json']['reasoning_effort'], 'low')


if __name__ == '__main__':
    unittest.main()
