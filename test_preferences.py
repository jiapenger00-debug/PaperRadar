from io import BytesIO
from zipfile import ZipFile
from unittest.mock import patch
import json
import sqlite3

from aslite import db
from aslite.net import proxy_url
import cloud
import vault
from test_cloud import Docs
from test_workspace import WorkspaceTest


class PreferencesTest(WorkspaceTest):
    def test_missing_credentials_guide_does_not_enqueue(self):
        with patch('translation.credential',return_value=''):
            for path,body in [(self.path+'/translation',{'passage':'robot manipulation'}),
                              ('/api/daily/run',{})]:
                res=self.post(path,body)
                self.assertEqual(res.status_code,400)
                self.assertEqual(res.json['setup'],'ai')
        self.assertFalse(self.client.get('/api/daily').json['jobs'])

    def test_welcome_is_skippable_and_existing_libraries_are_exempt(self):
        url = '/api/preferences'
        config = self.client.get(url).json
        self.assertTrue(config['welcome'])
        self.assertTrue(self.post(url,dict(finish=True)).json['ok'])
        db.init()
        self.assertFalse(self.client.get(url).json['welcome'])
        with db.database() as conn:
            conn.execute("DELETE FROM settings WHERE key='welcome'")
        db.init()
        self.assertEqual(db.setting('welcome'),'done')

    def test_network_and_folder_preferences(self):
        url = '/api/preferences'
        config = self.client.get(url).json
        p = dict(auto=False,topics=config['topics'][:1],focus=config['orgs'][:1],folder=str(db.DATA/'下载'),
                 proxy='http://127.0.0.1:7982')
        for bad in [dict(proxy='http://u:pass@localhost:88'),dict(folder='relative'),dict(topics=[])]:
            self.assertEqual(self.post(url,dict(p,**bad)).status_code,400)
        self.assertEqual(self.post(url,p).status_code,200)
        self.assertTrue(db.download_folder().is_dir())
        self.assertEqual(self.client.get(url).json['selected'],p['topics'])
        with patch.dict('os.environ',{},clear=True), patch('preferences.requests.get') as get:
            response=get.return_value.__enter__.return_value
            response.status_code=200
            response.url='https://arxiv.org/robots.txt'
            self.assertEqual(self.post(url+'/network',p).status_code,200)
            self.assertEqual(proxy_url(),p['proxy'])
            self.assertEqual(get.call_args.kwargs['proxies']['https'],p['proxy'])

    def test_pdf_location_and_private_backup(self):
        directory=db.DATA/'elsewhere'
        directory.mkdir()
        (directory/'doc.pdf').write_bytes(b'%PDF-test')
        (db.DATA/'.env').write_text('private')
        with db.database() as conn:
            conn.execute("UPDATE papers SET filename='doc.pdf',pdf_dir=?,note='draft' WHERE id=?",
                         (str(directory),self.pid))
        self.assertEqual(db.pdf_path(db.paper(self.pid)),directory/'doc.pdf')
        db.set_value('daily_reads',json.dumps({'enabled':True}))
        with self.client.get(self.path+'/pdf') as response:
            self.assertEqual(response.data,b'%PDF-test')
        with self.post('/api/preferences/backup',{}) as result:
            with ZipFile(BytesIO(result.data)) as archive:
                self.assertEqual(set(archive.namelist()),{'library.sqlite3','pdf/doc.pdf'})
                archive.extract('library.sqlite3',db.DATA/'restore')
        conn=sqlite3.connect(db.DATA/'restore/library.sqlite3')
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute('SELECT note,pdf_dir FROM papers').fetchone(),('draft',''))
        self.assertFalse(json.loads(conn.execute("SELECT value FROM settings WHERE key='daily_reads'").fetchone()[0])['enabled'])
        self.assertTrue(json.loads(db.setting('daily_reads'))['enabled'])

    def test_feishu_preview_does_not_create_a_document(self):
        docs=Docs()
        with patch('cloud.Client',return_value=docs):
            response=self.post('/api/feishu/test',dict(app='abc',secret='mock'))
            self.assertEqual(response.json,dict(ok=True,spaces=1))
            self.assertEqual(docs.created,0)
        memory = {}
        with patch.object(vault,'win32cred',True), patch.object(vault,'write',memory.__setitem__), \
                patch.object(vault,'read',lambda k: memory.get(k,'')), patch.object(db,'ROOT',db.DATA), \
                patch.dict('os.environ',{},clear=True):
            self.post('/api/feishu/config',dict(app='abc',secret='mock',remember=True))
            self.assertEqual(cloud.credentials(),('abc','mock'))
            self.assertTrue(self.client.get('/api/daily').json['managed'])
            self.post('/api/feishu/config',dict(removeSaved=True))
            self.assertFalse(vault.read('feishu'))
