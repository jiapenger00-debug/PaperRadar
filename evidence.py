"""Ephemeral joins and rank fusion over local research sources. No HTTP during ranking."""
from collections import defaultdict
from datetime import date
import json
import re

from aslite import db
import benchmarks
import classics
from discovery import PATTERNS, search_text
import surveys


def first_word(value):
    match = re.match('[a-z]+', value.casefold().strip())
    return match[0][:2] if match else ''


def link_text(events):
    return ' '.join(' '.join([e['label'], e.get('team',''), e.get('model',''), e.get('seed',''),
                              e.get('repo',''), benchmarks.TRACKS[e['track']][0] if 'track' in e else ''])
                    for e in events)


class ReviewQuery:
    """A request for surveys should not match every paper with a citation badge."""
    _suffix = re.compile(r'(?:的\s*)?(?:(?:最新|热门|近期|前沿)\s*)?(?:综述|文献回顾)(引用|参考文献)?(?:论文)?$'
                         r'|(?:^|\s)(?:surveys?|(?:literature )?reviews?)$', re.I)

    def __init__(self, query, index=None):
        from search_sources import expand
        q = query.strip()
        match = self._suffix.search(q)
        self.active = bool(match)
        if not match:
            return
        self.references = bool(match[1])
        subject = q[:match.start()].strip()
        self.terms = [search_text(s).split() for s in dict.fromkeys((subject,expand(subject)))]
        self.aliases = [pattern for pattern in surveys.keywords() if pattern.fullmatch(subject)]
        if not self.aliases and re.fullmatch(r'[A-Z]{2,5}',subject):
            self.aliases = [re.compile(r'(?<!\w)'+subject+r'(?!\w)',re.I)]
        self.seeds = None
        if self.references and subject:
            self.seeds = self._matching_seeds(index or Index())

    def _matching_seeds(self, index):
        # Resolve the subject once per review, including abstract mentions, without
        # copying entire abstracts into every citation or looking at private notes.
        matches = set()
        with db.database() as conn:
            for seed in index.reviews:
                aid = seed['arxiv']
                row = conn.execute('SELECT meta FROM aliases JOIN papers ON id=paper WHERE key=?',
                                   ('arxiv:'+aid,)).fetchone()
                paper = json.loads(row[0]) if row else {}
                paper.update(title=seed['title'], arxiv=aid, topics=seed['topics'])
                if self._field(paper, index.catalogs)[0]:
                    matches.add(aid)
        return matches

    def match(self, paper, events):
        if self.references:
            refs = sorted({e['seed'] for e in events if e['kind']=='reference'
                           and (self.seeds is None or e['seed'] in self.seeds)})
            return (1+len(refs) if refs else 0, {'seeds':refs} if self.seeds is not None else None)
        seed = next((e for e in events if e['kind']=='review'),None)
        if not seed and not surveys.is_review(paper):
            return 0, None
        catalogs = {e['repo']:e['label'] for e in events if e['kind']=='list'}
        relevance, detail = self._field(paper, catalogs) if self.terms[0] else (1, None)
        if not relevance:
            return 0, None
        return relevance + (seed['quality'] if seed else 0), detail

    def _field(self, paper, catalogs):
        if self._match(paper['title']):
            return 20, {'field':'title'}
        abstract = paper.get('summary','')
        if self._match(abstract):
            return 8, {'field':'abstract'}
        data = ' '.join([paper['title'],abstract,paper.get('authors',''),paper.get('arxiv',''),
                         *paper.get('orgs',[]),*paper.get('categories',[]),*paper.get('topics',[]),
                         *paper.get('shortnames',[])])
        if self._match(data):
            return 4, {'field':'metadata'}
        repos = [repo for repo in paper.get('classics',[]) if repo in catalogs
                 and self._match(repo+' '+catalogs[repo])]
        if repos:
            return 1, {'field':'list','repos':repos}
        return 0, None

    def _match(self, text):
        if self.aliases:
            return any(pattern.search(text) for pattern in self.aliases)
        normalized = search_text(text)
        return any(all(t in normalized for t in terms) for terms in self.terms)


def _age(stamp):
    return (date.today() - date.fromisoformat(stamp)).days


def robotic(p):
    if '具身智能' not in p['topics']:
        return False
    pattern = PATTERNS['具身智能']
    return bool('cs.RO' in p['categories'] or pattern.search(p['title'])
                or p.get('classics') or len(pattern.findall(p['summary'])) >= 2)


class Index:
    def __init__(self):
        self.catalogs = classics.labels()
        self.boards = benchmarks.snapshots()
        self.reviews = []
        subscribed = classics.review_ids()
        for seed in surveys.snapshot():
            if seed.get('curated') and seed['arxiv'] not in subscribed:
                if seed.get('overview'):
                    continue
                seed = dict(seed,curated=False,quality=max(0,seed['quality']-surveys.CURATED_WEIGHT))
            self.reviews.append(seed)
        self.by_id = defaultdict(list)
        self.by_url = defaultdict(list)
        self.by_team = defaultdict(list)
        self.by_word = defaultdict(list)
        indexes = benchmarks.team_indexes()
        affiliated = json.loads(db.setting('board_affiliations','{}'))
        for key, board in self.boards.items():
            for row in board['rows']:
                team, model = row['team'] or row.get('maker',''), row['model']
                label = f"{board['title']} #{row['rank']} · {model}"
                base = dict(track=key, rank=row['rank'], team=team, model=model, date=board['date'],
                            board=board['url'], url=row['url'] or board['url'])
                direct = dict(base, kind='model', label=label)
                if row.get('adapter'):
                    direct['adapter'] = row['adapter']
                if model in benchmarks.FAMILY_REPORTS:
                    url = benchmarks.GUIDES[benchmarks.FAMILY_REPORTS[model]][0]
                    self.by_url[url].append(dict(base, kind='family', label=label+' · 同系列'))
                elif row['url'] and model in benchmarks.REPORTS:
                    self.by_url[row['url']].append(direct)
                for aid in row['papers']:
                    self.by_id[aid].append(direct)
                for aid in row['family']:
                    self.by_id[aid].append(dict(base, kind='family', label=label+' · 同系列'))
                word = first_word(model)
                if word:
                    self.by_word[word].append(dict(base,kind='title',label=label+' · 标题匹配'))
                if not team:
                    continue
                origin = dict(base, kind='team', label=f"{team} · 榜单团队的其他工作", url=board['url'])
                self.by_team[team.casefold()].append(origin)
                for aid in benchmarks.TEAM_PAPERS.get(team, ()):
                    method = model=='GO-3 Nano Preview' and aid=='2609.05588'
                    self.by_id[aid].append(dict(origin, url=row['url'] if method else 'https://arxiv.org/html/'+aid,
                                                via='评测代码所列方法参考' if method else '原文作者单位'))
                index = indexes.get(team, {})
                for aid in index.get('ids',[]):
                    self.by_id[aid].append(dict(origin, url=index['url'], via='机构论文页'))
                for aid in affiliated.get(team,[]):
                    self.by_id[aid].append(dict(origin, url='https://openalex.org/works?filter=ids.arxiv:'+aid,
                                                via='OpenAlex 作者单位'))
        for seed in self.reviews:
            aid = seed['arxiv']
            suffix = 'v'+str(seed['version']) if seed.get('version') else ''
            source = ('https://arxiv.org/html/'+aid+suffix+'#bib' if seed['source']=='arXiv'
                      else 'https://openalex.org/'+seed.get('work',''))
            review = dict(seed=aid, date=seed['date'], quality=seed['quality'], topics=seed['topics'],
                          url='https://arxiv.org/abs/'+aid, title=seed['title'], via=seed['source'])
            self.by_id[aid].append(dict(review,kind='review',label='方法梳理' if seed.get('overview') else '前沿综述'))
            ref = dict(review, kind='reference', label='综述引用 · '+seed['title'], url=source)
            for cited in set(seed['refs']) - {aid}:
                anchor = seed.get('anchors',{}).get(cited)
                self.by_id[cited].append(dict(ref,url=source.partition('#')[0]+'#'+anchor)
                                         if anchor and seed['source']=='arXiv' else ref)

    def traced_teams(self, p):
        """Only organization indexes or verified affiliations can connect two searched works."""
        hits = self.by_id.get(p.get('arxiv'), ())
        if not hits or not robotic(p):
            return {}
        return {e['team'].casefold():e['team'] for e in hits
                if e['kind']=='team' and e.get('via') and 0 <= _age(e['date']) <= 90}

    def links(self, p):
        if p['kind'] not in ('论文','技术报告'):
            return []
        candidates = list(self.by_id.get(p.get('arxiv'), ()))
        if p['kind']=='技术报告':
            for url in p['links']:
                candidates.extend(self.by_url.get(url, ()))
        if robotic(p):
            for e in self.by_word.get(first_word(p['title']), ()):
                if benchmarks.title_match(e['model'], p['title']):
                    candidates.append(e)
            for org in p['orgs']:
                candidates.extend(self.by_team.get(org.strip().casefold(), ()))
        events, seen = [], set()
        # Prefer exact entries to weaker name or organization joins for the same model.
        order = {'model':0, 'family':1, 'title':2, 'team':3}
        for e in sorted(candidates, key=lambda e: order.get(e['kind'],4)):
            if e['kind']=='team' and not robotic(p):
                continue
            if e['kind']=='reference':
                if not set(e['topics']).intersection(p['topics']):
                    continue
                if '具身智能' in e['topics'] and not robotic(p):
                    continue
            key = (e['track'],e['model']) if 'track' in e else (e['kind'],e['seed'])
            if key not in seen:
                seen.add(key)
                events.append(e)
        for repo in dict.fromkeys(p.get('classics', [])):
            if repo in self.catalogs:
                events.append(dict(kind='list', repo=repo, label=self.catalogs[repo],
                                   url='https://github.com/'+repo))
        return events

    def browse(self, library, args):
        """Compute counts before the local query so the other boards stay navigable."""
        path = args.get('path','board')
        track = args.get('track') or next(iter(self.boards),'agent')
        model, seed, relation = (args.get(k) for k in ('model','seed','relation'))
        tiers = dict(model=4, family=3, title=2, team=1)
        if (path not in ('board','reviews','references','lists') or track not in benchmarks.TRACKS
                or relation not in (None,'','direct',*tiers)):
            raise ValueError('请选择有效的研究线索和榜单')
        counts = defaultdict(int)
        scores = {}
        for p in library:
            events = p['evidence'] = self.links(p)
            if not events:
                continue
            pid = p['id']
            refs = sum(e['kind']=='reference' for e in events)
            lists = sum(e['kind']=='list' for e in events)
            for e in events:
                kind = e['kind']
                if 'track' in e:
                    counts[e['track'],e['model'],kind] += 1
                    if path!='board' or e['track']!=track or (model and model!=e['model']):
                        continue
                    if relation and not (kind==relation or (relation=='direct' and kind in ('model','family'))):
                        continue
                    tier = tiers[kind]
                    scores[pid] = max(scores.get(pid,()), (tier, -e['rank'], refs))
                elif kind=='reference':
                    counts[e['seed']] += 1
                    if path=='references' and (not seed or seed==e['seed']):
                        scores[pid] = (refs,lists,p.get('citations',0))
                elif kind=='review' and path=='reviews':
                    scores[pid] = (e['quality'],)
                elif kind=='list' and path=='lists' and (not args.get('catalog') or e['repo']==args['catalog']):
                    scores[pid] = (lists,refs)
        def describe(key, row):
            matches = {kind:counts[key,row['model'],kind] for kind in tiers}
            return dict(row, count=sum(matches.values()), matches=matches)

        boards = {k:dict(b, stale=not 0 <= _age(b['date']) <= 90,
                         rows=[describe(k,r) for r in b['rows']])
                  for k,b in self.boards.items()}
        reviews = [dict({k:v for k,v in r.items() if k not in ('refs','anchors')}, count=counts[r['arxiv']],
                         identified=len(set(r['refs']))) for r in self.reviews]
        return dict(boards=boards,reviews=reviews,track=track,path=path), scores


def channels(events, weights):
    """Within a source family only the strongest board hit or distinct works count."""
    values, reasons = {}, []
    boards = [e for e in events if 'track' in e and 0 <= _age(e['date']) <= 90
              and (e['kind'] != 'team' or weights['org'])]
    if boards:
        def support(e):
            level = dict(model=1, family=.68, title=.52, team=.36)[e['kind']]
            return level * (1-.045*(e['rank']-1)) * 2**(-_age(e['date'])/90)
        best = max(boards, key=support)
        values['board'] = support(best)
        reasons.append(best['label'])
    refs = [e for e in events if e['kind']=='reference' and 0 <= _age(e['date']) <= surveys.MAX_AGE]
    if refs:
        values['refs'] = min(.95,.24+.20*(len(refs)-1)) * (.7+.3*min(1,max(e['quality'] for e in refs)))
        reasons.append(f"被 {len(refs)} 篇综述引用")
    for event in events:
        if event['kind']=='review' and 0 <= _age(event['date']) <= surveys.MAX_AGE:
            values['surveys'] = min(1,.4+event['quality']*.6)
            reasons.append(event['label'])
    count = sum(e['kind']=='list' for e in events)
    if count:
        values['lists'] = min(.60,.18*count)
        reasons.append(f'{count} 份 GitHub 清单收录')
    return values, reasons


def fuse(selected, prefs, index=None):
    """Bounded weighted reciprocal rank fusion. Equal evidence shares one rank."""
    index = index or Index()
    weights = prefs['weights']
    budget = weights['evidence']
    votes, why, ranked = {}, {}, defaultdict(list)
    for p in selected:
        p['evidence'] = index.links(p)
        pick = p['pick']
        if (not budget or not p['evidence'] or p.get('catalog_only') or pick.get('feedback') == -1
                or not set(prefs['topics']).intersection(p['topics'])):
            continue
        values, reasons = channels(p['evidence'], weights)
        if values:
            votes[p['id']] = values
            why[p['id']] = reasons
            for key, quality in values.items():
                ranked[key].append(quality)
    # Freeze direct matches before adding any evidence. A paper cited by multiple
    # personally relevant reviews may use different vocabulary from all of them.
    seed_matches = {p['arxiv']:min(.4,p['pick']['match']) for p in selected
                    if 'surveys' in votes.get(p['id'],{}) and p['pick']['match']>=.05}
    ranks = {}
    for key, values in ranked.items():
        ranks[key] = {}
        for rank, quality in enumerate(sorted(values, reverse=True),1):
            ranks[key].setdefault(quality, rank)
    for p in selected:
        pid, pick = p['id'], p['pick']
        if pid not in votes:
            continue
        support = sum(q*61/(60+ranks[k][q]) for k,q in votes[pid].items())
        bonus = min(1, support) * budget
        before = pick['score'] or 0
        pick['score'] = round(min(100, before+bonus),1)
        pick['sourceStrength'] = {k:round(q,4) for k,q in votes[pid].items()}
        pick['evidenceBonus'] = round(pick['score']-before,1)
        if 'refs' in votes[pid] and pick['match']>=0:
            parents = {e['seed']:seed_matches[e['seed']]*min(1,e['quality']) for e in p['evidence']
                       if e['kind']=='reference' and e['seed'] in seed_matches}
            if len(parents)>=2:
                # One hop, bounded separately from the displayed score, just like saved-text similarity.
                affinity = min(.18, sum(parents.values())/surveys.MAX_SEEDS) * min(1,budget/15)
                pick['citationAffinity'] = round(affinity,4)
                pick['match'] += affinity
                why[pid].append(f'其中 {len(parents)} 篇综述匹配你的兴趣')
        pick['match'] += min(.14,bonus/150)
        pick['available'].append('evidence')
        pos = int(bool(pick.get('search_priority')))
        pick['reasons'][pos:pos] = why[pid]
