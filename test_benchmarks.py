import unittest
import json
from unittest.mock import patch
from datetime import date, timedelta
from aslite import db
from io import BytesIO
from requests import HTTPError, Response
from test_library import LibraryTest


def row(name, team='Lab', rank=1, score=71, open_tasks=False):
    dims = {'average': {}, 'precision': {}, 'memory': {}, 'longHorizon': {}, 'generalization': {}}
    if open_tasks:
        dims['open'] = {}
    return dict(model=name, team=team, rank=rank, score=score, successRate=50, dimensions=dims)


def dojo():
    return dict(updatedAt={'iso':'2026-12-18T00:00:00Z'},
                sim=[row('Bot', rank=None, score=99), row('Act', rank=1),
                     row('First', open_tasks=True), row('Second', rank=2, open_tasks=True)],
                realworld=[dict(model='B', team='RoboDojo Team', score=10, successRate=8),
                           dict(model='A', team='Team', score=45, successRate=31)])


class Boards(unittest.TestCase):
    def test_tracks_and_rankings_without_unranked_entries(self):
        import benchmarks as b
        data = b.parse_dojo(dojo())
        self.assertEqual(data['date'], '2026-12-18')
        self.assertEqual([e['model'] for e in data['tracks']['agent']], ['Act'])
        self.assertEqual([e['model'] for e in data['tracks']['sim']], ['First','Second'])
        self.assertEqual([e['model'] for e in data['tracks']['real']], ['A','B'])
        self.assertEqual(data['tracks']['real'][1]['rank'], 2)
        self.assertEqual(data['tracks']['real'][1]['team'], '')
        self.assertEqual(data['tracks']['agent'][0]['sr'], 50)

    def test_structure_changes_fail_closed(self):
        import benchmarks as b
        for field, value in [('score', float('nan')), ('rank', True), ('dimensions', {})]:
            data = dojo()
            data['sim'][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                b.parse_dojo(data)
        data = dojo()
        data['sim'][2]['dimensions'].pop('open')
        with self.assertRaises(ValueError):
            b.parse_dojo(data)

    def test_twin_uses_only_eligible_cotrain_and_validates_urls(self):
        import benchmarks as b
        sample = dict(name='Model', setting='cotrain', easy_mean=90, hard_mean=70,
                      report_url='https://arxiv.org/html/2610.00234v3', contributor='Lab',
                      project_url='javascript:alert(1)', result_status='submitter-reported')
        data = b.parse_twin(dict(board=dict(id='robotwin2',updated='2026-12-15'),
                                entries=[sample,dict(sample, name='Single', setting='sft'),
                                         dict(sample, name='Other', ranking_eligible=False)]))
        entry, = data['tracks']['twin']
        self.assertEqual(entry['score'], 80)
        self.assertTrue(entry['reported'])
        self.assertEqual(entry['papers'], ['2610.00234'])
        self.assertNotIn('javascript', str(entry))

    def test_company_papers_are_only_from_organization_articles(self):
        import benchmarks as b
        page = """<a href="/papers/2611.00000">Elsewhere on the page</a>
          <article><a href="/papers/2611.11111">Paper</a><a href="/papers/2611.11111#community">more</a>
          <a href="https://evil.example/papers/2611.33333">invalid</a></article>"""
        with patch('benchmarks.fetch') as get:
            get.return_value.content = page.encode()
            url, ids = b.team_publications('DeepCybo')
            self.assertIn('huggingface.co/DeepCybo/papers', url)
            self.assertEqual(ids, ['2611.11111'])
            get.reset_mock()
            self.assertEqual(b.team_publications('http://invalid'), ('', []))
            get.assert_not_called()

    def test_match_needs_a_distinctive_model_and_title_not_a_mention(self):
        import benchmarks as b
        self.assertTrue(b.title_match('Robo-Act-2', 'RoboAct2: A Policy for Robots'))
        self.assertFalse(b.title_match('Robo-Act-2', 'Comparison with RoboAct2'))
        self.assertFalse(b.title_match('Robo-Act-2', 'RoboAct20: A Robot Policy'))
        self.assertFalse(b.title_match('ACT','ACT: A treatment'))
        self.assertFalse(b.title_match('ACT','Acting robots'))

    def test_openalex_follows_only_full_affiliations_and_robotics(self):
        import benchmarks as b
        def work(n, name, title):
            return {'ids':{'arxiv':f'https://arxiv.org/abs/2611.{n}'},'display_name':title,
                    'authorships':[{'raw_affiliation_strings':[name]}]}
        with patch('benchmarks.fetch') as get:
            get.return_value.json.return_value = {'results':[
                work(12345,'Galbot, Beijing','Robot learning'),
                work(12346,'NotGalbot','Robot imitation'),
                work(12347,'Another lab','Robot evaluation with Galbot'),
                work(12348,'Galbot','Quantifying stock prices'),
                work(12349,'Institute for Physical Intelligence','Robot grippers'),
                work(12350,'Physical Intelligence, San Francisco','Embodied robots'),
            ]}
            found = b.affiliated_works(['GALBOT','RoboDojo Team','http://fake','X','Physical Intelligence'])
            self.assertEqual(found, {'GALBOT':['2611.12345'],'Physical Intelligence':['2611.12350']})
            query = get.call_args.kwargs['params']['filter']
            self.assertNotIn('fake',query)
            self.assertNotIn('RoboDojo',query)
            self.assertIn('title.search:robot',query)


class BoardCache(LibraryTest):
    def test_official_report_retries_only_when_no_bytes_have_arrived(self):
        import benchmarks as b
        from requests import ReadTimeout
        from unittest.mock import MagicMock
        url=b.REPORTS['GPT-5.5'][-1]
        response=MagicMock(status_code=200)
        response.__enter__.return_value=response
        response.iter_content.return_value=[b'%PDF-valid',b'%%EOF']
        with patch('benchmarks.fetch',side_effect=[ReadTimeout(),response]) as get:
            result=BytesIO()
            b.write_report(url,result)
            self.assertEqual(get.call_count,2)
            self.assertEqual(result.getvalue(),b'%PDF-valid%%EOF')
        def partial():
            yield b'%PDF-unfinished'
            raise ReadTimeout()
        response.iter_content.return_value=partial()
        with patch('benchmarks.fetch',return_value=response) as get,self.assertRaises(ReadTimeout):
            b.write_report(url,BytesIO())
        get.assert_called_once()

    def test_general_model_cards_and_previous_versions_do_not_claim_robot_credits(self):
        import benchmarks as b
        import evidence
        data=dojo()
        data['sim'][1]=row('GPT-5.5','RoboDojo Team')
        data['sim'].extend([row('DeepSeek-Flash','RoboDojo Team',rank=2),
                            row('GPT-6-Astra','RoboDojo Team',rank=3)])
        snap=b.parse_dojo(data)
        db.set_value('board_dojo',json.dumps(snap))
        with patch('benchmarks.hydrate',return_value=[]):
            records=list(b.works())
        self.assertEqual(len(records),3)
        index=evidence.Index()
        for p in records:
            self.assertNotIn('具身智能',p['topics'])
            self.assertIn(p['pdf'],b.REPORT_URLS)
            link,=index.links(p)
            self.assertEqual(link['team'],p['orgs'][0])
            self.assertEqual(link['kind'],'family' if link['team']=='DeepSeek' else 'model')
        self.assertEqual(b._entry('Awomo-0.6','Awomo',75)['family'],['2612.11741'])
        self.assertIn('2609.05588',b.TEAM_PAPERS['AGIBOT'])
        self.assertFalse(b._entry('GO-3 Nano Preview','AGIBOT',85)['papers'])

    def test_huggingface_report_only_redirects_to_the_known_distribution_host(self):
        import benchmarks as b
        from unittest.mock import MagicMock
        url=b.REPORTS['DeepSeek-Flash'][-1]
        mirror='https://us.aws.cdn.hf.co/content/file.pdf?expires=123'
        for location in (mirror, 'http://us.aws.cdn.hf.co/file.pdf',
                         'https://us.aws.cdn.hf.co.invalid/x', 'https://wrong@us.aws.cdn.hf.co/x'):
            redirect=MagicMock(status_code=302,headers={'Location':location})
            good=MagicMock(status_code=200)
            good.iter_content.return_value=[b'%PDF-model',b'%%EOF']
            with self.subTest(location=location),patch('benchmarks.fetch') as get:
                get.side_effect=[redirect,good]
                redirect.__enter__.return_value=redirect
                good.__enter__.return_value=good
                if location==mirror:
                    output=BytesIO()
                    b.write_report(url,output)
                    self.assertTrue(output.getvalue().startswith(b'%PDF-'))
                    self.assertEqual(get.call_args.args[0],mirror)
                    self.assertFalse(get.call_args.kwargs['allow_redirects'])
                else:
                    with self.assertRaises(ValueError):
                        b.write_report(url,BytesIO())
                    self.assertEqual(get.call_count,1)

    def test_public_evaluation_code_stays_separate_from_publication_evidence(self):
        import benchmarks as b
        data=dojo()
        data['sim'][1].update(model='Galbot-RUA')
        data['sim'][2].update(model='Galbot-RUA-Preview')
        data['realworld'][0].update(model='Pi-05')
        db.set_value('board_dojo',json.dumps(b.parse_dojo(data)))
        markdown = ('| [Galbot_RUA](policy/Galbot_RUA/README.md) | [π0.5](policy/Pi_05/README.md) |\n'
                    '| [Act](https://unrelated.site/fake) | [Hop](policy/../README.md) |\n'
                    '| [Amb-1](policy/A/README.md) | [Amb_1](policy/B/README.md) |')
        with patch('benchmarks.fetch') as get:
            get.return_value.content=markdown.encode()
            self.assertEqual(b.refresh_adapters(),2)
            get.assert_called_once()
            rows=b.snapshots()
            first=rows['agent']['rows'][0]
            self.assertEqual(first['papers'],[])
            self.assertEqual(first['adapter'],'https://github.com/XPolicyLab/XPolicyLab/tree/main/policy/Galbot_RUA')
            self.assertFalse(rows['sim']['rows'][0].get('adapter'))
            self.assertTrue(rows['real']['rows'][1]['adapter'].endswith('/Pi_05'))
            get.return_value.content=b'Source no longer available'
            with self.assertRaises(ValueError):
                b.refresh_adapters()
            self.assertEqual(b.snapshots(),rows)

    def test_short_retry_after_is_honored_once_and_long_delay_returns_immediately(self):
        import benchmarks as b
        response=Response()
        response.status_code=429
        response.headers['Retry-After']='13'
        error=HTTPError(response=response)
        with patch('benchmarks.teams',return_value=['Robotic Lab']), \
             patch('benchmarks.affiliated_works',side_effect=[error,{'Robotic Lab':['2612.12345']}]), \
             patch('time.sleep') as pause:
            self.assertEqual(b.refresh_affiliations(),1)
            pause.assert_called_once_with(13)
        response.headers['Retry-After']='3600'
        with patch('benchmarks.teams',return_value=['Robotic Lab','Another Lab']), \
             patch('benchmarks.affiliated_works',side_effect=error), patch('time.sleep') as pause:
            with self.assertRaises(HTTPError):
                b.refresh_affiliations()
            pause.assert_not_called()

    def test_grouped_institution_lookup_preserves_previous_group_on_failure_and_reuses_success(self):
        import benchmarks as b
        names=['ResearchLab'+str(i) for i in range(13)]
        db.set_value('board_affiliations',json.dumps({names[-1]:['2501.10000']}))
        with patch('benchmarks.teams',return_value=names), patch('benchmarks.affiliated_works') as find:
            find.side_effect=[{names[0]:['2610.10000']},TimeoutError('service unavailable')]
            with self.assertRaises(TimeoutError):
                b.refresh_affiliations()
            self.assertEqual(len(find.call_args_list[0].args[0]),10)
            self.assertEqual(json.loads(db.setting('board_affiliations')),
                             {names[0]:['2610.10000'],names[-1]:['2501.10000']})
            find.side_effect=[{names[-1]:['2612.10000']}]
            self.assertEqual(b.refresh_affiliations(),2)
            self.assertEqual(find.call_count,3)
            self.assertEqual(b.refresh_affiliations(),2)
            self.assertEqual(find.call_count,3)
            self.assertEqual(json.loads(db.setting('board_affiliations'))[names[-1]],['2612.10000'])

    def test_never_replace_good_snapshot_with_older_or_broken_one(self):
        import benchmarks as b
        with patch('benchmarks.read_board',return_value=b.parse_dojo(dojo())):
            self.assertEqual(b.refresh('dojo'),5)
        old = b.parse_dojo(dojo())
        old['date'] = (date(2026,12,18)-timedelta(days=1)).isoformat()
        with patch('benchmarks.read_board',return_value=old):
            with self.assertRaises(ValueError):
                b.refresh('dojo')
        with patch('benchmarks.read_board',side_effect=TimeoutError), self.assertRaises(TimeoutError):
            b.refresh('dojo')
        self.assertEqual(b.snapshots()['agent']['date'],'2026-12-18')
        self.assertEqual(b.snapshots()['real']['rows'][0]['model'],'A')

    def test_hydration_checks_id_preserves_notes_and_never_assigns_submitter_to_orgs(self):
        import benchmarks as b
        from discovery import item
        p=item('Already here','https://arxiv.org/abs/2611.12345','2026-11-30','论文',arxiv='2611.12345')
        pid,=db.store([p])
        self.post(f'/api/papers/{pid}',{'saved':True, 'note':'personal'})
        with patch('benchmarks.get_response') as query, patch('benchmarks.parse_response', return_value=[
                dict(_id=aid,_version=1,title='Learned robotics',published='2026-11-19')
                for aid in ('2611.23456','2611.99999')]):
            papers=list(b.hydrate(['2611.12345','2611.23456','2611.23456','bad']))
        self.assertEqual(query.call_args.kwargs['ids'], ['2611.23456'])
        self.assertEqual([p['arxiv'] for p in papers],['2611.23456'])
        self.assertEqual(papers[0]['orgs'],[])
        self.assertEqual(db.paper(pid)['note'],'personal')

    def test_official_reports_are_downloadable_only_from_reviewed_addresses(self):
        import benchmarks as b
        entry = row('Motubrain 2.0', 'Motubrain')
        data = dojo()
        data['sim'][1] = entry
        with patch('benchmarks.read_board',return_value=b.parse_dojo(data)):
            b.refresh('dojo')
        with patch('benchmarks.hydrate',return_value=[]):
            pid, = db.store(b.works())
        p=db.paper(pid)
        self.assertEqual(p['kind'],'技术报告')
        self.assertEqual(p['links'][p['pdf']],'官方 PDF')
        with patch('benchmarks.fetch') as get:
            from test_figures import write_pdf
            pdf=BytesIO()
            write_pdf(pdf,['official report'])
            get.return_value.__enter__.return_value.iter_content.return_value=[pdf.getvalue()]
            get.return_value.__enter__.return_value.status_code=200
            self.assertEqual(self.post(f'/api/papers/{pid}/download',{}).status_code,200)
            self.assertFalse(get.call_args.kwargs['allow_redirects'])
            self.assertTrue(db.pdf_path(db.paper(pid)).exists())
            get.reset_mock()
            with self.assertRaises(ValueError):
                b.write_report('https://evil.example/file.pdf',BytesIO())
            get.assert_not_called()

    def test_new_model_search_uses_title_tokens_and_rejects_abstract_mentions(self):
        import benchmarks as b
        entries=[dict(model='NewPolicy-Beta',papers=[],family=[]),
                 dict(model='untrusted" OR au:Name',papers=[],family=[])]
        response = [dict(_id='2612.12345',_version=1,title='NewPolicy-Beta: Robot Control',
                         summary='Robot arm',published='2026-12-15'),
                    dict(_id='2612.54321',_version=1,title='An evaluation',
                         summary='Robots use NewPolicy-Beta',published='2026-12-15')]
        with patch('benchmarks.entries',return_value=entries),patch('benchmarks.get_response') as get, \
                patch('benchmarks.parse_response',return_value=response):
            result=list(b.find_models())
        self.assertEqual([p['arxiv'] for p in result],['2612.12345'])
        self.assertNotIn('untrusted',get.call_args.args[0])
        self.assertEqual(result[0]['orgs'],[])
