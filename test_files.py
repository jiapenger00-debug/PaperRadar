from unittest.mock import patch
from io import BytesIO
from zipfile import ZipFile

from aslite import db
from discovery import item
from test_library import LibraryTest


class FilesTest(LibraryTest):
    def setUp(self):
        super().setUp()
        self.doc=item('Test','https://arxiv.org/abs/2601.12121','2026-01-01','论文',arxiv='2601.12121')
        self.pid,=db.store([self.doc])
        self.path=f'/api/papers/{self.pid}'
        self.backup='/api/preferences/backup'

    def test_existing_invalid(self):
        bad=db.PDF/'2601.12121.pdf'
        bad.write_bytes(b'junk')
        self.assertEqual(self.post(self.path+'/download',{}).status_code,409)
        self.assertFalse(db.paper(self.pid)['filename'])
        self.assertEqual(bad.read_bytes(),b'junk')

    def test_offline_backup_and_path(self):
        with db.database() as c:
            c.execute("UPDATE papers SET filename='doc.pdf',note='ok' WHERE id=?",(self.pid,))
        db.set_value('pdf_dir',str(db.DATA/'new'))
        self.client.get('/api/state')
        self.assertTrue(db.paper(self.pid)['offline'])
        self.assertEqual(self.post(self.backup,{}).status_code,409)
        path=db.PDF/'doc.pdf'
        path.write_bytes(b'pdf')
        self.assertEqual(db.paper(self.pid)['file_path'],str(path))
        self.assertEqual(db.paper(self.pid)['note'],'ok')
        with self.post(self.backup,{}) as r:
            self.assertIn('pdf/doc.pdf',ZipFile(BytesIO(r.data)).namelist())

    @patch('serve.fetch')
    def test_version(self, fetch):
        for v in (1,2):
            db.store([dict(self.doc,version=v)])
            from test_figures import write_pdf
            f=BytesIO()
            write_pdf(f,[str(v)])
            fetch.return_value.__enter__.return_value.iter_content.return_value=[f.getvalue()]
            if v==2:
                self.assertTrue(db.paper(self.pid)['update_pdf'])
            result=self.post(self.path+'/download',dict(upgrade=True))
            self.assertEqual(result.json['pdf_version'],v)
            self.assertTrue(fetch.call_args.args[0].endswith(f'v{v}'))
        with self.post(self.backup,{}) as r:
            self.assertEqual(len(ZipFile(BytesIO(r.data)).namelist()),3)


    def upload(self,raw,**values):
        return self.client.post('/api/desk/import',headers={'X-Radar':'1'},
            data=dict(file=(BytesIO(raw),'example.pdf'),**values))

    def test_lifecycle(self):
        from pypdf import PdfWriter
        f=BytesIO()
        w=PdfWriter()
        w.add_blank_page(100,100)
        w.add_metadata({'/Title':'An example robot manipulation paper'})
        w.write(f)
        raw=f.getvalue()
        self.assertEqual(self.upload(b'junk').status_code,400)
        self.assertEqual(self.upload(raw,stage='preview').json['title'],'An example robot manipulation paper')
        self.post('/api/desk/filing',dict(tree='topic/year',name='{title}'))
        pid=self.upload(raw).json['id']
        self.assertEqual(self.upload(raw).json['id'],pid)
        self.assertEqual(len(list(db.PDF.rglob('*.pdf'))),1)
        self.assertIn('example robot',db.paper(pid)['filename'])
        self.post('/api/desk/assign',dict(ids=[pid],name='robot/lab'))
        self.assertEqual(self.client.get('/api/desk?mode=download').json['total'],1)
        self.assertEqual(self.post('/api/desk/rules',dict(name='lab',mode='download')).json[0]['name'],'lab')
        self.post(f'/api/papers/{pid}/remove-file',{})
        hid=self.client.get('/api/desk/history').json[0]['id']
        self.assertFalse(db.paper(pid)['filename'])
        self.assertEqual(self.post(f'/api/desk/history/{hid}',{}).status_code,200)
        self.assertTrue(db.paper(pid)['filename'])
        self.assertEqual(self.client.get('/desk').status_code,200)

    def test_restore(self):
        from test_figures import write_pdf
        write_pdf(db.PDF/'test.pdf',['abc'])
        with db.database() as c:
            c.execute("UPDATE papers SET filename='test.pdf',note='before' WHERE id=?",(self.pid,))
        def restore(raw):
            return self.client.post('/api/preferences/restore',headers={'X-Radar':'1'},
                data={'file':(BytesIO(raw),'file.zip')})
        with self.post(self.backup,{}) as r:
            raw=r.data
        self.post(self.path,{'note':'after','previous_note':'before'})
        result=restore(raw)
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(result.json['count'],1)
        self.assertEqual(db.paper(self.pid)['note'],'after')
        corrupt=BytesIO()
        with ZipFile(corrupt,'w') as z:
            z.writestr('../danger','bad')
        self.assertEqual(restore(corrupt.getvalue()).status_code,400)
        self.assertEqual(restore(b'bad').status_code,400)

    def test_import_abstract_and_legacy_dedup(self):
        from test_figures import write_pdf
        f=BytesIO()
        write_pdf(f,['Paper heading and model\nAbstract\nA new method for robot control with reliable manipulator actions under noise.\n1 Introduction'])
        raw=f.getvalue()
        self.assertIn('robot control',self.upload(raw,stage='preview').json['summary'])
        (db.PDF/'before.pdf').write_bytes(raw)
        with db.database() as c:
            c.execute("UPDATE papers SET filename='before.pdf' WHERE id=?",(self.pid,))
        self.assertEqual(self.upload(raw).json['id'],self.pid)
        self.assertEqual(len(list(db.PDF.rglob('*.pdf'))),1)
        self.post('/api/desk/tracking',dict(id=self.pid))
        self.assertEqual(self.client.get('/api/desk?mode=follow').json['total'],1)

    def test_detach_requires_offline_and_verify_backup_digest(self):
        from test_figures import write_pdf
        source=BytesIO()
        write_pdf(source,['article content'])
        pid=self.upload(source.getvalue()).json['id']
        detach=f'/api/desk/detach/{pid}'
        self.assertEqual(self.post(detach,{}).status_code,409)
        path=db.pdf_path(db.paper(pid))
        path.write_bytes(b'changed')
        self.assertEqual(self.post(self.backup,{}).status_code,409)
        with patch('library.db.pdf_path',return_value=db.PDF/'absent.pdf'):
            self.assertEqual(self.post(detach,{}).status_code,200)
        self.assertFalse(db.paper(pid)['filename'])
        self.assertTrue(path.exists())
