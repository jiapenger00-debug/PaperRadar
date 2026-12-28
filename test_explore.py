import time
from unittest.mock import patch, Mock
import requests

from aslite import db
from discovery import item
import explore
import search_sources as sources
from test_library import LibraryTest


class ExploreTest(LibraryTest):
    def query(self,q,names):
        start=self.post('/api/explore',{'q':q,'sources':names}).json
        path='/api/explore/'+start['token']
        for _ in range(120):
            result=self.client.get(path).json
            if result['done']:
                return path,result
            time.sleep(.02)
        self.fail('provider did not finish')

    def test_sources_and_expansion(self):
        self.assertEqual(sources.expand('灵巧操作'),'dexterous manipulation')
        self.assertEqual(sources.expand('KV 缓存'),'KV cache')
        self.assertEqual(sources.expand('https://arxiv.org/pdf/2406.09246v2.pdf'),'2406.09246')
        self.assertEqual(sources.expand('https://doi.org/10.5555/123'),'10.5555/123')
        for bad in ['javascript:alert(1)','file:///x','//host','https://bad.com\\@host','https://x:z/','https://user:pass@example.org']:
            self.assertFalse(sources.url(bad))
        for bad in [{},{'q':'x','sources':['invented']},{'q':False},[],{'q':'x','sources':[]}]:
            self.assertEqual(self.post('/api/explore',bad).status_code,400)

    def test_cross_source_dedup_and_save(self):
        title='A Test Article About Learning New Robot Tasks'
        repo='https://github.com/Org/repo'
        home='https://research.example.org/robot'
        def response(endpoint,**kwargs):
            if 'huggingface' in endpoint:
                return [{'paper':dict(id='2406.09246',title=title,githubRepo=repo,projectPage=home)}]
            if 'openalex' in endpoint:
                return dict(results=[dict(title=title,doi='https://doi.org/10.5555/123',
                                         cited_by_count=25,abstract_inverted_index={'world':[1],'Hello':[0]})])
            if 'crossref' in endpoint:
                return dict(message=dict(items=[dict(title=['Alternate'],DOI='10.5555/123')]))
            if 'github' in endpoint:
                return dict(items=[dict(full_name='org/repo',homepage=home,stargazers_count=51,
                                        created_at='2026-01-02')])
            raise requests.Timeout()
        with patch('search_sources.request',response),patch('search_sources.fetch',side_effect=requests.Timeout):
            path,r=self.query('robot',['hf','openalex','crossref','github','web'])
        self.assertEqual(r['status']['web'],'连接超时')
        self.assertEqual(len(r['items']),3)
        paper,=[p for p in r['items'] if p['type']=='paper']
        self.assertEqual(len(paper['via']),3)
        self.assertEqual(paper['summary'],'Hello world')
        self.assertEqual(paper['cites'],25)
        self.assertFalse(db.papers())
        self.assertEqual(self.post(path+'/save',{'key':'xxx','pdf':'file:///fake'}).status_code,404)
        for p in r['items']:
            pid=self.post(path+'/save',{'key':p['key']}).json['pid']
            self.assertTrue(db.paper(pid)['saved'])
            self.assertEqual(self.post(path+'/save',{'key':p['key']}).json['pid'],pid)
        self.assertEqual(len(db.papers()),3)
        self.assertNotIn('items',self.client.get(path+'?version=5').json)

    def test_local_report_and_private_notes(self):
        report=item('π₁: Action-native','https://example.org/pi1','','技术报告')
        report['links']['https://example.org/pi1']='研究动态'
        pid,=db.store([report])
        self.post('/api/papers/'+str(pid),dict(note='PrivateMemos'))
        _,r=self.query('pi1',['local'])
        self.assertEqual({p['type'] for p in r['items']},{'paper','page'})
        self.assertNotIn('PrivateMemos',str(r))
        _,r=self.query('PrivateMemos',['local'])
        self.assertFalse(r['items'])

    def test_distinct_arxiv_and_noise(self):
        papers=[item('Long repeated title for a pair of different articles','https://example.org/'+s,
                     '','论文',arxiv=s) for s in ('2601.12345','2601.12346')]
        self.assertEqual(len(explore.merge_results('pair',{'arxiv':papers})),2)
        rss=b'<rss version="2.0"><channel><item><title>random</title><link>https://noise.example/</link></item><item><title>OpenVLA announcement</title><link>https://robot.example/</link></item></channel></rss>'
        with patch('search_sources.fetch',return_value=Mock(content=rss)):
            self.assertEqual(len(list(sources.web('OpenVLA'))),1)
