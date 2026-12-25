from aslite import db
import base64
import io
from zipfile import ZipFile
from PIL import Image
from unittest.mock import patch
import study
from discovery import item
from test_library import LibraryTest


class WorkspaceTest(LibraryTest):
    def setUp(self):
        super().setUp()
        self.pid, = db.store([item('Test', 'https://example.com', '2026-01-01', '论文')])
        self.path = f'/api/papers/{self.pid}'


class EditorTest(WorkspaceTest):
    def test_question_requires_current_evidence_and_private_opt_in(self):
        self.post(self.path,{'note':'private gripper experiment'})
        req = {'ids':[self.pid], 'question':'gripper'}
        with patch('study.ask') as mock:
            self.assertEqual(self.post('/api/ask',req).json['hits'],{})
            req.update(personal=True)
            evidence = self.post('/api/ask',req).json
            self.assertIn('private',evidence['hits']['S1']['text'])
            self.post(self.path,{'note':'changed gripper experiment'})
            req.update(confirm=evidence['stamp'])
            self.assertEqual(self.post('/api/ask',req).status_code,409)
            mock.assert_not_called()

    def test_study_citations_cache_and_fallback(self):
        pid, = db.store([item('Grounding','https://test.org','2026-01-01','论文',
                              summary='The robot folds laundry in a new room.')])
        path = f'/api/papers/{pid}'
        self.post(path, {'note':'private text'})
        data = {'研究背景': {'quote':'The robot folds laundry','source':'abstract','text':'折衣服'},
                '核心创新': {'quote':'The robot folds laundry','source':99,'text':'伪造'}}
        db.set_value('translation','{"provider":"minimax","fallback":true}')
        with patch('translation.credential', return_value='mock'), patch('translation.completion',
                side_effect=[ValueError('retry'),data]) as mock:
            body = self.post(path+'/study',{}).json['content']
            self.assertIn('折衣服',body)
            self.assertNotIn('伪造',body)
            self.assertNotIn('private text',str(mock.call_args))
            self.assertEqual(mock.call_args.args[0],'deepseek')
            self.assertEqual(self.client.get(path+'/study').json['content'],body)
            self.assertEqual(mock.call_count,2)
            rows = self.post('/api/compare',{'ids':[self.pid,pid]}).json['items']
            self.assertIn('折衣服',rows[1]['fields']['研究背景'])
            self.assertEqual(rows[0]['fields']['研究背景'],'尚未精读')
            self.assertEqual(self.post('/api/compare',{'ids':[pid]*2}).status_code,400)
            self.assertEqual(self.client.get(path+'/highlights?include_note=1').json['note'],'private text')
        with self.assertRaises(ValueError):
            study.verify(data,{'abstract':'unrelated'},study.SECTIONS)

    def test_images_and_portable_archive(self):
        path = self.path+'/images'
        self.assertEqual(self.post(path, {'data':'YWJj'}).status_code, 400)
        buf = io.BytesIO()
        Image.new('RGB',(80,100),'red').save(buf,format='PNG')
        url = self.post(path, {'data':base64.b64encode(buf.getvalue()).decode()}).json['url']
        with self.client.get(url) as response:
            self.assertTrue(response.data.startswith(b'\x89PNG'))
        self.assertEqual(self.client.get(path+'/other.png').status_code,404)
        self.post(self.path, {'note':f'![figure]({url})'})
        with ZipFile(io.BytesIO(self.client.get(self.path+'/highlights.md?zip=1').data)) as z:
            name = 'images/' + url.split('/')[-1]
            self.assertIn(name,z.namelist())
            self.assertIn(name.encode(),z.read('notes.md'))

    def test_versions_template_and_conflict(self):
        self.assertEqual(self.client.get('/write/1').status_code, 200)
        self.post(self.path+'/template', {'template': '## {标题}'})
        self.assertEqual(self.client.get(self.path+'/template').json['template'], '## {标题}')
        for i in range(32):
            self.post(self.path, {'note': '**Notes** ' + str(i)})
        self.assertEqual(self.post(self.path, {'note':'bad','previous_note':'old'}).status_code, 409)
        history = self.client.get(self.path+'/history').json
        self.assertEqual(len(history), 30)
        self.assertEqual(history[0]['content'], '**Notes** 30')
        self.assertIn(b'**Notes** 31', self.client.get(self.path+'/highlights.md').data)
