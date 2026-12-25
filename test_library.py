"""Local integration tests for catalog sync and reading data."""
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aslite import db
import classics
from discovery import item
import sync


class LibraryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)
        storage = patch.multiple(db, DATA=path, PDF=path/'pdf', THUMBS=path/'thumbs',
                                 REPORTS=path/'reports')
        storage.start()
        self.addCleanup(storage.stop)
        db.init()
        from serve import app
        self.client = app.test_client()

    def post(self, url, data):
        return self.client.post(url, json=data, headers={'X-Radar': '1'})


class DiscoveryTests(LibraryTest):
    def test_focus_filters_sources_dates_and_custom_affiliations(self):
        today = date.today()
        org = 'Physical Intelligence'
        report = item('π₁', 'https://www.pi.website/blog/pi1', today.isoformat(),
                      '技术报告', org=org, topics=['具身智能'])
        report['links']['https://www.pi.website/download/pi1.pdf'] = '官方 PDF'
        db.store([report,
                  item('Model', 'https://huggingface.co/nvidia/test', (today - timedelta(days=9)).isoformat(),
                       '模型', 'NVIDIA Research'),
                  item('Undated release', 'https://www.pi.website/blog/test', '', '研究动态', org),
                  item('Other', 'https://arxiv.org/abs/2601.12345', today.isoformat(),
                       '论文', 'Stanford University', arxiv='2601.12345')])
        url = '/api/papers?view=focus'
        recent = self.client.get(url + '&days=7').json
        self.assertEqual(recent['total'], 1)
        self.assertEqual(recent['items'][0]['publication']['channel'], '官方报告')
        self.assertEqual(self.client.get(url).json['total'], 2)
        self.assertEqual(self.client.get(url + '&days=0').json['total'], 3)
        self.assertEqual(self.post('/api/settings', dict(focus=['Unknown'])).status_code, 400)
        self.assertIn(['Stanford University', 1], self.client.get('/api/focus-options').json['affiliations'])
        self.post('/api/settings', dict(focus=[org, 'Stanford University']))
        self.post('/api/settings', dict(org=org, enabled=False))
        selected = self.client.get(url).json
        self.assertEqual(selected['total'], 1)
        self.assertEqual(selected['items'][0]['publication']['channel'], 'arXiv')
        self.post('/api/settings', dict(focus=[]))
        self.assertEqual(self.client.get(url).json['total'], 0)
        self.assertEqual(self.client.get('/api/papers?view=orgs').json['total'], 4)

    def test_similar_uses_all_bookmarks_before_filtering_and_updates_immediately(self):
        db.store([item('Dexterous robot policy', 'https://example.org/a', '2025-01-01', '论文'),
                  item('Control', 'https://example.org/b', '2025-02-01', '论文',
                       summary='dexterous robot policy'),
                  item('Vision', 'https://example.org/c', '2025-03-01', '论文', summary='segmentation')])
        url = '/api/papers?sort=similar'
        self.assertEqual(self.client.get(url).json['items'][0]['id'], 3)
        self.post('/api/papers/1', {'saved': True})
        rows = self.client.get(url).json['items']
        self.assertEqual([p['id'] for p in rows], [2, 3, 1])
        self.assertIn('dexterous', rows[0]['shared_terms'])
        self.assertEqual(self.client.get(url + '&start=2025-02-01').json['items'][0]['id'], 2)
        self.post('/api/papers/1', {'saved': False})
        self.assertEqual(self.client.get(url).json['items'][0]['id'], 3)


class CatalogTests(LibraryTest):
    repo = 'keon/awesome-physical-ai'
    sample = ('- **Example**, *Long Paper Title*, [[Paper](https://arxiv.org/abs/2103.00020v2)] '
              '[[Website](https://test.example/)] [[Code](https://github.com/user/repo)]')

    def test_model_name_beats_newer_partial_match(self):
        original = item('$π_0$ robot policy', 'https://arxiv.org/abs/2410.24164', '2024-10-31',
                        '论文', shortnames=[r'$\pi_0$'])
        newer = item('$π_{0.5}$ robot policy', 'https://arxiv.org/abs/2504.16054', '2025-04-22',
                     '论文', shortnames=[r'$\pi_{0.5}$'])
        db.store([original, newer])
        for term, expected in [('pi0', original), ('π₀', original), ('pi0.5', newer), ('π₀.₅', newer)]:
            rows = self.client.get('/api/papers', query_string={'q': term}).json['items']
            self.assertEqual(rows[0]['title'], expected['title'])

    def test_merge_without_overwriting_existing_paper(self):
        original = item('Canonical title', 'https://arxiv.org/abs/2103.00020', '2021-03-01',
                        '论文', summary='Official abstract', arxiv='2103.00020', version=4)
        pid, = db.store([original])
        self.post(f'/api/papers/{pid}', {'saved': True, 'note': 'personal'})
        for repo in (self.repo, 'Psi-Robot/Awesome-VLA-Papers', self.repo):
            self.assertEqual(db.store(classics.parse(repo, self.sample)), [pid])
        p = db.paper(pid)
        self.assertEqual((p['title'], p['summary'], p['note'], p['saved']),
                         ('Canonical title', 'Official abstract', 'personal', 1))
        self.assertEqual(len(p['classics']), 2)
        self.assertEqual(p['links']['https://test.example/'], '项目')
        self.assertEqual(classics.pending(), [])
        self.assertEqual(sync.digest(7), [])
        self.assertEqual(self.client.get('/api/papers?view=classics&q=Example').json['total'], 1)
        self.assertEqual(self.client.get('/api/papers?view=classics&catalog=other').json['total'], 0)

    def test_browse_links_distinct_ids_and_retry(self):
        line = ('|2023.06|🔥[**AWQ**] Title(@Lab)|[[pdf]](https://browse.arxiv.org/pdf/2306.00978.pdf)'
                '|[[code]](https://github.com/user/repo) ![](https://img.shields.io/github/stars/user/repo)|')
        repo = 'xlite-dev/Awesome-LLM-Inference'
        first, second = db.store(classics.parse(repo, line + '\n' + self.sample))
        self.assertNotEqual(first, second)
        self.assertEqual(db.paper(first)['shortnames'], ['AWQ'])
        self.assertEqual(len(db.paper(first)['links']), 2)
        with patch('classics.get_response', side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                list(classics.metadata())
        self.assertEqual(len(classics.pending()), 2)
        entries = [dict(_id=aid, _version=1, title='Full title', published='2023-06-01',
                        summary='Full abstract') for aid in classics.pending()]
        with patch('classics.get_response'), patch('classics.parse_response', return_value=entries):
            db.store(classics.metadata())
        self.assertFalse(classics.pending())
        self.assertEqual(db.paper(first)['title'], 'Full title')
        self.assertEqual(db.paper(first)['links']['https://github.com/user/repo'], '代码')
        self.assertEqual(self.client.get('/api/state').json['counts']['classics'], 2)


class ReadingTests(LibraryTest):
    def setUp(self):
        super().setUp()
        db.store([item('π₁', 'https://example.org/a', '', '技术报告'),
                  item('Other', 'https://example.org/b', '', '技术报告')])
        self.url = '/api/papers/1/highlights'
        self.data = dict(anchors=[dict(page=2, start=20, quote='vision'),
                                  dict(page=3, start=0, quote='model')],
                         source='vision model', translation='视觉模型')

    def test_notebook_includes_old_highlights_and_searches_both_languages(self):
        self.post(self.url, dict(self.data, comment='分块实验'))
        with db.database() as conn:
            conn.execute('DELETE FROM note_activity')
        self.post('/api/papers/2', dict(note='整篇总结'))
        url = '/api/papers?view=notes'
        self.assertEqual(self.client.get('/api/state').json['counts']['notes'], 2)
        self.assertEqual([p['id'] for p in self.client.get(url).json['items']], [2, 1])
        for term in ['vision', '视觉模型', 'pi1 分块']:
            match, = self.client.get('/api/papers', query_string=dict(view='notes', q=term)).json['items']
            self.assertEqual(match['id'], 1)
            self.assertEqual(match['excerpts'][0]['last_page'], 3)
            self.assertNotIn('anchors', match['excerpts'][0])
        self.assertEqual(self.client.get(url + '&section=paper').json['items'][0]['id'], 2)
        self.assertEqual(self.client.get(url + '&section=comment').json['total'], 1)
        self.assertEqual(self.client.get(url + '&section=paper&q=vision').json['total'], 0)

    def test_concurrent_edits_do_not_overwrite_or_delete_newer_notes(self):
        paper = '/api/papers/1'
        self.post(paper, dict(note='新版', previous_note=''))
        self.assertEqual(self.post(paper, dict(note='旧草稿', previous_note='')).status_code, 409)
        self.assertEqual(self.client.get(self.url + '?include_note=1').json['note'], '新版')
        note, = self.post(self.url, self.data).json
        url = self.url + '/' + str(note['id'])
        self.post(url, dict(comment='新批注', previous_comment=''))
        for operation in [dict(comment='旧草稿'), dict(delete=True)]:
            self.assertEqual(self.post(url, dict(previous_comment='', **operation)).status_code, 409)
        self.assertEqual(self.client.get(self.url).json[0]['comment'], '新批注')

    def test_progress_scoped_to_paper_and_read_status_unchanged(self):
        url = '/api/papers/1/progress'
        for invalid in [0, -1, 6, True, '2']:
            self.assertEqual(self.post(url, dict(page=invalid, pages=5)).status_code, 400)
        for page in (3, 2):
            self.assertEqual(self.post(url, dict(page=page, pages=5)).status_code, 200)
        p = db.paper(1)
        self.assertEqual((p['last_page'], p['page_count'], p['read']), (2, 5, 0))
        self.assertIsNone(db.paper(2)['last_page'])
        self.assertIn('data-page="2"', self.render_reader(p))

    @staticmethod
    def render_reader(paper):
        from flask import render_template
        from serve import app
        with app.test_request_context():
            return render_template('reader.html', paper=paper)

    def test_save_reselect_comment_export_and_delete(self):
        saved, = self.post(self.url, dict(self.data, translation='')).json
        url = self.url + '/' + str(saved['id'])
        self.post(url, dict(comment='我的笔记 <tag>'))
        updated, = self.post(self.url, self.data).json
        self.assertEqual(updated['comment'], '我的笔记 <tag>')
        self.assertEqual(updated['translation'], '视觉模型')
        self.assertEqual(self.client.get(self.url).json, [updated])
        self.assertEqual(self.client.get('/api/state').json['counts']['library'], 1)
        self.assertEqual(self.client.get('/api/papers?view=library').json['items'][0]['highlights'], 1)
        export = self.client.get(self.url + '.md')
        self.assertIn('attachment', export.headers['Content-Disposition'])
        text = export.get_data(as_text=True)
        export.close()
        for result in ('第 2–3 页', 'reader/1#page=2&note=', 'vision model', '视觉模型', '我的笔记'):
            self.assertIn(result, text)
        self.assertNotIn('<tag>', text)
        self.assertEqual(self.post(url.replace('/1/', '/2/'), dict(delete=True)).status_code, 404)
        self.assertEqual(self.post(url, dict(delete=True)).json, [])
        self.assertEqual(db.paper(1)['highlights'], 0)

    def test_highlights_are_distinct_by_location_and_reject_malformed_data(self):
        self.assertEqual(self.client.post(self.url, json=self.data).status_code, 403)
        self.assertEqual(self.post(self.url.replace('/1/', '/3/'), self.data).status_code, 404)
        for invalid in ([], [None], [dict(page=0, start=3, quote='x')], self.data['anchors'][::-1]):
            self.assertEqual(self.post(self.url, dict(self.data, anchors=invalid)).status_code, 400)
        self.post(self.url, self.data)
        self.data['anchors'][0]['start'] = 40
        self.assertEqual(len(self.post(self.url, self.data).json), 2)
