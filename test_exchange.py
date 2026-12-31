from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from aslite import db
from test_workspace import WorkspaceTest


class ExchangeTest(WorkspaceTest):
    def test_roundtrip_and_zotero(self):
        def upload(ext,text):
            return self.client.post('/api/desk/bibliography',headers={'X-Radar':'1'},
                data={'file':(BytesIO(text.encode()),'file.'+ext)})
        self.assertEqual(upload('bib','@article{demo,title={中文测试},author={Jane Smith and Tim Doe},doi={10.1234/demo},year=2026}').json['count'],1)
        p=next(p for p in db.papers() if p.get('doi'))
        for kind in ['bib','ris']:
            s=self.post('/api/desk/export',dict(ids=[p['id']],kind=kind)).json['text']
            self.assertIn('中文测试',s)
            self.assertEqual(upload(kind,s).json['count'],1)
        self.assertEqual(len(db.papers()),2)
        with patch('exchange.requests.Session.get') as get:
            get.return_value.status_code=200
            get.return_value.json.return_value=[dict(data=dict(title='Book',itemType='book',creators=[]))]
            self.assertEqual(self.post('/api/desk/zotero',{}).json['count'],1)
            self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.assertEqual(len(db.papers()),3)

    def test_private_zip(self):
        self.post(self.path,{'note':'memo'})
        with self.post('/api/desk/export',dict(ids=[self.pid],kind='zip')) as r:
            z=ZipFile(BytesIO(r.data))
            self.assertIn(b'memo',z.read(f'{self.pid}-Test/notes.md'))
            self.assertIn('references.bib',z.namelist())

