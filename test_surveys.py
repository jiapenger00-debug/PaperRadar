from datetime import date, timedelta
import json
from unittest.mock import patch

from requests import HTTPError

from aslite import db
from discovery import item
from test_library import LibraryTest


def paper(aid, title='Robot manipulation: A Survey', age=30, **fields):
    stamp = (date.today()-timedelta(days=age)).isoformat()
    return item(title,'https://arxiv.org/abs/'+aid,stamp,'论文',arxiv=aid,topics=['具身智能'],**fields)


class Reviews(LibraryTest):
    def test_followed_review_sections_require_corroboration_and_prefer_on_topic_work(self):
        import surveys as s
        overview=paper('2612.10000','Robot harnesses for manipulation',9,
                       summary='We synthesize evaluation metrics and examine existing benchmark coverage.')
        tutorial=paper('2612.10001','Robot control: a tutorial',8,summary='We implement an example.')
        primary=paper('2612.10002','A new robot method',6,summary='We evaluate on various benchmarks.')
        generic=paper('2612.10003',age=10,citations=5)
        ids={p['arxiv'] for p in (overview,tutorial,primary)}
        seeds=s.select([overview,tutorial,primary,generic],['具身智能'],review_ids=ids)
        self.assertEqual([p['arxiv'] for p in seeds],['2612.10000','2612.10003'])
        self.assertTrue(seeds[0]['overview'])
        self.assertFalse(s.select([overview],['具身智能']))
        self.assertFalse(s.select([overview],['训练优化'],review_ids=ids))

    def test_priority_metadata_for_user_selected_survey_sections(self):
        import classics
        repo='Example/Reading-List'
        records, headings=classics.custom_records(repo,
            '# Surveys\n[Robot survey](https://arxiv.org/abs/2610.11111)\n'
            '# Methods\n[Robot paper](https://arxiv.org/abs/2612.00001)')
        classics._change(repo,'add',records,headings)
        self.assertEqual(classics.pending()[0],'2610.11111')

    def test_cache_survives_a_new_unavailable_survey_and_ignores_outdated_topics(self):
        import surveys as s
        yesterday=(date.today()-timedelta(days=1)).isoformat()
        old=paper('2610.22222',age=28)
        db.store([old,paper('2612.22221',age=5)])
        cached=dict(arxiv=old['arxiv'],title=old['title'],topics=old['topics'],quality=.5,
                    date=old['date'],checked=yesterday,source='arXiv',refs=['2501.12345'])
        db.set_value('survey_refs',json.dumps([cached]))
        with patch.object(s,'MAX_SEEDS',1),patch('surveys.metrics',return_value={}), \
                patch('surveys.references',side_effect=HTTPError('offline')):
            with self.assertRaises(ValueError):
                s.refresh()
            self.assertEqual(s.snapshot()[0]['arxiv'],old['arxiv'])
        with patch('picks.settings',return_value={'topics':['推理优化']}):
            self.assertEqual(s.refresh(),0)
            self.assertFalse(s.snapshot())

    def test_recent_popular_reviews_and_not_all_papers_with_survey_in_abstract(self):
        import surveys as s
        candidates = [
            paper('2611.00001', age=32, citations=18),
            paper('2611.00002', age=30),
            paper('2401.00003', age=800, citations=500),
            paper('2612.00004','What Robots Learn',2,summary='This survey examines robotic tasks.'),
            paper('2612.00005','Model training',1,summary='Our baselines include a survey.'),
            paper('2612.00006', age=-1),
        ]
        seeds=s.select(candidates, ['具身智能'])
        self.assertEqual({r['arxiv'] for r in seeds},{'2611.00001','2611.00002','2612.00004'})
        self.assertEqual(seeds[0]['arxiv'],'2611.00001')
        self.assertFalse(s.select(candidates, ['推理优化']))

    def test_openalex_joins_exact_ids_not_titles(self):
        import surveys as s
        p = paper('2611.11111')
        with patch('surveys.fetch') as get:
            get.return_value.json.return_value = {'results':[
                dict(ids=dict(arxiv='https://arxiv.org/abs/2611.11111',openalex='https://openalex.org/W99'),
                     cited_by_count=18),
                dict(ids=dict(arxiv='https://arxiv.org/abs/2611.99999'),cited_by_count=999),
            ]}
            found=s.metrics([p])
        self.assertEqual(found, {'2611.11111':{'citations':18,'work':'W99'}})

    def test_openalex_metrics_cache_matches_ids_and_never_exports_local_topics(self):
        import surveys as s
        cached=paper('2612.10001')
        fresh=paper('2612.10002')
        with patch('surveys.metrics',side_effect=[{'2612.10001':{'citations':4,'work':'W44'}},{}]) as fetch:
            self.assertEqual(s.daily_metrics([cached])['2612.10001']['citations'],4)
            self.assertEqual(s.daily_metrics([cached,fresh])['2612.10001']['citations'],4)
            s.daily_metrics([fresh,cached])
            self.assertEqual(fetch.call_count,2)
            self.assertEqual(fetch.call_args.args[0],[{'arxiv':'2612.10002'}])

    def test_only_unambiguous_references_and_distinct_reviews_count(self):
        import surveys as s
        body = """<a href="https://arxiv.org/abs/1111.1000">body</a>
        <li class="ltx_bibitem ltx_bib_article">arXiv:2401.12345v2</li>
        <li class="ltx_bibitem ltx_bib_article"><a href="https://arxiv.org/pdf/2401.12345.pdf">mirror</a></li>
        <li class="ltx_bibitem"><a href="https://doi.org/10.48550/arXiv.2501.56789">doi</a></li>
        <li class="ltx_bibitem">arXiv: 2501.87654</li>
        <li class="ltx_bibitem">arXiv:2601.10000 and arXiv:2601.10001</li>
        <li class="ltx_bibitem">arXiv:2610.01234</li>"""
        refs=s.bibliography(body,'2610.01234')
        self.assertEqual(set(refs),{'2401.12345','2501.56789','2501.87654'})
        self.assertEqual(len(refs),3)
        self.assertTrue(s.is_review({'title':'Agentic Robots','summary':'This paper provides a unified overview of robotic control.'}))
        sources = [dict(arxiv='2610.01234', refs=refs),dict(arxiv='2610.01235', refs=['2401.12345'])]
        self.assertEqual(s.reference_order(sources, set())[0],'2401.12345')
        self.assertEqual(s.reference_order([sources[0],sources[0]], {'2501.56789'})[0],'2501.56789')

    def test_reference_fallback_checks_ids_and_does_not_expand_twice(self):
        import surveys as s
        seed=dict(arxiv='2611.12345',work='W123',version=1)
        with patch('surveys.fetch') as get:
            get.side_effect=[HTTPError('no HTML'),get.return_value]
            get.return_value.json.return_value={'results':[
                {'ids':{'arxiv':'https://arxiv.org/abs/2509.11111'}},
                {'ids':{'arxiv':'https://wrong.org/abs/2611.99999'}},
                {'ids':{'arxiv':'https://arxiv.org/abs/2611.12345'}},
                {'ids':{'doi':'https://doi.org/10.48550/arXiv.2509.22222'}},
            ]}
            source,refs=s.references(seed)
            self.assertEqual(source,'OpenAlex')
            self.assertEqual(set(refs),{'2509.11111','2509.22222'})
            self.assertEqual(get.call_count,2)
            self.assertEqual(get.call_args.kwargs['params']['filter'],'cited_by:W123')

    def test_arxiv_links_jump_to_a_verified_bibliography_entry_and_hide_internal_map(self):
        import surveys as s
        seed=paper('2611.12345',version=2)
        db.store([seed,paper('2510.00001','Robot motion'),paper('2510.00002','Robot simulation')])
        with patch('surveys.metrics',return_value={}),patch('surveys.fetch') as get:
            get.return_value.content=b'''
                <li id="bib.bib18" class="ltx_bibitem ltx_bib_article">arXiv:2510.00001</li>
                <li id="https://example.org" class="ltx_bibitem">arXiv:2510.00002</li>'''
            self.assertEqual(s.refresh(),1)
        data=self.client.get('/api/papers?view=research&path=references').json
        self.assertNotIn('anchors',data['research']['reviews'][0])
        urls={row['arxiv']:row['evidence'][0]['url'] for row in data['items']}
        self.assertEqual(urls['2510.00001'],'https://arxiv.org/html/2611.12345v2#bib.bib18')
        self.assertEqual(urls['2510.00002'],'https://arxiv.org/html/2611.12345v2#bib')

    def test_reuse_cache_on_failure_and_no_private_text_sent(self):
        import surveys as s
        p=paper('2611.12345',version=2)
        pid,=db.store([p])
        self.post(f'/api/papers/{pid}', {'note':'do not send'})
        db.set_value('interest_keywords',json.dumps(['private interest']))
        with patch('surveys.metrics',return_value={}), \
             patch('surveys.references',return_value=('arXiv',['2501.11111'])) as refs:
            self.assertEqual(s.refresh(),1)
            self.assertNotIn('do not send',str(refs.call_args))
            self.assertNotIn('private interest',str(refs.call_args))
            s.refresh()
            self.assertEqual(refs.call_count,1)
        p['version']=3
        db.store([p])
        with patch('surveys.metrics',return_value={}),patch('surveys.references',side_effect=HTTPError):
            with self.assertRaises(ValueError):
                s.refresh()
        self.assertEqual(s.snapshot()[0]['refs'],['2501.11111'])
        self.assertEqual(s.snapshot()[0]['version'],2)
