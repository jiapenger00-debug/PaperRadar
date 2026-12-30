"""Local user-selected GitHub lists stay independent of built-in sources."""
import json
from unittest.mock import patch

from aslite import db
import classics
import evidence
import sync
from test_library import LibraryTest

GUIDE = """# Papers
#### Surveys and tutorials
| 2026-11-20 | [A survey of robot control](https://arxiv.org/abs/2611.12121v2) | summary |
### Methods
- **Mobile Robots** (2026-12-06) · paper. [Paper](https://arxiv.org/abs/2612.01321)
- [duplicate](https://arxiv.org/pdf/2612.01321.pdf)
- [mirrored](https://not-arxiv.org/abs/2612.11110)
"""
REPO = 'SampleOrg/Awesome-Robot-Studies'


class Subscriptions(LibraryTest):
    def setUp(self):
        super().setUp()
        mock=patch('classics.fetch')
        self.http=mock.start()
        self.addCleanup(mock.stop)
        self.http.return_value.__enter__.return_value.status_code=200
        self.http.return_value.__enter__.return_value.iter_content.side_effect=lambda *_: [GUIDE.encode()]

    def edit(self, repo=REPO, action='add'):
        return self.post('/api/research/lists',dict(action=action,repo=repo))

    def test_validated_repository_and_first_sync_are_atomic_and_local(self):
        result=self.edit('https://github.com/'+REPO+'.git/')
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json['count'],2)
        self.assertEqual(self.http.call_args.args[0],'https://raw.githubusercontent.com/'+REPO+'/HEAD/README.md')
        self.assertFalse(self.http.call_args.kwargs['allow_redirects'])
        self.assertNotIn(REPO,classics.CATALOGS)
        info=self.client.get('/api/state').json
        self.assertEqual(info['catalogs'][REPO],REPO)
        self.assertIn(REPO,info['subscriptions'])
        rows=self.client.get('/api/papers?view=research&path=lists&catalog='+REPO).json
        self.assertEqual(rows['total'],2)
        items={r['arxiv']:r for r in rows['items']}
        self.assertEqual(items['2611.12121']['title'],'A survey of robot control')
        self.assertEqual(items['2612.01321']['title'],'Mobile Robots')
        self.assertEqual(items['2611.12121']['evidence'][0]['url'],'https://github.com/'+REPO)
        self.assertEqual(classics.subscriptions()[REPO]['reviews'],['2611.12121'])
        self.assertEqual(self.edit(REPO.lower()).status_code,400)
        self.assertEqual(self.http.call_count,1)

    def test_no_arbitrary_urls_or_bad_content_and_no_credential_routing(self):
        for repo in ['file:///local/a', 'http://127.0.0.1/owner/repo', 'https://github.com@evil.net/owner/repo',
                     'https://github.com/org/papers/tree/main','org/../repo','org/..','org/a?x=1',
                     'org/abc#secret','https://token@github.com/owner/repo',None,123,classics.COMPANION]:
            with self.subTest(repo=repo):
                self.assertEqual(self.edit(repo).status_code,400)
        self.http.assert_not_called()
        for data in [b'No entries',b'x'*(4*1024*1024)]:
            self.http.return_value.__enter__.return_value.iter_content.side_effect=lambda *_: [data]
            self.assertEqual(self.edit().status_code,400)
        self.assertFalse(classics.subscriptions())
        self.assertFalse(db.papers())

    def test_refresh_and_unsubscribe_remove_only_memberships_preserve_notes_and_favorites(self):
        self.assertEqual(self.edit().status_code,200)
        rows={r['arxiv']:r for r in db.papers()}
        pid=rows['2612.01321']['id']
        self.post(f'/api/papers/{pid}',{'note':'retain','saved':True})
        db.store(classics.parse(classics.EMBODIED,
            '| [Robot science](https://arxiv.org/abs/2611.12121) | Manipulation |'))
        with patch('classics.fetch',side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                classics.refresh_subscription(REPO)
        self.assertEqual(len(db.papers()),2)
        self.http.return_value.__enter__.return_value.iter_content.side_effect=lambda *_:[
            b'[Control](https://arxiv.org/abs/2611.12121)']
        self.assertEqual(classics.refresh_subscription(REPO),1)
        self.assertNotIn('classics',db.paper(pid))
        self.assertFalse(evidence.Index().links(db.paper(pid)))
        sync.record('GitHub · 自选 · '+REPO,1)
        self.assertEqual(self.edit(action='remove').status_code,200)
        self.assertFalse(classics.subscriptions())
        self.assertNotIn('GitHub · 自选 · '+REPO,sync.sources())
        self.assertEqual(db.paper(rows['2611.12121']['id'])['classics'],[classics.EMBODIED])
        self.assertEqual(db.paper(pid)['note'],'retain')
        self.assertTrue(db.paper(pid)['saved'])
        self.assertEqual(len(db.papers()),2)
        self.assertEqual(self.edit(classics.EMBODIED,action='remove').status_code,400)

    def test_sync_includes_user_repository_but_keeps_it_out_of_default_lists(self):
        self.assertEqual(self.edit().status_code,200)
        with patch.object(classics,'read',return_value=[]),patch.object(classics,'metadata',return_value=[]), \
                patch.object(classics,'refresh_subscription',return_value=2) as update:
            sync.sync(classics_only=True)
        update.assert_called_once_with(REPO)
        self.assertEqual(sync.sources()['GitHub · 自选 · '+REPO]['count'],2)
        self.assertNotIn(REPO,json.dumps(classics.CATALOGS))
