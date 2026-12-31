from datetime import date, datetime
from unittest.mock import patch

from aslite import db
import cloud
import daily
from discovery import item
from test_cloud import Docs
from test_figures import write_pdf
from test_library import LibraryTest

TARGET = dict(type='wiki',space='123',token='parent',label='知识库 / 每日论文推送 / 每日论文学习')


def evidence(provider, model, key, system, payload):
    source = next(iter(payload['sources']))
    return {s:dict(text='测试解读',quote=payload['sources'][source][:32],source=source) for s in payload['sections']}


class DailyTest(LibraryTest):
    def setUp(self):
        super().setUp()
        self.today = date.today().isoformat()
        self.pid, = db.store([item('Robotic control','https://test.org/main',self.today,'论文',arxiv='1234.5678')])
        source = db.DATA/'test-source.pdf'
        write_pdf(source,['Figure 1: Model architecture and vision encoder.'])
        # Simulate the HTTP body. An unregistered same-name file must never become AI input.
        network = patch('serve.fetch')
        network.start().return_value.__enter__.return_value.iter_content.return_value=[source.read_bytes()]
        self.addCleanup(network.stop)
        self.docs = Docs()
        def immediate(jobs,automatic=None):
            daily.worker(self.client.application,jobs,automatic)
        for name,value in [('cloud.connect',lambda:self.docs),('cloud.credentials',lambda:('demo','demo')),
                           ('translation.completion',evidence),('translation.credential',lambda p:'demo'),
                           ('daily.launch',immediate)]:
            mock = patch(name,value)
            mock.start()
            self.addCleanup(mock.stop)

    def plan(self,**changes):
        data = dict(daily.DEFAULT)
        data.update(changes)
        return self.post('/api/daily',data)

    def tick(self,hour):
        with self.client.application.app_context():
            return daily.due(datetime.now().replace(hour=hour,minute=30))

    def test_defaults_and_validation(self):
        self.assertFalse(self.tick(23))
        self.assertFalse(daily.history())
        for bad in [dict(count=True),dict(count=4),dict(time='24:00'),dict(enabled=True,mode='auto'),
                    dict(target={'label':'x','type':'wiki','space':''})]:
            self.assertEqual(self.plan(**bad).status_code,400)
        with patch('translation.credential',return_value=''):
            self.assertEqual(self.plan(enabled=True).status_code,400)

    def test_review_changes_and_no_duplicates(self):
        self.plan(enabled=True,mode='auto',target=TARGET)
        self.assertEqual(self.post('/api/daily/run',{}).status_code,202)
        self.assertEqual(daily.history()[0]['status'],'draft')
        self.assertFalse(self.tick(23))
        self.assertEqual(self.docs.created,0)
        self.assertEqual(self.post('/api/daily/run',{}).status_code,409)
        pid = self.pid
        current = db.paper(pid)
        self.assertIn('测试解读',current['note'])
        self.assertNotIn('我的高亮',current['note'])
        key = f'/api/daily/{pid}/publish'
        body = dict(stamp=cloud.info(current)['stamp'],target=TARGET,documentTitle=self.today)
        self.post(f'/api/papers/{pid}',dict(note='Revised\n\n<!-- private -->\nPersonal'))
        self.assertEqual(self.post(key,body).status_code,409)
        body.update(stamp=cloud.info(db.paper(pid))['stamp'])
        self.assertEqual(self.post(key,dict(body,target=None)).status_code,409)
        self.assertEqual(self.post(key,body).status_code,200)
        self.assertNotIn('Personal',str(self.docs.blocks))
        self.assertIn('Revised',str(self.docs.blocks))
        self.assertEqual(self.post(key,body).status_code,409)

    def test_schedule_and_auto_publish_once(self):
        self.plan(enabled=True,mode='auto',target=TARGET)
        self.assertFalse(self.tick(7))
        with patch('sync.status',return_value={'running':True}):
            self.assertFalse(self.tick(8))
        self.assertTrue(self.tick(8))
        self.assertFalse(self.tick(9))
        self.assertEqual(self.docs.created,1)
        self.assertEqual(len(self.docs.images),1)
        self.assertEqual(self.docs.title,self.today)
        self.assertEqual(cloud.binding(self.pid)['target']['token'],'parent')
        self.assertEqual(daily.history()[0]['status'],'published')

    def test_review_when_evidence_is_thin(self):
        self.plan(enabled=True,mode='auto',target=TARGET)
        from test_deep_read import reply
        with patch('translation.completion',reply):
            self.tick(9)
        self.assertEqual(daily.history()[0]['status'],'draft')
        self.assertFalse(self.docs.created)

    def test_partial_cloud_write_never_creates_a_second_document(self):
        self.plan(enabled=True,mode='auto',target=TARGET)
        with patch.object(self.docs,'add_children',side_effect=cloud.FeishuError(503,'offline')):
            self.tick(9)
        self.assertEqual(daily.history()[0]['status'],'partial')
        self.assertTrue(db.paper(self.pid)['note'])
        self.assertFalse(self.tick(10))
        self.assertEqual(self.docs.created,1)

    def test_name_collision_preserves_draft(self):
        self.plan(enabled=True,mode='auto',target=TARGET)
        with patch.object(self.docs,'list_wiki_nodes',return_value=[dict(title=self.today)]):
            self.tick(9)
        self.assertEqual(daily.history()[0]['status'],'draft')
        self.assertFalse(self.docs.created)
        self.assertIn('同名',daily.history()[0]['message'])

    def test_interruption_and_retry(self):
        with patch('daily.launch'):
            self.post('/api/daily/run',{})
        daily.recover()
        self.assertEqual(daily.history()[0]['status'],'failed')
        url = f'/api/daily/{self.pid}/retry'
        self.assertEqual(self.post(url,{}).status_code,202)
        self.assertEqual(daily.history()[0]['status'],'draft')
        self.assertEqual(self.post(url,{}).status_code,409)
        daily.mark(self.pid,'publishing')
        daily.recover()
        self.assertEqual(daily.history()[0]['status'],'draft')
        self.assertFalse(self.docs.created)

    def test_concurrent_note_edit_is_untouched(self):
        def edit(*args):
            with db.database() as conn:
                conn.execute("UPDATE papers SET note='my note' WHERE id=?",(self.pid,))
            return evidence(*args)
        self.plan(enabled=True,mode='auto',target=TARGET)
        with patch('translation.completion',edit):
            self.tick(9)
        self.assertEqual(db.paper(self.pid)['note'],'my note')
        self.assertEqual(daily.history()[0]['status'],'failed')
        self.assertFalse(self.docs.created)

    def test_multiple_slots_and_filters(self):
        pids = db.store([item('Paper '+str(n),f'https://test.org/{n}',self.today,'论文',
                               arxiv=f'1234.100{n}') for n in range(5)])
        with db.database() as conn:
            conn.execute("UPDATE papers SET note='existing' WHERE id=?",(pids[0],))
            conn.execute("UPDATE papers SET read=1 WHERE id=?",(pids[1],))
        cloud.remember(pids[2],dict(url='mock'))
        self.assertEqual({p['id'] for p in daily.candidates()},{self.pid,*pids[3:]})
        self.plan(count=3)
        with patch('daily.launch'):
            self.assertEqual(self.post('/api/daily/run',dict(ids=[self.pid,self.pid])).status_code,409)
            self.assertEqual(self.post('/api/daily/run',{}).status_code,202)
        self.assertEqual([job['title'] for job in daily.history()],
                         [self.today+' · 0'+str(i) for i in range(1,4)])
