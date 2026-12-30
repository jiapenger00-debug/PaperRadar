"""arXiv discovery, local ranking and preview retrieval."""
import json
import re
import threading
import time
import unicodedata
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from aslite.arxiv import get_response, parse_response
from aslite.db import resource, THUMBS, open_atomic
from aslite.net import fetch

TOPICS = json.loads(resource('topics.json').read_text('utf-8'))
PATTERNS = {
    name: re.compile('|'.join(r'\b' + re.escape(k) + (r'\b' if len(k) <= 5 else '')
                             for k in spec['keywords']), re.I)
    for name, spec in TOPICS.items()
}


def clean(value):
    return ' '.join((value or '').split())


def item(title, url, date, kind, org='', summary='', topics=(), authors='', categories=(), **extra):
    title, summary = clean(title), clean(summary)
    matches = [n for n, pattern in PATTERNS.items() if pattern.search(title)]
    matches += list(topics)
    matches += [n for n, pattern in PATTERNS.items() if n != '通用 AI' and pattern.search(summary)]
    tags = list(dict.fromkeys(matches))
    if len(tags) > 1 and '通用 AI' in tags:
        tags.remove('通用 AI')
    return dict(title=title, date=date[:10], kind=kind, summary=summary, authors=authors,
                categories=list(categories), topics=tags or ['通用 AI'], orgs=[org] if org else [],
                links={url: 'arXiv' if extra.get('arxiv') else kind}, **extra)


def from_arxiv(entry, topic=''):
    aid = entry['_id']
    categories = [t['term'] for t in entry.get('tags', [])]
    tags = [topic] if topic else []
    if 'cs.RO' in categories:
        tags.append('具身智能')
    authors = ', '.join(a['name'] for a in entry.get('authors', []))
    p = item(entry['title'], 'https://arxiv.org/abs/' + aid, entry['published'], '论文',
             summary=entry.get('summary'), topics=tags, authors=authors, categories=categories,
             arxiv=aid, version=entry['_version'], doi=entry.get('arxiv_doi', ''))
    for author in entry.get('authors', []):
        affiliation = author.get('arxiv_affiliation')
        if affiliation and affiliation not in p['orgs']:
            p['orgs'].append(affiliation)
    return p


def recent(topic, start=0, days=''):
    query = TOPICS[topic]['query']
    query = re.sub(r'ti:([\w]+-[\w-]+)', lambda m: 'ti:"' + m[1].replace('-', ' ') + '"', query)
    if days:
        query = f'({query}) AND submittedDate:[{days}]'
    response = get_response(query, start, 100, timeout=(5, 15 if days else 8))
    return [from_arxiv(e, topic) for e in parse_response(response)]


def announcement_topics():
    """Parse a single official CS bulletin if the query service is unavailable."""
    page = fetch('https://arxiv.org/list/cs/new?show=2000', timeout=(5, 12))
    soup = BeautifulSoup(page.content, 'html.parser')
    header = soup.find('h3', string=re.compile('Showing new listings'))
    if not header:
        raise ValueError('无法读取 arXiv 公告日期')
    stamp = parsedate_to_datetime(header.get_text(strip=True).split(', ')[-1] + ' 00:00:00 GMT')
    groups = {t: [] for t in TOPICS}
    for section in soup.find_all('dl', id='articles'):
        title = section.find('h3')
        if not title or 'Replacement submissions' in title.get_text():
            continue
        for row in section.find_all('dt'):
            anchor = row.find('a', title='Abstract')
            details = row.find_next_sibling('dd')
            if not anchor or not details:
                continue
            aid = anchor['href'].split('/abs/')[-1]
            if not re.fullmatch(r'\d{4}\.\d{4,5}', aid):
                continue
            name = clean(details.find(class_='list-title').get_text()).removeprefix('Title:').strip()
            categories = re.findall(r'cs\.[A-Z]{2}', details.find(class_='list-subjects').get_text())
            topics = [key for key, pattern in PATTERNS.items() if pattern.search(name)]
            if 'cs.RO' in categories and '具身智能' not in topics:
                topics.append('具身智能')
            if not topics:
                continue
            abstract = details.find('p')
            authors = ', '.join(a.get_text(strip=True) for a in details.find(class_='list-authors').find_all('a'))
            paper = item(name, 'https://arxiv.org/abs/' + aid, stamp.date().isoformat(), '论文',
                         summary=abstract.get_text() if abstract else '', topics=topics, authors=authors,
                         categories=categories, arxiv=aid, version=0, announcement=True)
            for topic in topics:
                groups[topic].append(paper)
    if not any(groups.values()):
        raise ValueError('arXiv 新论文列表暂无匹配结果')
    return groups


def online_search(text, limit=50, timeout=(6, 18)):
    match = re.fullmatch(r'(?:(?:https?://)?arxiv\.org/(?:abs|pdf)/|arxiv:\s*)?'
                         r'(\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?(?:\.pdf)?', text, re.I)
    if match:
        response = get_response('', ids=[match[1]],timeout=timeout)
    else:
        text = ' '.join(TOPICS.get(text, {}).get('query', '').split()) or text
        if not re.search(r'\b(?:ti|abs|au|cat|all|id):', text):
            terms = re.findall(r'"[^"]+"|[\w.-]+', text)
            if not terms:
                raise ValueError('请输入关键词或 arXiv 编号')
            text = ' AND '.join(f'all:{t}' for t in terms)
        response = get_response(text, limit=limit, sort='relevance',timeout=timeout)
    return [from_arxiv(e) for e in parse_response(response)]


def daily_papers():
    records = fetch('https://huggingface.co/api/daily_papers', params={'limit': 50}).json()
    for row in records:
        entry = row['paper']
        aid = entry['id']
        if not re.fullmatch(r'\d{4}\.\d{4,5}', aid):
            continue
        authors = ', '.join(a.get('name', '') for a in entry.get('authors', []))
        p = item(entry['title'], 'https://arxiv.org/abs/' + aid, entry['publishedAt'], '论文',
                 summary=entry.get('summary'), authors=authors, arxiv=aid, thumbnail=row.get('thumbnail'))
        for key, field in [('upvotes', 'votes'), ('githubStars', 'stars')]:
            value = entry.get(key)
            if type(value) is int and value >= 0:
                p[field] = value
        for key, label in [('githubRepo', '代码'), ('projectPage', '项目')]:
            link = entry.get(key)
            if link and link.startswith('https://'):
                p['links'][link] = label
        yield p


def search_text(value):
    """Match model names in plain text, Unicode subscripts and arXiv math."""
    value = unicodedata.normalize('NFKC', value).casefold()
    return re.sub(r'(?<![a-z0-9])(?:π|\\?pi)[\s_\-{]*(\d+(?:\.\d+)?)\}?',
                  r'pi\1', value)


def search_rank(p, terms, source_text=''):
    """Field weighting adapted from arxiv-sanity-lite/serve.py search_rank."""
    if not terms:
        return 0
    aliases = [search_text(name.replace('$', '')) for name in p.get('shortnames', [])]
    title = ' '.join([search_text(p['title']), *aliases])
    authors = (p['authors'] + ' ' + ' '.join(p['orgs'])).lower()
    text = search_text(' '.join([p['summary'], p['note'], p.get('arxiv', ''), *p['categories'], *p['topics']]))
    score = 30 if ' '.join(terms) in aliases else 0
    source_text = search_text(source_text)
    for term in terms:
        weight = 20 * (term in title) + 10 * (term in authors) + min(3, text.count(term))
        if not weight and term in source_text:
            weight = .5
        if not weight:
            return 0
        score += weight
    return score


_preview_lock = threading.Lock()
_next_preview = 0


def preview(p):
    """Cache the first actual figure from the arXiv HTML edition, when available."""
    global _next_preview
    aid = p.get('arxiv')
    if not aid:
        return
    path = THUMBS / f"{p['id']}.img"
    if path.exists():
        return path
    if p.get('thumbnail') and urlsplit(p['thumbnail']).hostname == 'cdn-thumbnails.huggingface.co':
        url = p['thumbnail']
    else:
        with _preview_lock:
            if path.exists():
                return path
            time.sleep(max(0, _next_preview - time.monotonic()))
            _next_preview = time.monotonic() + 3.2
            suffix = 'v' + str(p['version']) if p.get('version') else ''
            page = fetch('https://arxiv.org/html/' + aid + suffix, timeout=(5, 10))
        soup = BeautifulSoup(page.content, 'html.parser')
        img = soup.select_one('figure.ltx_figure img[src]')
        if not img:
            return
        url = urljoin(page.url, img['src'])
        if urlsplit(url).hostname != 'arxiv.org' or not url.startswith('https://arxiv.org/html/'):
            return
    data = fetch(url, timeout=(5, 12)).content
    if not data.startswith((b'\x89PNG', b'\xff\xd8', b'RIFF')) or len(data) > 6000000:
        return
    with open_atomic(path) as f:
        f.write(data)
    return path
