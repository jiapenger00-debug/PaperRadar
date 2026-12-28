from datetime import date,timedelta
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
        self.post('/api/explore',{'sources':['local'],'q':'灵巧操作'})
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
