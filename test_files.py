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
            fetch.return_value.__enter__.return_value.iter_content.return_value=[b'%PDF-test'+bytes([v])+b'%%EOF']
            if v==2:
                self.assertTrue(db.paper(self.pid)['update_pdf'])
            result=self.post(self.path+'/download',dict(upgrade=True))
            self.assertEqual(result.json['pdf_version'],v)
            self.assertTrue(fetch.call_args.args[0].endswith(f'v{v}'))
        with self.post(self.backup,{}) as r:
            self.assertEqual(len(ZipFile(BytesIO(r.data)).namelist()),3)

