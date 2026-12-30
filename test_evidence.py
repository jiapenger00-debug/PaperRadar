from datetime import date,timedelta
import json
from unittest.mock import patch

from aslite import db
import benchmarks
import classics
import daily
from discovery import item
import picks
from test_benchmarks import dojo
from test_library import LibraryTest


class Evidence(LibraryTest):
    def setUp(self):
        super().setUp()
        self.today=date.today().isoformat()
        data=dojo()
        data['updatedAt']['iso']=self.today
        data['sim'][1].update(team='Robot Laboratory',model='DexAgent2')
        snap=benchmarks.parse_dojo(data)
        snap['tracks']['agent'][0].update(papers=['2610.10001'],family=['2610.10002'],
                                           url='https://example.org/model')
        db.set_value('board_dojo',json.dumps(snap))
        db.set_value('board_team_Robot Laboratory', json.dumps(
            dict(url='https://example.org/index',ids=['2610.10003'])))
        self.reviews=[dict(arxiv=f'2610.2000{i}',title='Survey of Robot Control '+str(i),
                      version=2,topics=['具身智能'],date=self.today,checked=self.today,quality=.75,
                      source='arXiv',citations=8,refs=['2610.10001','2610.10001','2610.10005'] +
                             (['2610.10002'] if i==1 else [])) for i in (1,2)]
        db.set_value('survey_refs',json.dumps(self.reviews))

    def add(self, aid, title='Robot control', **fields):
        p=item(title,'https://arxiv.org/abs/'+aid,fields.pop('date',self.today),'论文',arxiv=aid,**fields)
        return db.store([p])[0]

    def test_direct_family_team_and_title_are_distinct_and_mentions_have_no_credit(self):
        import evidence
        self.add('2610.10001')
        self.add('2610.10002')
        self.add('2610.10003')
        self.add('2610.10004',org='Robot Laboratory')
        self.add('2610.10005','Cloud computing',summary='Comparison with Robot Laboratory.')
        self.add('2610.10006','DexAgent2: Robot control')
        self.add('2610.10007','Talking about DexAgent2 for Robot Control')
        index=evidence.Index()
        kinds=[{e['kind'] for e in index.links(p)} for p in db.papers()]
        self.assertEqual(kinds, [{'model','reference'},{'family','reference'},{'team'},{'team'},set(),{'title'},set()])
        events=index.links(db.paper(1))
        self.assertEqual(sum(e['kind']=='reference' for e in events),2)
        self.assertFalse(db.paper(3)['orgs'])

    def test_rank_uses_source_consensus_and_keeps_dismissals_and_search_priority(self):
        single=self.add('2610.10002')
        best=self.add('2610.10001',classics=list(classics.ROBOT_LISTS[:2]))
        other=self.add('2610.10011')
        search=self.add('2610.30000','Diffusion policy',authors='A. Scientist')
        by_author=self.add('2610.30001','Other work',authors='A. Scientist')
        self.post('/api/interests',{'action':'search_paper','pid':search})
        for view in ('today','personal'):
            items=self.client.get('/api/papers?view='+view).json['items']
            ids=[p['id'] for p in items]
            self.assertEqual(ids[0],by_author)
            self.assertLess(ids.index(best),ids.index(single))
            self.assertLess(ids.index(single),ids.index(other))
            pick=items[ids.index(best)]['pick']
            self.assertGreater(pick['evidenceBonus'],0)
            self.assertLessEqual(pick['evidenceBonus'],15)
            self.assertIn('2 篇综述',' '.join(pick['reasons']))
        self.post('/api/interests',{'action':'vote','pid':best,'value':-1})
        self.assertNotIn(best,[r['id'] for r in daily.candidates()])
        self.assertNotIn(best,[r['id'] for r in self.client.get('/api/papers?view=personal').json['items']])

    def test_shared_project_url_cannot_upgrade_a_related_version(self):
        import evidence
        board=json.loads(db.setting('board_dojo'))
        entry=board['tracks']['agent'][0]
        entry['url']='https://arxiv.org/abs/2610.10002'
        db.set_value('board_dojo',json.dumps(board))
        pid=self.add('2610.10002')
        self.assertEqual(evidence.Index().links(db.paper(pid))[0]['kind'],'family')
        entry['url']='https://example.org/other-project'
        db.set_value('board_dojo',json.dumps(board))
        other=item('Robotic control','https://arxiv.org/abs/2610.10007',self.today,'论文',arxiv='2610.10007')
        other['links'][entry['url']]='项目'
        pid,=db.store([other])
        self.assertEqual(evidence.Index().links(db.paper(pid)),[])

    def test_known_company_is_visibly_separate_from_the_evaluator(self):
        import evidence
        data=dojo()
        data['realworld'][0].update(model='Pi-05')
        snap=benchmarks.parse_dojo(data)
        db.set_value('board_dojo',json.dumps(snap))
        entry=snap['tracks']['real'][1]
        self.assertEqual((entry['team'],entry['maker']),('','Physical Intelligence'))
        pid=self.add('2610.10011',org='Physical Intelligence')
        link=evidence.Index().links(db.paper(pid))[0]
        self.assertEqual((link['kind'],link['team']),('team','Physical Intelligence'))
        self.assertIn('Physical Intelligence',benchmarks.teams())
        self.assertNotIn('RoboDojo Team',benchmarks.teams())

    def test_company_references_are_verifiable_and_not_exact_board_links(self):
        import evidence
        snap=benchmarks.parse_dojo(dojo())
        snap['tracks']['agent'][0].update(team='Riemann Dynamics',model='Riemann-RUA')
        db.set_value('board_dojo',json.dumps(snap))
        pid=self.add('2612.28879')
        event=evidence.Index().links(db.paper(pid))[0]
        self.assertEqual(event['kind'],'team')
        self.assertIn('2612.28879',event['url'])
        with patch('benchmarks.hydrate',return_value=[]) as hydrate:
            list(benchmarks.works())
            self.assertIn('2612.28879',hydrate.call_args.args[0])

    def test_search_selection_uses_verified_team_context_without_assigning_authorship(self):
        searched=self.add('2610.12310','Hand calibration',org='Robot Laboratory')
        other=self.add('2610.10003','Robot planning in a warehouse')
        submitted=self.add('2610.10001','Dexterous manipulation via simulation')
        self.post('/api/interests',{'action':'search_paper','pid':searched})
        for view in ('personal','today'):
            rows=self.client.get('/api/papers?view='+view).json['items']
            self.assertEqual(rows[0]['id'],other)
            self.assertIn('同一榜单团队',' '.join(rows[0]['pick']['reasons']))
            self.assertFalse(next(p['pick'] for p in rows if p['id']==submitted).get('search_priority'))
            self.assertEqual(rows[0]['orgs'],[])
        self.assertEqual(db.paper(other)['orgs'],[])
        prefs=picks.settings()
        prefs['weights']['evidence']=0
        self.post('/api/picks',prefs)
        rows=self.client.get('/api/papers?view=personal').json['items']
        self.assertFalse(next(p['pick'] for p in rows if p['id']==other).get('search_priority'))

    def test_legacy_preferences_zero_weight_topic_and_stale_snapshots(self):
        self.add('2610.10001')
        self.add('2610.10003')
        prefs=picks.settings()
        old=dict(prefs,weights={k:v for k,v in prefs['weights'].items() if k!='evidence'})
        db.set_value('picks',json.dumps(old))
        self.assertEqual(picks.settings()['weights']['evidence'],15)
        for variant in [dict(old['weights'],evidence=0), dict(old['weights'],evidence=15)]:
            data=dict(old,weights=variant,topics=['具身智能'] if not variant['evidence'] else ['推理优化'])
            self.assertEqual(self.post('/api/picks',data).status_code,200)
            rows=self.client.get('/api/papers?view=today').json['items']
            self.assertTrue(all('evidence' not in r['pick']['available'] for r in rows))
        self.post('/api/picks',prefs)
        board=json.loads(db.setting('board_dojo'))
        board['date']=(date.today()-timedelta(days=190)).isoformat()
        db.set_value('board_dojo',json.dumps(board))
        rows=self.client.get('/api/papers?view=today').json['items']
        self.assertNotIn('evidence',next(r['pick'] for r in rows if r['arxiv']=='2610.10003')['available'])

    def test_multiple_lists_are_one_channel_and_irrelevant_citations_do_not_promote(self):
        self.add('2610.10005','Unrelated language models')
        self.add('2610.11011',classics=[classics.AGENTIC, classics.AGENTIC])
        self.add('2610.11012',classics=[classics.AGENTIC])
        self.add('2610.11013',classics=[classics.AGENTIC,classics.EMBODIED])
        rows=self.client.get('/api/papers?sort=smart').json['items']
        bonus={r['arxiv']:r['pick'].get('evidenceBonus',0) for r in rows}
        self.assertEqual(bonus['2610.10005'],0)
        self.assertEqual(bonus['2610.11011'],bonus['2610.11012'])
        self.assertGreater(bonus['2610.11013'],bonus['2610.11012'])

    def test_no_network_on_recommendation_and_identical_repeated_order(self):
        self.add('2610.10001')
        self.add('2610.10002')
        with patch('requests.get',side_effect=AssertionError('rerequest')):
            first=self.client.get('/api/papers?view=personal').json['items']
            second=self.client.get('/api/papers?view=personal').json['items']
        self.assertEqual(first,second)
        self.assertTrue(first[0]['evidence'])
        self.assertNotIn('evidence',db.paper(first[0]['id']))

    def test_prefer_surveys_still_includes_primary_work_on_first_page(self):
        self.post('/api/interests',{'action':'prefer_surveys','value':True})
        self.post('/api/interests',{'action':'pin','q':'robot control'})
        for i in range(20):
            self.add(f'2601.{i+10200}','Robot Control: A Survey of Methods '+str(i))
        primary=self.add('2610.10001','Robot Control with Tactile Feedback')
        rows=self.client.get('/api/papers?view=personal').json['items']
        self.assertTrue(rows[0]['pick']['survey'])
        self.assertIn(primary,[r['id'] for r in rows[:5]])
        self.assertEqual(len({r['id'] for r in rows}),15)
        more=self.client.get('/api/papers?view=personal&offset=15').json['items']
        self.assertEqual(len({r['id'] for r in rows+more}),21)

    def test_adjacent_duplicates_yield_to_a_distinct_same_week_paper(self):
        for i in range(10):
            self.add(f'2612.{i+10200}','Robot manipulation by diffusion policy '+str(i),
                     org='First Lab',votes=90,classics=[classics.EMBODIED])
        fresh=self.add('2612.13333','Dexterous grasping with tactile robot sensors',
                       org='Other Lab',votes=45,classics=[classics.EMBODIED])
        rows=self.client.get('/api/papers?view=today').json['items']
        self.assertIn(fresh,[r['id'] for r in rows[:3]])
        self.assertEqual(len(rows),11)

    def test_consensus_paper_outside_first_120_competes_for_page_one(self):
        def candidate(i):
            return dict(id=i,title='Robot planning '+str(i),summary='',orgs=[],date=self.today,
                        evidence=[],pick=dict(match=.4,score=65,available=['topic']))
        items = [candidate(i) for i in range(140)]
        items[0]['pick']['search_priority']=2
        target=items[-1]
        target.update(title='Tactile policies in manipulation',
                      evidence=[dict(kind='reference',seed=str(i)) for i in range(5)])
        target['pick'].update(match=.22,score=65,available=['evidence'],sourceStrength={'refs':.94})
        picks.diversify(items,15,True,self.today,set())
        self.assertIn(139,[p['id'] for p in items[:15]])
        self.assertEqual(items[0]['id'],0)
        self.assertEqual(sorted(r['id'] for r in items),list(range(140)))
        self.assertEqual([r['id'] for r in items[15:]],list(range(14,139)))

    def test_only_eligible_signals_enter_source_shortlists(self):
        self.add('2610.10001')
        rows=self.client.get('/api/papers?view=personal').json['items']
        strength=rows[0]['pick']['sourceStrength']
        self.assertEqual(set(strength),{'board','refs'})
        self.assertGreater(strength['board'],strength['refs'])
        self.assertLessEqual(max(strength.values()),1)

    def test_only_direct_interests_propagate_one_hop_from_multiple_reviews(self):
        import evidence
        for aid in ('2610.20001','2610.20002','2610.10001','2610.10002'):
            self.add(aid)
        def run(matches):
            rows=db.papers()
            for p,match in zip(rows,matches):
                p['pick']=dict(match=match,score=50,available=['topic'],reasons=[])
            evidence.fuse(rows,picks.settings())
            return [p['pick'] for p in rows]
        positive=run([.4,.35,.1,.1])
        self.assertGreater(positive[2]['citationAffinity'],0)
        self.assertLessEqual(positive[2]['citationAffinity'],.18)
        self.assertNotIn('citationAffinity',positive[3])
        self.assertNotIn('citationAffinity',run([.4,0,.1,.1])[2])
        self.assertNotIn('citationAffinity',run([.4,.35,-.15,.1])[2])
        self.assertNotIn('citationAffinity',run([0,0,.1,.1])[2])
        self.assertEqual(positive[2]['score'],run([0,0,.1,.1])[2]['score'])

    def test_followed_source_makes_a_relevant_survey_eligible_even_without_matching_words(self):
        self.post('/api/interests',{'action':'prefer_surveys','value':True})
        self.add('2610.20001','Robot Learning: A Survey')
        self.add('2610.20002','Robot Control: A Survey')
        repo='Study/Examples'
        entries,review_ids=classics.custom_records(repo,
            '## Surveys\n[Robot Learning](https://arxiv.org/abs/2610.20001)')
        classics._change(repo,'add',entries,review_ids)
        self.reviews[0]['curated']=True
        db.set_value('survey_refs',json.dumps(self.reviews))
        rows=self.client.get('/api/papers?view=personal').json['items']
        self.assertEqual(rows[0]['arxiv'],'2610.20001')
        self.assertTrue(rows[0]['pick']['survey'])
        self.assertFalse(rows[1]['pick'].get('survey'))
        classics.change_subscription(repo,'remove')
        rows=self.client.get('/api/papers?view=personal').json['items']
        self.assertFalse(any(p['pick'].get('survey') for p in rows))
