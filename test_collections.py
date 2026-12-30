from unittest.mock import patch

from aslite import db
import classics
from test_library import LibraryTest


class Collections(LibraryTest):
    def test_survey_companion_parses_html_titles_and_links(self):
        repo = 'chonghanqin/Awesome-Agentic-Robots'
        self.assertIn(repo, classics.CATALOGS)
        text = """<a href="https://arxiv.org/abs/2603.10000"><img src="badge"></a>
<tr><td>26/03</td><td><a href="https://arxiv.org/abs/2603.10000v2">Agent &amp; Robot</a></td><td><a href="https://github.com/test/agent">code</a></td></tr>"""
        p, = classics.parse(repo, text)
        self.assertEqual(p['title'], 'Agent & Robot')
        self.assertEqual(p['links']['https://github.com/test/agent'], '代码')
        self.assertFalse(p['shortnames'])

    def test_robot_entries_only_and_no_ambiguous_links(self):
        repo = 'NJUAgent/Awesome-Embodied-Agents'
        self.assertIn(repo, classics.CATALOGS)
        text = """| **[Robot Tools](https://arxiv.org/abs/2601.12345)** | 2026 | Manipulation | — |
| **[Card Playing](https://arxiv.org/abs/2601.12000)** | 2026 | Board Game | — |
| **[Two Robots](https://arxiv.org/abs/2601.12346)** | https://arxiv.org/abs/2601.12347 | Robot Control | https://github.com/company/one |"""
        papers = list(classics.parse(repo, text))
        self.assertEqual([p['arxiv'] for p in papers], ['2601.12345','2601.12346','2601.12347'])
        self.assertEqual(papers[0]['title'], 'Robot Tools')
        self.assertTrue(all(len(p['links']) == 1 for p in papers))

    def test_large_list_is_bounded_with_priority_to_newest_ids(self):
        repo = 'YanjieZe/awesome-agentic-robotics'
        self.assertIn(repo, classics.CATALOGS)
        text = '\n'.join(f'- [arXiv 2026.02.01](https://arxiv.org/abs/2602.{i:05d}), Robot {i}, '
                         '[website](https://site.example)' for i in range(1, 141))
        rows = list(classics.parse(repo, text))
        self.assertEqual(len(rows), 120)
        self.assertEqual(rows[0]['title'], 'Robot 140')
        self.assertEqual(rows[0]['links']['https://site.example'], '项目')
        db.store(rows)
        with patch('classics.get_response', return_value=b'') as get, \
                patch('classics.parse_response', return_value=[]):
            with self.assertRaises(ValueError):
                list(classics.metadata(limit=50))
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs['ids'][0], '2602.00140')
