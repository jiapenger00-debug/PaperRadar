from datetime import date,timedelta
import json
from unittest.mock import patch

from aslite import db
from discovery import item
from test_library import LibraryTest
import interests
import daily


class InterestTest(LibraryTest):
    def setUp(self):
        super().setUp()
        self.pids=db.store([item(title,'https://example.org/'+str(i),
                             (date.today()-timedelta(days=50 if i==3 else 0)).isoformat(),
                             '论文',topics=['具身智能'],arxiv=f'2406.0000{i}')
                            for i,title in enumerate([
           'Low latency KV cache quantization',
           'Faster KV cache quantization',
           'Dexterous manipulation and grasping',
           'Dexterous manipulation through tactile grasping',
           'Longer contexts for video understanding'])])

    def action(self,action,**kwargs):
        r=self.post('/api/interests',dict(action=action,**kwargs))
        self.assertEqual(r.status_code,200)
        return r.json

    def profile(self):
        return self.client.get('/api/interests').json

    def ranked(self,view='personal'):
        return self.client.get('/api/papers?view='+view).json['items']

    def test_cold_start_chinese_search_and_age(self):
        self.assertFalse(self.profile()['terms'])
        initial=[p['id'] for p in self.ranked()]
        for q in ('灵巧操作','dexterous manipulation','https://test.example.org/page','sk-secret','somebody@example.org'):
            self.action('search',q=q)
        profile=self.profile()
        self.assertEqual(profile['total'],1)
        self.assertEqual(profile['terms'][0]['term'],'dexterous manipulation')
        self.assertEqual(profile['recent'][0]['amount'],1)
        results=self.ranked()
        self.assertEqual({r['id'] for r in results[:2]},set(self.pids[2:4]))
        self.assertIn('匹配搜索',results[0]['pick']['reasons'][0])
        self.assertNotIn(self.pids[3],[p['id'] for p in self.ranked('today')])
        t=profile['recent'][0]['id']
        with db.database() as conn:
            conn.execute('UPDATE interest_signals SET touched=touched-? WHERE id=?',(interests.DAY*32,t))
        self.action('search',q='KV 缓存')
        self.assertIn(self.ranked()[0]['id'],self.pids[:2])
        self.action('remove',id=t)
        self.action('clear')
        self.assertEqual(initial,[p['id'] for p in self.ranked()])

    def test_reading_votes_pause_and_reset(self):
        seed,similar=self.pids[:2]
        self.post('/api/papers/'+str(seed),{'read':True,'note':'private_secret_memo'})
        self.assertEqual(self.ranked()[0]['id'],similar)
        self.assertNotIn('private_secret_memo',str(self.profile()))
        self.assertNotIn(seed,[r['id'] for r in self.ranked()])
        self.action('vote',pid=similar,value=-1)
        for rows in [self.ranked(),self.ranked('today'),daily.candidates()]:
            self.assertNotIn(similar,[p['id'] for p in rows])
        self.action('pause',paused=True)
        self.action('dwell',pid=seed)
        self.action('search',q='embodied')
        self.assertEqual(self.profile()['total'],2)
        self.assertIn(similar,[p['id'] for p in self.ranked()])
        self.action('pause',paused=False)
        self.action('vote',pid=similar,value=0)
        self.assertEqual(self.ranked()[0]['id'],similar)
        self.action('clear')
        db.init()
        self.assertEqual(self.profile()['total'],0)
        self.assertTrue(db.paper(seed)['read'])
        self.assertEqual(db.paper(seed)['note'],'private_secret_memo')

    def test_dwell_is_bounded_and_negative_feedback_demotes_neighbors(self):
        a,b=self.pids[:2]
        self.action('dwell',pid=a)
        self.action('dwell',pid=a)
        self.assertEqual(self.profile()['recent'][0]['amount'],15)
        self.assertEqual(self.ranked()[0]['id'],b)
        self.action('vote',pid=a,value=-1)
        self.assertEqual(self.ranked()[-1]['id'],b)
        self.assertTrue(any(p['muted'] for p in self.profile()['recent']))
        self.action('vote',pid=a,value=1)
        self.assertEqual(self.ranked()[0]['id'],b)
        self.action('strength',value=0)
        self.assertNotIn('interest',self.ranked()[0]['pick']['available'])

    def test_search_adapters_and_validation(self):
        with patch('serve.online_search',return_value=[]):
            self.post('/api/search',{'q':'KV cache'})
        import explore
        token=self.post('/api/explore',{'sources':['local'],'q':'灵巧操作'}).json['token']
        # Finish the worker before the temporary SQLite library is removed on Windows.
        explore._jobs[token]['futures']['local'].result(timeout=5)
        self.assertTrue(self.client.get('/api/explore/'+token).json['done'])
        self.assertEqual(self.profile()['summary']['搜索'],2)
        for payload in [dict(action='vote',pid=1,value=9),dict(action='pause',paused='true'),
                        dict(action='strength',value=101),dict(action='dwell',pid=-1)]:
            self.assertEqual(self.post('/api/interests',payload).status_code,400)
        with db.database() as conn:
            conn.execute('UPDATE interest_signals SET touched=touched-?',(181*interests.DAY,))
        self.assertEqual(self.profile()['total'],0)

    def test_upgrade_imports_existing_progress_only_once(self):
        with db.database() as conn:
            conn.execute("DELETE FROM settings WHERE key='learn_interests'")
            conn.execute("INSERT INTO reading_progress VALUES(1,3,22)")
        db.init()
        self.assertEqual(self.profile()['summary'],{'历史阅读':1})
        self.action('clear')
        db.init()
        self.assertEqual(self.profile()['total'],0)

    def test_pinned_keyword_aliases_and_survey_order(self):
        keyword='efficient cache reuse'
        db.set_value('interest_keyword_details',json.dumps({
            keyword:{'label':'ECR (Efficient Cache Reuse)','aliases':['ECR','cache reuse']},
        }))
        study,survey,unrelated=db.store([
            item('New Results for ECR','https://example.org/study','2026-12-01','论文'),
            item('Efficient Cache Reuse: A Survey','https://example.org/survey','2026-12-01','论文'),
            item('A Survey of Robot Hands','https://example.org/unrelated','2026-12-01','论文'),
        ])
        self.action('pin',q='ECR (Efficient Cache Reuse)')
        self.action('pin',q='Efficient-Cache Reuse')
        self.action('clear')
        db.init()
        self.assertEqual(self.profile()['keywords'],[keyword])
        self.assertEqual(self.profile()['total'],0)
        self.assertEqual({paper['id'] for paper in self.ranked()[:2]},{study,survey})
        self.action('prefer_surveys',value=True)
        items=self.ranked()
        self.assertEqual(items[0]['id'],survey)
        self.assertIn('综述优先',items[0]['pick']['reasons'])
        self.assertIn('匹配主动关注 · efficient cache reuse',items[0]['pick']['reasons'])
        self.assertNotIn('综述优先',next(p for p in items if p['id']==unrelated)['pick']['reasons'])
        self.action('unpin',q='ECR')
        self.assertEqual(self.profile()['keywords'],[])

class DerivedIndexTest(LibraryTest):
    def test_disk_reuse_and_invalidation(self):
        import similarity
        data=tuple((i,'robot learning','motion policy '+str(i),i==1) for i in range(501))
        first=similarity.scores(data)
        similarity.scores.cache_clear()
        with patch('similarity.features',side_effect=AssertionError('cache not used')):
            self.assertEqual(first,similarity.scores(data))
        similarity.scores.cache_clear()
        (db.DATA/'scores.vectors').write_bytes(b'damaged')
        self.assertEqual(first,similarity.scores(data))
        changed=data[:-1]+((500,'new title','different',True),)
        self.assertNotIn(500,similarity.scores(changed))
