"""Offline integration against a structured, mutable Feishu document double."""
from copy import deepcopy
from unittest.mock import patch

import cloud
from io import BytesIO
from PIL import Image
from reading import store_image
from test_workspace import WorkspaceTest


class Docs:
    create_table = cloud.Client.create_table

    def __init__(self):
        self.children = []
        self.blocks = {}
        self.serial = 0
        self.rev = 1
        self.created = 0
        self.calls = []
        self.images = {}

    def upload(self, doc, block, file):
        self.images[block] = file.read_bytes()
        self.blocks[block]['image'] = {'token':block}

    def download(self, token):
        return self.images[token]

    def _get_block(self, doc, key):
        return {'data':{'block':self.blocks[key]}}

    def _batch_update(self, doc, changes):
        for change in changes:
            self.blocks[change['block_id']]['text'] = change['update_text_elements']

    def call(self,method,path,**options):
        self.calls.append((method,path,options))
        if path.endswith('/tables'):
            return {'table_id':'tblDemo'}
        if path.endswith('/search'):
            return {'items':[]}
        return {'record':{'record_id':'recDemo'}}

    def list_wiki_spaces(self):
        return [dict(name='Robotics', space_id='123')]

    def list_wiki_nodes(self, space, parent):
        return []

    def list_folder_children(self, folder):
        return [dict(name='VLM',token='t1',type='folder')]

    def create(self, title, target):
        self.title = title
        self.created += 1
        return 'doc','https://feishu.cn/docx/doc'

    def add_children(self, doc, children, parent_id=None, index=-1):
        created = []
        if index == -1:
            index = len(self.children)
        for i, child in enumerate(children):
            self.serial += 1
            key = str(self.serial)
            self.blocks[key] = dict(child,block_id=key,parent_id=doc)
            if child['block_type']==31:
                settings = child['table']['property']
                cells = []
                for j in range(settings['row_size']*settings['column_size']):
                    cid=f'{key}-cell{j}'
                    cells.append(cid)
                    self.blocks[cid]=dict(block_id=cid,block_type=32,parent_id=key,children=[cid+'t'])
                    self.blocks[cid+'t']=dict(block_id=cid+'t',block_type=2,parent_id=cid,text={})
                self.blocks[key]['table']['cells']=cells
                self.blocks[key]['children']=cells
            self.children.insert(index+i,key)
            created.append(self.blocks[key])
        self.rev += 1
        return created

    def read_blocks(self, doc):
        return deepcopy([dict(block_type=1,block_id=doc,parent_id='',children=self.children)] +
                        list(self.blocks.values()))

    def revision(self, doc):
        return self.rev

    def delete_range(self, doc, start, end, revision):
        if revision != self.rev:
            raise cloud.FeishuError(409,'revision changed')
        del self.children[start:end]
        self.rev += 1


class ConfigTest(WorkspaceTest):
    def test_config_local_only(self):
        with patch.object(cloud.db,'ROOT',cloud.db.DATA),patch.dict(cloud.os.environ,clear=True):
            env = cloud.db.DATA / '.env'
            env.write_text('EXISTING=x\n')
            url = '/api/feishu/config'
            self.assertEqual(self.post(url,dict(app='a',secret='abc\nEVIL=x')).status_code,400)
            self.assertEqual(self.post(url,dict(app='a',secret='key')).json,{'ok':True})
            self.assertEqual(cloud.credentials(),('a','key'))
            self.assertIn('EXISTING=x',env.read_text())


class PublishTest(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.docs = Docs()
        for name,value in [('credentials',('demo','secret')),('connect',self.docs)]:
            mock = patch.object(cloud,name,return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        self.data = dict(type='wiki',space='123',token='')
        self.note('## Method\n\nAction chunking\n\n<!-- private -->\nsecret')

    def note(self, body):
        self.post(self.path,dict(note=body))
        self.data['stamp'] = self.client.get(self.path+'/cloud').json['stamp']

    def publish(self):
        return self.post(self.path+'/publish',self.data)

    def test_custom_title_does_not_overwrite(self):
        today = self.client.get(self.path+'/cloud').json['today']
        self.data.update(documentTitle=today)
        with patch.object(self.docs,'list_wiki_nodes',return_value=[dict(title=today)]):
            self.assertEqual(self.publish().status_code,409)
        self.assertEqual(self.docs.created,0)
        self.assertEqual(self.publish().status_code,200)
        self.assertEqual(self.docs.title,today)

    def test_folder_conflict_and_invalid_title(self):
        self.data.update(type='folder',token='t',documentTitle='VLM')
        self.assertEqual(self.publish().status_code,409)
        self.data.update(documentTitle='x\nx')
        self.assertEqual(self.publish().status_code,400)
        self.assertEqual(self.docs.created,0)

    def test_private_content_and_duplicate_protection(self):
        dirs = self.post('/api/feishu/targets',dict(type='folder')).json
        self.assertEqual(dirs['items'][0]['name'],'VLM')
        result = self.publish()
        self.assertEqual(result.status_code,200)
        self.assertIn('Action chunking',str(self.docs.blocks))
        self.assertNotIn('secret',str(self.docs.blocks))
        self.assertNotIn('secret',str(result.json))
        self.assertEqual(self.publish().status_code,409)
        self.assertEqual(self.docs.created,1)

    def test_incremental_and_conflict(self):
        self.publish()
        docs = self.docs
        url = self.path+'/reconcile'
        docs.add_children('doc',[cloud.item_to_child(dict(kind='text',text='outside'))])
        before = docs.children.copy()
        self.note('## Method\n\nUpdated\n\n<!-- private -->\nsecret')
        review = self.post(url,dict(action='review')).json
        self.assertNotIn('outside',review['remote'])
        self.assertFalse(review['remoteChanged'])
        result = self.post(url,dict(action='push',stamp=review['stamp']))
        self.assertEqual(result.status_code,200)
        self.assertEqual(docs.children[:3],before[:3])
        self.assertEqual(docs.children[-2:],before[-2:])
        self.assertNotEqual(docs.children[3],before[3])
        docs.blocks[docs.children[3]]['text']['elements'][0]['text_run']['content']='Cloud'
        docs.rev += 1
        self.note('Local\n<!-- private -->\nsecret')
        review = self.post(url,dict(action='review')).json
        self.assertTrue(review['remoteChanged'] and review['localChanged'])
        self.assertEqual(self.post(url,dict(action='push',stamp=review['stamp'])).status_code,409)
        self.post(url,dict(action='merge',content='Cloud + Local',stamp=review['stamp']))
        self.assertEqual(cloud.db.paper(self.pid)['note'],'Cloud + Local\n\n<!-- private -->\nsecret')
        self.assertEqual(self.post(url,dict(action='merge',content='obsolete',stamp=review['stamp'])).status_code,409)
        imported = self.post(self.path+'/import',dict(url='https://feishu.cn/docx/doc')).json
        self.assertIn('outside',imported['text'])

    def test_concurrent_changes_stop_deletion(self):
        self.publish()
        self.note('Modified')
        url = self.path+'/reconcile'
        review = self.post(url,dict(action='review')).json
        docs = self.docs
        prior = docs.children.copy()
        original = docs.add_children
        def concurrent(*args,**kwargs):
            result = original(*args,**kwargs)
            docs.blocks[prior[3]]['text']['elements'][0]['text_run']['content']='Manual edit'
            return result
        with patch.object(docs,'add_children',side_effect=concurrent):
            self.assertEqual(self.post(url,dict(action='push',stamp=review['stamp'])).status_code,409)
        self.assertTrue(set(prior).issubset(docs.children))

    def test_index_upsert(self):
        self.publish()
        api = self.path+'/index'
        data = self.client.get(api).json
        data.update(create=True,url='https://example.feishu.cn/base/demo')
        result = self.post(api,data).json
        self.assertFalse(result['updated'])
        self.assertNotIn('Action chunking',str(self.docs.calls))
        self.assertNotIn('secret',str(self.docs.calls))
        self.assertEqual(len(self.docs.calls[0][2]['json']['table']['fields']),7)
        data.update(create=False,url=result['url'])
        self.assertTrue(self.post(api,data).json['updated'])
        self.assertEqual(self.docs.calls[-1][0],'PUT')
        self.assertTrue(self.docs.calls[-1][1].endswith('/recDemo'))
        data.update(url='https://example.org/base/demo?table=tblDemo')
        self.assertEqual(self.post(api,data).status_code,400)

    def test_table_image_math_roundtrip(self):
        img = BytesIO()
        Image.new('RGB',(40,60),'blue').save(img,format='PNG')
        url = store_image(self.pid,img.getvalue())
        self.note(f'# Experiment\n\n|Model|Score|\n|---|---|\n|VLA|85|\n\n![Chart]({url})\n\n$x_i$')
        self.assertEqual(self.publish().status_code,200)
        result = self.post(self.path+'/reconcile',dict(action='review')).json
        self.assertIn('| Model | Score |\n| --- | --- |\n| VLA | 85 |',result['remote'])
        self.assertIn(url,result['remote'])
        self.assertIn('x_i',result['remote'])
        self.assertFalse(result['remoteChanged'])

    def test_reject_arbitrary_files_and_stale_preview(self):
        self.post(self.path,dict(note='changed'))
        self.assertEqual(self.publish().status_code,409)
        for ref in ['../../.env','https://example.org/a.png','/api/papers/2/images/file','file:///a']:
            self.note('![unsafe]('+ref+')')
            self.assertEqual(self.publish().status_code,400)
        self.assertEqual(self.docs.created,0)
