from datetime import date, timedelta
from unittest.mock import Mock, patch

from aslite import db
from discovery import daily_papers, item
from institutions import affiliations
from test_library import LibraryTest


class SignalsTest(LibraryTest):
    def test_official_report_survives_a_busy_week(self):
        today = date.today()
        p = item('π₁', 'https://example.org/pi1', (today-timedelta(days=7)).isoformat(),
                 '技术报告', org='Physical Intelligence', topics=['具身智能'])
        p['links']['https://example.org/pi1.pdf']='官方 PDF'
        pid, = db.store([p])
        db.store([item('Robot policy '+str(i),f'https://example.org/{i}',today.isoformat(),
                       '论文',summary='embodied robot dexterous grasping',votes=150) for i in range(20)])
        top = self.client.get('/api/papers?view=today').json['items'][0]
        self.assertEqual(top['id'],pid)
        self.assertEqual(top['pick']['reasons'][0],'近期官方报告')
        prefs = self.client.get('/api/picks').json
        prefs['weights']['org']=0
        self.post('/api/picks',prefs)
        self.assertNotIn(pid,[r['id'] for r in self.client.get('/api/papers?view=today').json['items']])

    def test_explained_top_picks_and_preferences(self):
        today = date.today()
        def report(i, age=0):
            return item('Robot policy ' + str(i), f'https://example.org/{i}',
                        (today-timedelta(days=age)).isoformat(), '技术报告',
                        topics=['具身智能'], org='Physical Intelligence' if i == 0 else 'Other')
        ids = db.store([report(i) for i in range(16)] + [report(17, 31)])
        prefs = self.client.get('/api/picks').json
        self.assertEqual(self.post('/api/picks', dict(prefs, limit=1)).status_code, 400)
        self.post('/api/picks', dict(prefs, limit=10))
        res = self.client.get('/api/papers?view=today').json
        self.assertEqual(res['total'], 10)
        top = res['items'][0]
        self.assertEqual(top['id'], ids[0])
        self.assertNotIn('influence', top['pick']['available'])
        self.assertIn('重点机构 Physical Intelligence', top['pick']['reasons'])
        self.post('/api/papers/' + str(ids[0]), {'read': True})
        self.post('/api/papers/' + str(ids[1]), {'saved': True})
        items = self.client.get('/api/papers?view=today').json['items']
        self.assertNotIn(ids[0], [p['id'] for p in items])
        self.assertIn('saved', items[0]['pick']['available'])
        self.assertEqual(self.client.get('/api/papers?sort=smart').json['total'], 17)

    def test_personal_order_uses_current_bookmarks(self):
        today = date.today().isoformat()
        saved, match, popular = db.store([
            item('Dexterous grasping with tactile sensing', 'https://example.org/seed', today, '论文'),
            item('Tactile sensing for dexterous grasping', 'https://example.org/match', today, '论文',
                 summary='A robot uses tactile sensing to improve dexterous grasping.'),
            item('Large-scale distributed language model training', 'https://example.org/popular',
                 today, '论文', votes=100, citations=100),
        ])
        self.post(f'/api/papers/{saved}', {'saved': True})
        self.post('/api/interests', {'action':'search','q':'language model training'})
        picks = self.client.get('/api/papers?view=personal').json['items']
        self.assertLess([p['id'] for p in picks].index(match), [p['id'] for p in picks].index(popular))
        self.assertTrue(any(reason.startswith('收藏相似') for reason in picks[0]['pick']['reasons']))
        self.post(f'/api/papers/{saved}', {'saved': False})
        picks = self.client.get('/api/papers?view=personal').json['items']
        self.assertEqual(picks[0]['id'], popular)
        self.assertFalse(any('收藏相似' in reason for paper in picks for reason in paper['pick']['reasons']))

    def test_search_selection_prioritizes_authors_institutions_and_content(self):
        today=date.today().isoformat()
        seed,author,org,content,popular=db.store([
            item('Tactile robot grasp stabilization','https://example.org/starter',today,'论文',
                 org='Research Institute',authors='Alex Wang, Sam Lee'),
            item('Control with sparse observations','https://example.org/author',today,'论文',
                 authors='Alex Wang'),
            item('Training efficient visual models','https://example.org/org',today,'论文',
                 org='Research Institute'),
            item('Tactile robot grasp stabilization with contact sensing','https://example.org/content',today,'论文'),
            item('Popular language model','https://example.org/trending',today,'论文',votes=100,citations=100),
        ])
        self.post('/api/interests',{'action':'search_paper','pid':seed})
        top=self.client.get('/api/papers?view=today').json['items']
        self.assertEqual({p['id'] for p in top[:3]},{author,org,content})
        reasons={p['id']:' '.join(p['pick']['reasons']) for p in top}
        self.assertIn('同作者 · Alex Wang',reasons[author])
        self.assertIn('同机构 · Research Institute',reasons[org])
        self.assertIn('内容相近',reasons[content])
        self.assertNotIn('基于搜索后选阅',reasons[popular])
        self.assertFalse(db.paper(seed)['saved'])
        self.post('/api/interests',{'action':'clear'})
        items=self.client.get('/api/papers?view=personal').json['items']
        self.assertFalse(any(p['pick'].get('search_priority') for p in items))

    def test_metrics_merge_and_order(self):
        row = dict(id='2502.05855', title='DexVLA', publishedAt='2025-02-15', upvotes=9,
                   githubStars=78, githubRepo='https://github.com/example/repo')
        mock = Mock()
        mock.json.return_value = [{'paper': row}]
        with patch('discovery.fetch', return_value=mock):
            p, = daily_papers()
            pid, = db.store([p])
            row.update(upvotes=0, githubStars=None)
            db.store(daily_papers())
        self.assertEqual((db.paper(pid)['votes'], db.paper(pid)['stars']), (0, 78))
        mock.json.return_value = {'results': [dict(ids={'arxiv': 'https://arxiv.org/abs/2502.05855'},
            authorships=[], cited_by_count=14, primary_location={'source': {
                'display_name': 'arXiv', 'type': 'repository'}})]}
        with patch('institutions.fetch', return_value=mock):
            db.store(affiliations([dict(p, votes=0)]))
        db.store([item('Other', 'https://example.org', '2026-01-01', '论文')])
        for sort in ('votes', 'citations', 'stars'):
            paper = self.client.get('/api/papers?sort=' + sort).json['items'][0]
            self.assertEqual((paper['id'], paper['citations']), (pid, 14))
            self.assertNotIn('venue', paper)
