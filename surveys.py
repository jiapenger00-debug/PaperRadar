"""One-hop, versioned reference chasing from recent, relevant reviews."""
from collections import Counter
from datetime import date
import json
from math import log1p
import re

from bs4 import BeautifulSoup, SoupStrainer
from requests import RequestException

from aslite import db
from aslite.arxiv import get_response, parse_response
from aslite.net import fetch
from benchmarks import hydrate
import classics
from classics import ARXIV
from discovery import from_arxiv
from interests import alias_pattern

# Public topic query only. Never send a user's interests, history, or notes to a provider.
QUERY = ('(ti:"embodied agents" OR ti:"agentic robotics" OR ti:"robot use" OR ti:"robot policies" '
         'OR ti:"robot learning" OR ti:"agentic robots" OR ti:"vision language action" '
         'OR ti:"embodied intelligence" OR ti:"robotic manipulation" OR ti:"embodied AI") AND '
         '(ti:survey OR abs:"this survey" OR abs:"we survey" OR ti:"systematic review" '
         'OR abs:"the survey" OR abs:"unified overview")')
TITLE = re.compile(r'\b(?:a (?:\w+ ){0,3}survey|survey (?:of|on)|systematic (?:literature )?review|'
                   r'literature review|review of|survey and taxonomy)\b|综述|系统性回顾', re.I)
ABSTRACT = re.compile(r'\b(?:this survey|in this (?:systematic )?review|we (?:systematically )?survey|'
                      r'the survey (?:outlines|reviews|covers)|we present a (?:\w+ ){0,3}survey|'
                      r'this paper provides a unified overview)\b', re.I)
REFERENCE = re.compile(r'(?:arxiv\s*:\s*|10\.48550/arxiv\.|https?://arxiv\.org/(?:abs|pdf|html)/)'
                       r'(\d{4}\.\d{4,5})(?:v\d+)?\b', re.I)
AGENTS = re.compile(r'\b(?:agentic robot\w*|embodied agents?|robot[- ]use|robot agents?|agentic embodied)\b', re.I)
# Curated "surveys and tutorials" sections can mix reviews with demos. Require a second
# signal in the abstract before using a non-survey title as an overview.
SYNTHESIS = re.compile(r'\b(?:we (?:further |systematically )?synthesi[sz]e|we review (?:existing|recent)|'
                       r'(?:provides?|presents?) (?:a |an )?(?:comprehensive |systematic )?overview)\b', re.I)
MAX_SEEDS = 5
MAX_AGE = 365
CURATED_WEIGHT = .23
OPENALEX = 'https://api.openalex.org/works'


def is_review(p):
    return bool(TITLE.search(p['title']) or ABSTRACT.search(p.get('summary', '')))


def discover():
    data = get_response(QUERY, limit=50, timeout=(5, 12))
    for entry in parse_response(data):
        p = from_arxiv(entry)
        if is_review(p):
            yield dict(p, research_backfill=True)


def keywords():
    if db.setting('learn_interests','1') != '1' or db.setting('interest_strength','40') == '0':
        return []
    details = json.loads(db.setting('interest_keyword_details','{}'))
    return [alias_pattern((term, *details.get(term, {}).get('aliases', [])))
            for term in json.loads(db.setting('interest_keywords','[]'))]


def select(papers, topics, patterns=(), review_ids=frozenset()):
    """Popularity relative to age is useful for fresh reviews without a long citation history."""
    selected = []
    today = date.today()
    for p in papers:
        if (not p.get('arxiv') or p.get('catalog_only') or not set(topics).intersection(p['topics'])
                or not re.fullmatch(r'\d{4}\.\d{4,5}', p['arxiv'])):
            continue
        curated = p['arxiv'] in review_ids
        overview = not is_review(p)
        if overview and not (curated and SYNTHESIS.search(p.get('summary',''))):
            continue
        try:
            age = (today-date.fromisoformat(p['date'])).days
        except ValueError:
            continue
        if not 0 <= age <= MAX_AGE:
            continue
        text = p['title'] + ' ' + p.get('summary','')
        popularity = max(log1p(p.get('citations',0)*90/(age+30))/log1p(35),
                         log1p(p.get('votes',0))/log1p(80), log1p(p.get('stars',0))/log1p(500))
        value = (.42 * 2**(-age/155) + .30 * min(1, popularity)
                 + .09 * min(2, len(set(p.get('classics',[]))))
                 + .12 * bool(AGENTS.search(p['title'])) + .26 * any(rx.search(text) for rx in patterns)
                 + CURATED_WEIGHT * curated)
        selected.append(dict(p, quality=round(value,4), curated=curated, overview=overview))
    return sorted(selected, key=lambda p: (p['quality'], p['date'], p['arxiv']), reverse=True)


def _aid(ids):
    match = ARXIV.fullmatch(ids.get('arxiv') or '') or re.fullmatch(
        r'https://doi.org/10\.48550/arxiv\.(\d{4}\.\d{4,5})', ids.get('doi') or '', re.I)
    return match[1] if match else None


def metrics(seeds):
    ids = [p['arxiv'] for p in seeds]
    if not ids:
        return {}
    params = dict(filter='ids.arxiv:' + '|'.join(ids), select='ids,cited_by_count', per_page=len(ids))
    works = fetch(OPENALEX, params=params, timeout=(4, 8)).json()['results']
    found = {}
    for work in works:
        aid = _aid(work['ids'])
        count = work.get('cited_by_count')
        wid = (work['ids'].get('openalex') or '').rsplit('/',1)[-1]
        if aid in ids and type(count) is int and count >= 0 and re.fullmatch('W[0-9]+',wid):
            found[aid] = dict(citations=count, work=wid)
    return found


def daily_metrics(seeds):
    """Do not repeatedly spend anonymous API quota on the same public IDs."""
    today = date.today().isoformat()
    cache = json.loads(db.setting('review_metrics','{}'))
    values = cache.get('values',{}) if cache.get('date')==today else {}
    ids = list(dict.fromkeys(p['arxiv'] for p in seeds))
    missing = [aid for aid in ids if aid not in values]
    if missing:
        rows = metrics([dict(arxiv=aid) for aid in missing])
        values.update({aid:rows.get(aid) for aid in missing})
        db.set_value('review_metrics',json.dumps(dict(date=today,values=values)))
    return {aid:values[aid] for aid in ids if values[aid] is not None}


def bibliography(html, seed, anchors=None):
    # Confine matches to LaTeXML references, not example numbers or links in the body.
    bib = SoupStrainer('li', class_=re.compile(r'(?:^|\s)ltx_bibitem(?:\s|$)'))
    soup = BeautifulSoup(html, 'html.parser', parse_only=bib)
    result = set()
    for li in soup.select('li.ltx_bibitem'):
        content = li.get_text(' ', strip=True) + ' ' + ' '.join(a['href'] for a in li.select('a[href]'))
        ids = set(REFERENCE.findall(content))
        if len(ids) == 1:
            result.update(ids)
            anchor = li.get('id','')
            if anchors is not None and re.fullmatch(r'[A-Za-z][\w.:-]{0,99}',anchor):
                anchors.setdefault(next(iter(ids)),anchor)
    result.discard(seed)
    return sorted(result, reverse=True)[:1200]


def references(seed, anchors=None):
    aid = seed['arxiv']
    suffix = 'v' + str(seed['version']) if seed.get('version') else ''
    try:
        page = fetch('https://arxiv.org/html/' + aid + suffix, timeout=(4, 9))
        if len(page.content) <= 12_000_000:
            refs = bibliography(page.content, aid, anchors)
            if refs:
                return 'arXiv', refs
    except RequestException:
        pass
    if seed.get('work'):
        params = dict(filter='cited_by:' + seed['work'], sort='cited_by_count:desc', per_page=100, select='ids')
        works = fetch(OPENALEX, params=params, timeout=(4, 8)).json()['results']
        refs = {_aid(row['ids']) for row in works} - {None, aid}
        if refs:
            return 'OpenAlex', sorted(refs, reverse=True)
    raise ValueError('未找到带可核对 arXiv 编号的参考文献')


def snapshot():
    return json.loads(db.setting('survey_refs','[]'))


def refresh():
    from picks import settings
    with db.database() as conn:
        papers = [json.loads(row[0]) for row in conn.execute(
            """SELECT meta FROM papers WHERE json_extract(meta,'$.kind')='论文'
               AND json_extract(meta,'$.arxiv') IS NOT NULL AND json_extract(meta,'$.date')>=?""",
            (date.fromordinal(date.today().toordinal()-MAX_AGE).isoformat(),))]
    topics = settings()['topics']
    patterns = keywords()
    review_ids = classics.review_ids()
    candidates = select(papers, topics, patterns, review_ids)[:80]
    if not candidates:
        db.set_value('survey_refs','[]')
        return 0
    old = {r['arxiv']: r for r in snapshot()}
    try:
        signals = daily_metrics(candidates)
    except (RequestException, ValueError, KeyError):
        signals = {}
    for p in candidates:
        aid = p['arxiv']
        previous = old.get(aid, {})
        p.update(signals.get(aid, {k:previous[k] for k in ('citations','work') if k in previous}))
    today = date.today()
    keep, failed = [], 0
    ranked = select(candidates, topics, patterns, review_ids)
    for p in ranked[:MAX_SEEDS]:
        aid = p['arxiv']
        cached = old.get(aid)
        seed = {k:p[k] for k in ('arxiv','title','version','date','quality','work','citations',
                                 'topics','curated','overview') if k in p}
        if (cached and (cached['source']!='arXiv' or 'anchors' in cached)
                and cached.get('version') == seed.get('version')
                and (today-date.fromisoformat(cached['checked'])).days < 7):
            keep.append(dict(cached, **seed))
            continue
        try:
            anchors = {}
            source, refs = references(seed, anchors)
            keep.append(dict(seed, checked=today.isoformat(), source=source, refs=refs,
                             anchors={r:anchors[r] for r in refs if r in anchors}))
        except (RequestException, ValueError, KeyError):
            failed += 1
            if cached:
                keep.append(cached)
    # A changed shortlist should not evict a previously verified, still relevant source
    # just because the new candidate timed out.
    if failed:
        for p in ranked[MAX_SEEDS:]:
            if len(keep)>=MAX_SEEDS:
                break
            if p['arxiv'] in old:
                keep.append(old[p['arxiv']])
    db.set_value('survey_refs', json.dumps(keep))
    if failed:
        raise ValueError(f'{failed} 篇综述的引用暂时不可用，已保留可用结果')
    return len(keep)


def reference_order(seeds, known):
    votes = Counter()
    for refs in {r['arxiv']:set(r['refs']) for r in seeds}.values():
        votes.update(refs)
    return sorted(votes, key=lambda aid: (votes[aid], aid in known, aid), reverse=True)


def works():
    with db.database() as conn:
        known = {r[0] for r in conn.execute("""SELECT json_extract(meta,'$.arxiv') FROM papers
                 WHERE json_extract(meta,'$.classics') IS NOT NULL""")}
    yield from hydrate(reference_order(snapshot(), known), limit=50)
