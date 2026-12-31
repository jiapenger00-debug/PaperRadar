from unittest.mock import patch
from aslite import db
from discovery import item
from test_figures import write_pdf
from test_workspace import WorkspaceTest


class KnowledgeTest(WorkspaceTest):
    def test_citations_cache_privacy_and_invalidation(self):
        second,=db.store([item('Second','https://example.org/other','2026-02-02','论文')])
        for pid in [self.pid,second]:
            write_pdf(db.PDF/f'{pid}.pdf',['A preface','Action chunking improves control in this robot experiment.'])
            with db.database() as c:
                c.execute('UPDATE papers SET filename=?,note=? WHERE id=?',(f'{pid}.pdf','personal robot memo',pid))
        url='/api/desk/knowledge'
        with patch('study.ask') as ask:
            r=self.post(url,{'q':'action chunking'}).json
            self.assertEqual([s['page'] for s in r['hits'].values()],[2,2])
            with patch('knowledge.PdfReader',side_effect=AssertionError('cache miss')):
                self.assertFalse(self.post(url,{'q':'personal'}).json['hits'])
                self.assertTrue(self.post(url,{'q':'personal','notes':True}).json['hits'])
            ask.assert_not_called()
            ask.side_effect=lambda src,sections,verify,q: verify({sections[0]:dict(text='测试',source='S1',quote='Action chunking improves')})
            payload={'q':'action chunking','confirm':r['stamp']}
            self.assertTrue(self.post(url,payload).json['answer'])
            self.post(self.path+'/remove-file',{})
            self.assertEqual(self.post(url,payload).status_code,409)
            ask.assert_called_once()
