from datetime import date
import json
from unittest.mock import patch
from requests import ReadTimeout

from aslite import db
import benchmarks
import classics
from discovery import item
import search_sources
from test_benchmarks import dojo
from test_library import LibraryTest


class ResearchAPI(LibraryTest):
    path='/api/papers?view=research'

    def setUp(self):
        super().setUp()
        today = date.today().isoformat()
        snap = benchmarks.parse_dojo(dojo())
        snap['date'] = today
        snap['tracks']['agent'][0].update(team='Bot Lab',model='BlueAgent2',
                                            papers=['2610.10001'],family=['2610.10002'])
        db.set_value('board_dojo',json.dumps(snap))
        db.set_value('survey_refs', json.dumps([
            dict(arxiv='2610.20001',date=today,title='A survey of robot imitation',quality=.83,
                 topics=['具身智能'],source='arXiv',refs=['2610.10001','2610.10002','2610.79999'],
                 version=1,checked=today,citations=9),
            dict(arxiv='2610.20002',date=today,title='Robot manipulation: a survey',quality=.74,
                 topics=['具身智能'],source='OpenAlex',work='W123',refs=['2610.10002'],
                 checked=today,citations=3)]))
        def work(n,name,**fields):
            aid='2610.'+str(n)
            return item(name,'https://arxiv.org/abs/'+aid,today,'论文',arxiv=aid,**fields)
        db.store([work(10001,'Robot imitation',classics=[classics.AGENTIC]),
                  work(10002,'Robot planning'),
                  work(10003,'Robot dexterity',org='Bot Lab'),
                  work(10004,'BlueAgent2'),
                  work(20001,'A survey of robot imitation'),
                  work(20002,'Robot manipulation: a survey')])

    def test_model_filter_distinguishes_board_and_company_and_has_context(self):
        response=self.client.get(self.path+'&path=board&track=agent&model=BlueAgent2')
        self.assertEqual(response.status_code,200)
        data=response.json
        self.assertEqual([p['id'] for p in data['items']],[1,2,3])
        first=data['research']['boards']['agent']['rows'][0]
        self.assertEqual((first['model'],first['count']),('BlueAgent2',3))
        self.assertEqual(first['matches'],dict(model=1,family=1,team=1,title=0))
        self.assertEqual(data['items'][2]['evidence'][0]['kind'],'team')
        self.assertEqual(self.client.get(self.path+'&track=real').json['total'],0)
        self.assertEqual(self.client.get(self.path+'&path=board&relation=team').json['total'],1)
        self.assertEqual(self.client.get(self.path+'&path=board&relation=direct').json['total'],2)
        for relation,n in [('model',1),('family',2)]:
            result=self.client.get(self.path+'&path=board&relation='+relation).json
            self.assertEqual([r['id'] for r in result['items']],[n])
        self.assertEqual(self.client.get(self.path+'&path=nope').status_code,400)
        self.assertEqual(self.client.get(self.path+'&track=invalid').status_code,400)

    def test_review_counts_and_mutual_citation_order(self):
        data=self.client.get(self.path+'&path=reviews').json
        self.assertEqual([r['id'] for r in data['items']],[5,6])
        seed=data['research']['reviews'][0]
        self.assertEqual((seed['arxiv'],seed['count'],seed['identified']),('2610.20001',2,3))
        self.assertNotIn('refs',seed)
        related=self.client.get(self.path+'&path=references&seed=2610.20001').json
        self.assertEqual([r['id'] for r in related['items']],[2,1])
        self.assertEqual(self.client.get(self.path+'&path=references&seed=2610.20002').json['total'],1)
        self.assertEqual(self.client.get(self.path+'&path=lists&catalog='+classics.AGENTIC).json['total'],1)
        self.assertEqual(self.client.get(self.path+'&path=references&topic=VLM').json['total'],0)

    def test_local_search_and_multi_source_use_index_without_persisting_evidence(self):
        data=self.client.get('/api/papers?q=BlueAgent2').json
        self.assertEqual([r['id'] for r in data['items']][0],4)
        self.assertEqual({r['id'] for r in data['items']},{1,2,3,4})
        self.assertIn(1,[p['_pid'] for p in search_sources.local('BlueAgent2')])
        self.assertEqual(self.client.get('/api/papers/1').json['evidence'][0]['kind'],'model')
        self.assertTrue(self.client.get('/api/papers?q=RoboDojo').json['total'])
        self.assertNotIn('evidence',db.paper(1))

    def test_empty_snapshots_and_stale_board_are_explicit(self):
        db.set_value('board_dojo','{}')
        db.set_value('survey_refs','[]')
        data=self.client.get(self.path).json
        self.assertEqual(data['total'],0)
        self.assertEqual(data['research']['boards'],{})
        self.assertEqual(data['research']['reviews'],[])

    def test_review_queries_find_reviews_not_their_references_in_both_searches(self):
        for q in ('机器人综述','robot综述','Robot 的最新综述','robot survey','robot 综述','robot reviews'):
            with self.subTest(q=q):
                data=self.client.get('/api/papers',query_string={'q':q}).json
                self.assertEqual({p['id'] for p in data['items']},{5,6})
                self.assertEqual({p['_pid'] for p in search_sources.local(q)},{5,6})
        self.assertEqual(search_sources.expand('robot综述'),'robot survey')
        references=self.client.get('/api/papers',query_string={'q':'robot 综述引用'}).json
        self.assertEqual({p['id'] for p in references['items']},{1,2})
        self.assertEqual(self.client.get('/api/papers',query_string={'q':'unrelated 综述'}).json['total'],0)

    def test_alias_and_local_collection_give_a_review_context_without_exporting_aliases(self):
        db.set_value('interest_keywords',json.dumps(['robot imitation']))
        db.set_value('interest_keyword_details',json.dumps({'robot imitation':{'aliases':['ROIM']}}))
        q='ROIM综述'
        self.assertEqual(search_sources.expand(q),'ROIM survey')
        self.assertEqual([p['_pid'] for p in search_sources.local(q)],[5])
        self.assertEqual([p['id'] for p in self.client.get('/api/papers',query_string={'q':q}).json['items']],[5])
        db.set_value('learn_interests','0')
        self.assertFalse(search_sources.local(q))
        repo='samples/Awesome-ROIM'
        papers, sections=classics.custom_records(repo,'## Surveys\n[About robotics](https://arxiv.org/abs/2610.20002)')
        classics._change(repo,'add',papers,sections)
        self.assertEqual([p['_pid'] for p in search_sources.local(q)],[6])
        self.assertEqual([p['_pid'] for p in search_sources.local('ROIM综述引用')],[2])

    def test_short_acronyms_are_complete_words_in_survey_search(self):
        db.store([item('A survey of tactical robot arms','https://arxiv.org/abs/2612.91111','2026-12-02',
                       '论文',arxiv='2612.91111'),
                  item('A survey of TAC agents','https://arxiv.org/abs/2612.91112','2026-12-01',
                       '论文',arxiv='2612.91112')])
        self.assertEqual([p['arxiv'] for p in search_sources.local('TAC综述')],['2612.91112'])

    def test_survey_results_show_direct_mentions_before_list_context_only(self):
        repo='samples/Awesome-TAC'
        records, sections=classics.custom_records(repo,'## Surveys\n[Robot imitation](https://arxiv.org/abs/2610.20001)')
        classics._change(repo,'add',records,sections)
        with db.database() as conn:
            conn.execute("""UPDATE papers SET meta=json_set(meta,'$.summary',?) WHERE id=6""",
                         ('We review TAC applications.',))
            conn.execute("UPDATE papers SET note='TAC' WHERE id=5")
        db.store([item('A survey of TAC robots','https://arxiv.org/abs/2612.91113','2026-12-01',
                       '论文',arxiv='2612.91113')])
        q='TAC综述'
        result=self.client.get('/api/papers',query_string={'q':q}).json['items']
        self.assertEqual([p['id'] for p in result],[7,6,5])
        self.assertEqual([p['reviewMatch']['field'] for p in result],['title','abstract','list'])
        self.assertEqual(result[-1]['reviewMatch']['repos'],[repo])
        self.assertEqual([p['_pid'] for p in search_sources.local(q)],[7,6,5])
        self.assertTrue(all('reviewMatch' not in p for p in search_sources.local(q)))
        self.assertNotIn('reviewMatch',db.paper(5))
        refs=self.client.get('/api/papers',query_string={'q':q+'引用'}).json['items']
        self.assertEqual([p['id'] for p in refs],[2,1])
        self.assertEqual(refs[0]['reviewMatch']['seeds'],['2610.20001','2610.20002'])
        classics.change_subscription(repo,'remove')
        self.assertEqual([p['_pid'] for p in search_sources.local(q+'引用')],[2])

    def test_unrelated_reviews_do_not_inflate_the_count_in_a_topic_query(self):
        data=self.client.get('/api/papers',query_string={'q':'imitation综述引用'}).json['items']
        self.assertEqual({p['id'] for p in data},{1,2})
        self.assertEqual(len({p['score'] for p in data}),1)
        for p in data:
            self.assertEqual(p['reviewMatch'],{'seeds':['2610.20001']})
        plain=self.client.get('/api/papers',query_string={'q':'综述引用'}).json['items']
        self.assertEqual(plain[0]['id'],2)
        self.assertNotIn('reviewMatch',plain[0])

    def test_explicit_review_trace_is_local_deduplicated_and_reversible(self):
        import surveys
        aid='2610.20009'
        pid,=db.store([item('A survey of TAC robot navigation','https://arxiv.org/abs/'+aid,
                            date.today().isoformat(),'论文',arxiv=aid,version=2)])
        self.post(f'/api/papers/{pid}',{'note':'private note', 'saved':True})
        url=f'/api/papers/{pid}/references'
        original=surveys.snapshot()
        status=self.client.get('/api/papers', query_string={'q':'TAC综述'}).json
        self.assertTrue(status['items'][0]['canTrace'])
        new=item('Robot navigation in the wild','https://arxiv.org/abs/2610.10009',
                 date.today().isoformat(),'论文',arxiv='2610.10009')
        with patch('surveys.daily_metrics', return_value={aid:{'work':'W321'}}), \
                patch('surveys.references',return_value=('OpenAlex',['2610.10002','2610.10009'])) as refs, \
                patch('surveys.hydrate',return_value=[new]) as hydrate:
            for i in range(2):
                result=self.post(url,{'action':'trace'})
                self.assertEqual(result.status_code,200)
                self.assertEqual(result.json['identified'],2)
            self.assertEqual(refs.call_count,1)
            self.assertNotIn('private note',str(refs.call_args))
            self.assertEqual(hydrate.call_args.kwargs['limit'],50)
        self.assertEqual(surveys.snapshot(),original)
        self.assertNotIn('private note',str(surveys.traces()))
        data=self.client.get(self.path+'&path=reviews').json['research']['reviews']
        self.assertEqual(len(data),3)
        trace=next(r for r in data if r.get('manual'))
        self.assertEqual((trace['pid'],trace['count']),(pid,2))
        self.assertNotIn('refs',trace)
        results=self.client.get('/api/papers',query_string={'q':'TAC综述引用'}).json
        self.assertEqual(results['total'],2)
        self.assertEqual(len([e for e in results['items'][0]['evidence']
                              if e.get('seed')==aid and e['kind']=='reference']),1)
        # If the same review is chosen automatically later, never count it twice.
        db.set_value('survey_refs',json.dumps(original+[surveys.traces()[0]]))
        self.assertEqual(self.client.get(self.path+'&path=reviews').json['total'],3)
        db.set_value('survey_refs',json.dumps(original))
        self.assertEqual(self.post(url,{'action':'remove'}).status_code,200)
        self.assertEqual(surveys.traces(),[])
        self.assertTrue(db.paper(pid)['saved'])
        self.assertEqual(db.paper(pid)['note'],'private note')
        self.assertTrue(db.paper(8))
        self.assertEqual(self.client.get(self.path+'&path=reviews').json['total'],2)

    def test_trace_rejects_unknown_work_and_keeps_verified_references_on_metadata_timeout(self):
        import surveys
        url='/api/papers/5/references'
        with patch('surveys.references',return_value=('arXiv',['2610.10001'])) as refs, \
                patch('surveys.daily_metrics',return_value={}),patch('surveys.hydrate',side_effect=ReadTimeout):
            self.assertEqual(self.post('/api/papers/1/references',{'action':'trace'}).status_code,400)
            self.assertEqual(self.post(url,{'action':'guess'}).status_code,400)
            self.assertEqual(self.post(url,[]).status_code,400)
            refs.assert_not_called()
            # An already automatic source stays eligible on removal of the manual trace.
            result=self.post(url,{'action':'trace'})
            self.assertTrue(result.json['partial'])
            self.assertEqual(self.client.get(self.path+'&path=reviews').json['total'],2)
            self.assertEqual(self.post(url,{'action':'remove'}).status_code,200)
            self.assertEqual(self.client.get(self.path+'&path=reviews').json['total'],2)
            self.assertEqual(surveys.traces(),[])

    def test_automatic_and_manual_sources_use_the_newer_version_without_double_counting(self):
        import surveys
        original=surveys.snapshot()[0]
        newer=dict(original,version=3,refs=['2610.10002'],pid=5)
        db.set_value('review_trace_'+original['arxiv'],json.dumps(newer))
        response=self.client.get(self.path+'&path=references&seed=2610.20001').json
        self.assertEqual([p['id'] for p in response['items']],[2])
        self.assertEqual(len(response['research']['reviews']),2)
        self.assertTrue(response['research']['reviews'][0]['manual'])
        with patch('surveys.hydrate',return_value=[]) as hydrate:
            list(surveys.works())
            self.assertNotIn('2610.10001',hydrate.call_args.args[0])
