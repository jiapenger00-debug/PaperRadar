"""Collect primary sources. A mention in an abstract is never treated as authorship."""
import json
import re
import time
from datetime import datetime
from urllib.parse import urljoin, urlsplit

import feedparser
from bs4 import BeautifulSoup

from aslite.db import resource
from aslite import db
from aslite.net import fetch
from discovery import clean, item, from_arxiv
from aslite.arxiv import get_response, parse_response

INSTITUTIONS = json.loads(resource('institutions.json').read_text('utf-8'))
CHANNELS = {'github': 'GitHub', 'releases': 'Releases', 'rss': 'RSS',
            'models': 'Hugging Face', 'selector': '官网', 'research': '研究发布'}


def focused_orgs(sources):
    chosen = db.setting('focus_orgs')
    names = set(json.loads(chosen)) if chosen else {org['name'] for org in INSTITUTIONS}
    return {name for name in names if sources.get(name, {}).get('enabled', 1)}


def paper_affiliations():
    """Additional selectable institutions from the library's actual author metadata."""
    tracked = {org['name'] for org in INSTITUTIONS}
    with db.database() as conn:
        rows = conn.execute("""
            SELECT org.value AS name, count(*) AS papers
            FROM papers, json_each(papers.meta,'$.orgs') AS org
            WHERE json_extract(meta,'$.kind')='论文'
            GROUP BY org.value ORDER BY papers DESC, org.value COLLATE NOCASE
        """)
        return {r['name']: r['papers'] for r in rows if r['name'] and r['name'] not in tracked}


def publication_source(paper):
    """Use the release link itself, even when a report has merged with arXiv."""
    for label, channel in [('官方 PDF', '官方报告'), ('研究动态', '机构官网'),
                           ('模型', 'Hugging Face'), ('版本发布', 'GitHub Releases')]:
        for url, kind in paper['links'].items():
            if kind == label:
                return {'channel': channel, 'url': url}
    for org in INSTITUTIONS:
        if org['name'] not in paper['orgs'] or not org.get('github'):
            continue
        prefix = 'https://github.com/' + org['github'].lower() + '/'
        for url in paper['links']:
            if url.lower().startswith(prefix):
                return {'channel': 'GitHub', 'url': url}
    if paper.get('arxiv'):
        return {'channel': 'arXiv', 'url': 'https://arxiv.org/abs/' + paper['arxiv']}
    return {'channel': '原文', 'url': next(iter(paper['links']))}


def reference_papers(enabled):
    """Link selected technical reports to the teams that published them."""
    references = {
        '2410.24164': ('Physical Intelligence', 'https://www.pi.website/blog/pi0'),
        '2503.14734': ('NVIDIA Research', 'https://github.com/NVIDIA/Isaac-GR00T'),
        '2502.13923': ('阿里 Qwen', 'https://github.com/QwenLM/Qwen2.5-VL'),
        '2412.19437': ('DeepSeek', 'https://github.com/deepseek-ai/DeepSeek-V3'),
        '2307.15818': ('Google DeepMind', 'https://robotics-transformer2.github.io/'),
    }
    ids = []
    with db.database() as conn:
        for aid, (org, link) in references.items():
            if org not in enabled:
                continue
            row = conn.execute('SELECT meta FROM aliases JOIN papers ON paper=id WHERE key=?',
                               ('arxiv:' + aid,)).fetchone()
            if row and link in json.loads(row['meta'])['links']:
                yield json.loads(row['meta'])
            else:
                ids.append(aid)
        linked = conn.execute("SELECT meta FROM papers WHERE json_extract(meta,'$.kind')='代码' "
                              "AND json_extract(meta,'$.arxiv') IS NOT NULL")
        for row in linked:
            entry = json.loads(row['meta'])
            if set(enabled).intersection(entry['orgs']):
                ids.append(entry['arxiv'])
    if ids:
        for entry in parse_response(get_response('', ids=ids[:50], timeout=(5, 8))):
            p = from_arxiv(entry)
            if p['arxiv'] in references:
                name, url = references[p['arxiv']]
                p['orgs'] = [name]
                p['links'][url] = '项目'
            yield p


def web_entries(org):
    html = BeautifulSoup(fetch(org['home']).content, 'html.parser')
    seen = set()
    for a in html.select(org['selector']):
        href = urljoin(org['home'], a['href'])
        if href in seen or urlsplit(href).hostname != urlsplit(org['home']).hostname:
            continue
        heading = a.select_one('h1,h2,h3,h4')
        title = clean((heading or a).get_text(' ', strip=True))
        if len(title) < 12:
            continue
        stamp = a.select_one('time[datetime]')
        if stamp:
            published = stamp['datetime'][:10]
        else:
            month = re.search(r'/(\d{4}-\d\d)_', href)
            published = month[1] if month else ''
            if 'anthropic.com' in href:
                match = re.search(r'[A-Z][a-z]{2} \d{1,2}, 20\d{2}', a.parent.parent.get_text(' ', strip=True)[:100])
                if match:
                    published = datetime.strptime(match[0], '%b %d, %Y').date().isoformat()
        seen.add(href)
        yield title, href, published, '研究动态', ''
        if len(seen) >= 20:
            break


def rss_entries(url):
    for e in feedparser.parse(fetch(url).content).entries[:40]:
        if not e.get('link', '').startswith(('https://', 'http://')):
            continue
        if 'openai.com' in url and not re.search(
                r'research|publication|engineering|science|model|safety|technical|system card|training',
                e.get('category', '') + ' ' + e.title, re.I):
            continue
        stamp = e.get('published_parsed') or e.get('updated_parsed')
        published = time.strftime('%Y-%m-%d', stamp) if stamp else ''
        summary = BeautifulSoup(e.get('summary', ''), 'html.parser').get_text(' ', strip=True)
        yield e.title, e.link, published, '研究动态', summary[:1800]


def model_entries(author):
    params = {'author': author, 'limit': 12, 'sort': 'createdAt', 'direction': -1}
    for m in fetch('https://huggingface.co/api/models', params=params).json():
        desc = ' · '.join(m.get('tags', [])[:6])
        yield m['id'], 'https://huggingface.co/' + m['id'], m['createdAt'], '模型', desc


def github_entries(name, releases=False):
    api = 'https://api.github.com/'
    if releases:
        for r in fetch(api + 'repos/' + name + '/releases?per_page=10').json():
            if not r.get('draft') and not r.get('prerelease'):
                yield (name.split('/')[-1] + ' ' + r['tag_name'], r['html_url'],
                       r['published_at'], '版本发布', (r['body'] or '')[:2400])
    else:
        repos = fetch(api + 'orgs/' + name + '/repos?sort=created&per_page=40').json()
        for r in repos:
            if not r['fork'] and r['name'] != '.github':
                yield r['full_name'], r['html_url'], r['created_at'], '代码', r['description'] or ''


def collect(org, channel):
    if channel == 'research':
        from pi_research import research_entries
        return research_entries(org)
    value = org[channel]
    readers = {'github': lambda: github_entries(value), 'releases': lambda: github_entries(value, True),
               'selector': lambda: web_entries(org), 'rss': lambda: rss_entries(value),
               'models': lambda: model_entries(value)}
    results = []
    for title, url, published, kind, summary in readers[channel]():
        if not url.startswith(('https://', 'http://')):
            continue
        extras = [org['topic']] if org.get('topic') else []
        record = item(title, url, published, kind, org['name'], summary, extras)
        if kind == '代码':
            match = re.search(r'arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})', summary)
            if match:
                record['arxiv'] = match[1]
                record['links']['https://arxiv.org/abs/' + match[1]] = 'arXiv'
        results.append(record)
    if not results:
        raise ValueError('未解析到条目，请检查来源页面')
    return results


def affiliations(records):
    """Match exact arXiv IDs only. Repository names are not publication venues."""
    by_id = {p['arxiv']: p for p in records if p.get('arxiv')}
    ids = list(by_id)
    for start in range(0, len(ids), 40):
        params = {'filter': 'ids.arxiv:' + '|'.join(ids[start:start + 40]),
                  'select': 'ids,authorships,cited_by_count,primary_location', 'per_page': '50'}
        data = fetch('https://api.openalex.org/works', params=params).json()
        for work in data['results']:
            aid = (work['ids'].get('arxiv') or '').rsplit('/', 1)[-1]
            if aid not in by_id:
                continue
            p = by_id[aid].copy()
            names = [org['display_name'] for author in work['authorships']
                     for org in author['institutions'] if org.get('display_name')]
            p['orgs'] = list(dict.fromkeys(p['orgs'] + names))
            citations = work.get('cited_by_count')
            if type(citations) is int and citations >= 0:
                p['citations'] = citations
            source = (work.get('primary_location') or {}).get('source') or {}
            if source.get('type') in ('journal', 'conference') and source.get('display_name'):
                p['venue'] = source['display_name']
            yield p
