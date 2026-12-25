from unittest.mock import patch

from aslite import db
import deep_read
import study
from test_figures import write_pdf
from test_workspace import WorkspaceTest


def reply(provider, model, key, system, payload):
    source = next(iter(payload['sources']))
    quote = payload['sources'][source].strip()[:70]
    return {'模型与方法': dict(source=source, quote=quote, text='方法概述'),
            '实验结果': dict(source='fake',quote='made up',text='错误内容')}


class FullReadTest(WorkspaceTest):
    def setUp(self):
        super().setUp()
        with db.database() as conn:
            conn.execute("UPDATE papers SET filename='doc.pdf' WHERE id=?",(self.pid,))
        self.pdf = db.PDF/'doc.pdf'

    def test_lossless_chapters_and_long_lines(self):
        pages = ['1 Introduction\n' + 'a'*40000, '2 Experiments\n'+'b'*82,'3 Results\nEnd']
        parts = list(deep_read.chapters(pages))
        self.assertGreaterEqual(len(parts),3)
        self.assertEqual(''.join(''.join(s.values()) for _,s in parts), ''.join(pages))
        self.assertTrue(all(sum(map(len,s.values()))<=20000 for _,s in parts))

    def test_full_read_cache_citations_and_figures(self):
        write_pdf(self.pdf,['1 Introduction\n'+'Robots are trained to fold clothing.\n'*40,
                            '2 Methods\nFigure 2: Model architecture.'])
        self.post(self.path,dict(note='private local experiment'))
        with patch('translation.credential',return_value='mock'),patch('translation.completion',side_effect=reply) as mock:
            response = self.post(self.path+'/study',dict(full=True))
            self.assertEqual(response.status_code,200)
            body = response.json['content']
            self.assertIn('全文 · 2/2 页',body)
            self.assertIn('图 2',body)
            self.assertIn('/images/',body)
            self.assertNotIn('错误内容',body)
            self.assertEqual(mock.call_count,3)
            self.assertNotIn('private local experiment',str(mock.call_args_list))
            self.post(self.path+'/study',dict(full=True))
            self.assertEqual(mock.call_count,3)
        p = db.paper(self.pid)
        with patch('study.notes') as private:
            self.assertNotIn('个人笔记',study.report(p,study.cached(p),personal=False))
            private.assert_not_called()

    def test_empty_pdf_stops_before_charging(self):
        write_pdf(self.pdf,[''])
        with patch('study.ask') as ask:
            self.assertEqual(self.post(self.path+'/study',dict(full=True)).status_code,400)
            ask.assert_not_called()
