import json
from unittest.mock import patch
from aslite import db
from discovery import item
from test_cloud import Docs
from test_workspace import WorkspaceTest


class TopicTest(WorkspaceTest):
    def test_publish_reviewed_only(self):
        self.post('/api/desk/topics',dict(name='Demo',q='Test | tutorial'))
        self.post(self.path,dict(note='safe text\n<!-- private -->\nsecret text'))
        db.set_value('daily_reads',json.dumps(dict(target=dict(type='wiki',token='node',space='123',label='Demo'))))
        brief=self.post('/api/desk/brief',dict(name='Demo')).json
        self.assertIn('safe text',brief['text'])
        self.assertNotIn('secret text',brief['text'])
        docs=Docs()
        with patch('cloud.connect',return_value=docs):
            payload=dict(name='Demo',stamp=brief['stamp'])
            self.assertEqual(self.post('/api/desk/publish',payload).status_code,200)
            self.post(self.path,dict(note='changed',previous_note=db.paper(self.pid)['note']))
            self.assertEqual(self.post('/api/desk/publish',payload).status_code,409)
            self.assertEqual(docs.created,1)

    def test_check_updates(self):
        p=item('Robot policy','https://arxiv.org/abs/2601.12345','2026-01-01','论文',
               authors='Jane Example',arxiv='2601.12345',version=1)
        pid,=db.store([p])
        url='/api/desk/tracking'
        self.post(url,dict(id=pid))
        db.store([item('Follow-up','https://example.com/b','2026-01-02','论文',authors='Jane Example')])
        with patch('discovery.online_search',return_value=[dict(p,version=2)]), \
             patch('search_sources.request',return_value=dict(id=p['arxiv'],githubRepo='https://github.com/example/demo',models=['example/model'])), \
             patch('search_sources.openalex',return_value=[dict(p,venue='Demo 2026')]):
            self.assertFalse(self.post('/api/desk/check/'+str(pid),{}).json['errors'])
        events=self.client.get(url).json[str(pid)]['events']
        self.assertEqual(len(events),5)
        self.assertEqual(self.client.get(url).json[str(pid)]['events'],events)

