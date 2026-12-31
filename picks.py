"""Explainable local ranking. Weights are relative to the evidence available."""
from datetime import date, timedelta
import json
from functools import lru_cache
from math import log1p, sqrt

from aslite import db
from discovery import TOPICS, PATTERNS
import similarity
import evidence
from surveys import is_review
from interests import Profile

WEIGHTS = dict(topic=30, org=20, saved=20, community=15, influence=10, artifacts=5, evidence=15)
DEFAULT = dict(weights=WEIGHTS, topics=[t for t in TOPICS if t != '通用 AI'], limit=15)


def settings(data=None):
    if data is None:
        prefs = json.loads(db.setting('picks', json.dumps(DEFAULT)))
        prefs['weights'].setdefault('evidence', WEIGHTS['evidence'])
        return prefs
    weights, topics, limit = (data.get(k) for k in ('weights', 'topics', 'limit'))
    if (not isinstance(weights, dict) or weights.keys() != WEIGHTS.keys()
            or not all(type(n) is int and 0 <= n <= 100 for n in weights.values())
            or not any(weights.values())):
        raise ValueError('权重须为 0 至 100 的整数，至少启用一项')
    if not isinstance(topics, list) or not topics or not all(t in list(TOPICS) for t in topics):
        raise ValueError('请至少选择一个研究方向')
    if type(limit) is not int or not 10 <= limit <= 20:
        raise ValueError('精选数量范围为 10 到 20')
    result = dict(weights=weights, topics=topics, limit=limit)
    db.set_value('picks', json.dumps(result))
    return result


@lru_cache(maxsize=16384)
def topic_hits(topics,title,summary):
    titles = {word.casefold() for t in topics for word in PATTERNS[t].findall(title)}
    hits = titles | {word.casefold() for t in topics for word in PATTERNS[t].findall(summary)}
    return bool(titles),hits


def score(p, prefs, focus, related, peak):
    values, reasons = {}, []
    weights = prefs['weights']

    def add(key, value, reason):
        if weights[key]:
            values[key] = value
            if value:
                reasons.append(reason)

    topics = [t for t in p['topics'] if t in prefs['topics']]
    # A feed category alone is weaker evidence than specific title and abstract matches.
    title_hits,hits = topic_hits(tuple(topics),p['title'],p['summary'])
    strength = (.48 + .22 * bool(title_hits) + .04 * min(5,len(hits)) +
                .06 * min(1,len(topics)-1)) if topics else 0
    detail = ' · ' + ', '.join(sorted(hits)[:3]) if hits else ''
    add('topic', strength, ' / '.join(topics) + detail)
    orgs = sorted(focus.intersection(p['orgs']))
    if focus and p['orgs']:
        add('org', int(bool(orgs)), '重点机构 ' + ' / '.join(orgs[:2]))
    if peak and p['id'] in related:
        strength, words = related[p['id']]
        add('saved', strength / peak, '收藏相似 · ' + ' / '.join(words))
    popularity = [min(1, log1p(p[k]) / log1p(cap)) for k, cap in
                  [('votes', 100), ('stars', 1000)] if k in p]
    if popularity:
        add('community', max(popularity), '社区关注')
    if 'citations' in p or p.get('venue'):
        influence = min(1, log1p(p.get('citations', 0)) / log1p(100))
        add('influence', max(influence, .5 if p.get('venue') else 0), '发表 / 引用')
    resources = set(p['links'].values()).intersection({'代码', '模型'})
    add('artifacts', int(bool(resources)), '提供' + '和'.join(sorted(resources)))
    total = sum(weights[k] for k in values)
    value = sum(weights[k] * v for k, v in values.items())
    p['pick'] = dict(score=round(100 * value / total, 1) if total else None,
                     reasons=reasons, available=list(values))


def diversify(selected, limit, personal, week, reserved, budget=15):
    """MMR on the shortlist. Protect search selections, official reports and date windows."""
    if not any('evidence' in p['pick']['available'] for p in selected):
        return
    fixed = [p for p in selected if p['pick'].get('search_priority') or p['id'] in reserved]
    if len(fixed) >= limit:
        return
    # Do not let the initial text-match ranking permanently exclude a consensus
    # result. Give each source a small independent shortlist, without reserving slots.
    remaining = selected[len(fixed):]
    pool = remaining[:120]
    included = {p['id'] for p in pool}
    for channel in ('board','refs','surveys','lists'):
        def quality(p):
            return p['pick'].get('sourceStrength',{}).get(channel,0)
        extra = sorted((p for p in remaining if quality(p)),key=quality,reverse=True)[:10]
        for p in extra:
            if p['id'] not in included:
                included.add(p['id'])
                pool.append(p)
    if len(pool)<2:
        return
    chosen = fixed[:]
    peak = max(.25, max(p['pick']['match'] for p in pool))
    terms = {p['id']:set(similarity.tokens(p['title'])) for p in pool+fixed}
    teams = {p['id']:set(p['orgs']) | {e['team'] for e in p['evidence'] if e.get('team')}
             for p in pool+fixed}
    seen, coverage = set(), {}
    for p in pool+fixed:
        pid = p['id']
        types = {e['kind'] for e in p['evidence']}
        values = p['pick'].get('sourceStrength',{})
        gains = coverage[pid] = {}
        if 'board' in values and types.intersection({'model','family'}):
            gains['board'] = .18 * values['board']
        if 'refs' in values and 'review' not in types and not is_review(p) and sum(
                e['kind']=='reference' for e in p['evidence'])>=2:
            gains['refs'] = .32 * values['refs']
        if 'surveys' in values:
            gains['surveys'] = .12 * values['surveys']
    redundant = {p['id']:0 for p in pool}

    def remember(p):
        pid = p['id']
        seen.update(coverage[pid])
        for row in pool:
            other = row['id']
            overlap = len(terms[pid] & terms[other]) / max(1,len(terms[pid] | terms[other]))
            duplicate = .23 * overlap + .08 * bool(teams[pid] & teams[other])
            redundant[other] = max(redundant[other], duplicate)

    for paper in fixed:
        remember(paper)
    while pool and len(chosen) < limit:
        reviews = sum(bool(p['pick'].get('survey')) for p in chosen)

        def priority(p):
            pick, pid = p['pick'], p['id']
            fraction = .58 if personal else .12
            relevance = (1-fraction)*(pick['score'] or 0)/100 + fraction*pick['match']/peak
            gain = max((v for k,v in coverage[pid].items() if k not in seen),default=0)
            relevance += min(1,budget/15) * gain
            if pick.get('survey'):
                relevance += .07 if reviews < 3 else -.16
            return (personal or p['date']>=week, bool(pick.get('survey')) and reviews==0,
                    relevance-redundant[pid])

        best = max(pool,key=priority)
        pool.remove(best)
        chosen.append(best)
        remember(best)
    promoted = {p['id'] for p in chosen}
    selected[:] = chosen + [p for p in selected if p['id'] not in promoted]


def rank(library, selected, focus, daily, personal=False, index=None):
    prefs = settings()
    today = date.today()
    if daily:
        cutoff = (today - timedelta(days=29)).isoformat()
        selected[:] = [p for p in selected if cutoff <= p['date'] <= today.isoformat()
                       and not p['read'] and not p.get('catalog_only')]
    related = {}
    saved_count = 0
    if prefs['weights']['saved']:
        records = tuple((p['id'], p['title'], p['summary'], p['saved']) for p in library)
        saved_count = sum(bool(saved) for _, _, _, saved in records)
        related = similarity.scores(records)
    peak = max((v for v, _ in related.values()), default=0)
    index = index or evidence.Index()
    follow_teams = prefs['weights']['evidence'] and prefs['weights']['org']
    profile = Profile(library, team_lookup=index.traced_teams if follow_teams else None)
    curated = {r['arxiv'] for r in index.reviews if r.get('curated')} if prefs['weights']['evidence'] else set()
    if daily or personal:
        selected[:] = [p for p in selected if profile.votes.get(p['id'])!=-1]
    for p in selected:
        score(p, prefs, focus, related, peak)
        profile.apply(p)
        match = p['pick'].get('affinity',0)
        if saved_count:
            similarity_sum, _ = related.get(p['id'], (0, []))
            # Keep real text overlap in the sort key even when the learned profile has other interests.
            weight = min(1.5, prefs['weights']['saved'] / 20)
            match += weight * min(1, similarity_sum / sqrt(saved_count))
        p['pick']['match'] = match
        followed = p.get('arxiv') in curated and bool(set(prefs['topics']).intersection(p['topics']))
        if (personal or daily) and profile.prefer_surveys and (match>=.05 or followed) and is_review(p):
            p['pick']['survey']=True
            p['pick']['reasons'].insert(0,'综述优先')
    evidence.fuse(selected, prefs, index)
    week = (today - timedelta(days=6)).isoformat()
    selected.sort(key=lambda p: (p['pick'].get('feedback')!=-1,p['pick'].get('search_priority',0),
                                 daily and p['date'] >= week,
                                 p['pick'].get('survey',False),
                                 int(20*p['pick']['match']) if personal else 0,
                                 p['pick']['score'] if p['pick']['score'] is not None else -1,
                                 len(p['pick']['available']), p['date'], p['id']), reverse=True)
    featured_ids = set()
    if daily:
        # First-party reports can predate indexing by days and may never have an arXiv ID.
        # Reserve at most two slots, respecting disabled signals and topic preferences.
        if prefs['weights']['org']:
            recent = (today - timedelta(days=13)).isoformat()
            featured = [p for p in selected if p['date'] >= recent and p['kind']=='技术报告'
                        and focus.intersection(p['orgs']) and '官方 PDF' in p['links'].values()
                        and (not prefs['weights']['topic'] or set(prefs['topics']).intersection(p['topics']))][:2]
            for paper in featured:
                paper['pick']['reasons'].insert(0,'近期官方报告')
            featured_ids = {p['id'] for p in featured}
            selected.sort(key=lambda p: (not p['pick'].get('search_priority'),p['id'] not in featured_ids))
    if daily or personal:
        diversify(selected, prefs['limit'] if daily else 15, personal, week, featured_ids,prefs['weights']['evidence'])
    if daily:
        del selected[prefs['limit']:]
