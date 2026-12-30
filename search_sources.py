"""Adapters for public metadata. No private keys, note bodies or arbitrary URL fetches."""
import json
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
import feedparser

from aslite import db
from aslite.net import fetch
from discovery import clean, item, online_search, search_text
from institutions import INSTITUTIONS

TERMS = {'具身智能':'embodied AI','具身':'embodied','大模型':'large language model',
         '机器人':'robot','推理优化':'inference optimization','训练优化':'training efficiency',
         '灵巧手':'dexterous hand','多模态':'multimodal','智能体':'agent','量化':'quantization',
         '视觉语言大模型':'vision language model','推理加速':'inference acceleration',
         '强化学习':'reinforcement learning','算法':'algorithm','自动驾驶':'autonomous driving',
         '综述':'survey','文献回顾':'literature review'}
for line in db.resource('glossary.txt').read_text('utf8').splitlines():
    if ' = ' in line:
        en, zh = line.split(' = ', 1)
        TERMS.setdefault(zh.strip().replace(' ', ''), en.strip())
TERMS = {zh.casefold():en for zh,en in TERMS.items() if zh}
CHINESE = re.compile('|'.join(map(re.escape,sorted(TERMS,key=len,reverse=True))),re.I)
AID = re.compile(r'\d{4}\.\d{4,5}')
DOI = re.compile(r'10\.\d{4,9}/\S+',re.I)
TIMEOUT = (4, 7)


def expand(q):
    text = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', q, flags=re.I)
    text = re.sub(r'^https?://(?:www\.)?github\.com/([^/]+/[^/]+).*', r'\1', text, flags=re.I)
    if re.fullmatch(r'(?:(?:https?://)?arxiv\.org/(?:abs|pdf)/|arxiv:\s*)?\d{4}\.\d{4,5}(?:v\d+)?(?:\.pdf)?',text,re.I):
        return AID.search(text)[0]
    if re.search(r'[\u3400-\u9fff]',text):
        text = re.sub(r'(?i)KV\s+缓存','KV缓存',text)
        text = CHINESE.sub(lambda m:' '+TERMS[m[0].casefold()]+' ',text)
        text = re.sub(r'帮我|搜索|查找|相关|论文|代码仓?库?|官网|发布页|项目页|的', ' ',text)
    return clean(text) or q


def url(value):
    if not isinstance(value,str) or len(value)>2048 or re.search(r'[\s\\\x00-\x1f]',value):
        return ''
    try:
        u = urlsplit(value)
        if u.scheme in ('http','https') and u.hostname and not u.username and not u.password and u.port in (None,80,443):
            return value
    except ValueError:
        pass
    return ''


def plain(s):
    return clean(BeautifulSoup(s or '', 'html.parser').get_text(' ',strip=True))[:5000]


def number(p, key, n):
    if type(n) is int and 0 <= n <= 10**12:
        p[key] = n


def request(endpoint, **params):
    return fetch(endpoint,params=params,timeout=TIMEOUT).json()


def by_arxiv(q):
    return online_search(q,limit=15,timeout=TIMEOUT)


def huggingface(q):
    rows = request('https://huggingface.co/api/papers/search',q=q,limit=12)
    for result in rows[:12]:
        row = result.get('paper',result)
        aid = row.get('id','')
        if not AID.fullmatch(aid) or not row.get('title'):
            continue
        p = item(row['title'],'https://arxiv.org/abs/'+aid,row.get('publishedAt') or '', '论文',
                 summary=row.get('summary'),arxiv=aid,
                 authors=', '.join(a.get('name','') for a in row.get('authors',[])))
        for k,label in [('githubRepo','代码'),('projectPage','项目')]:
            link = url(row.get(k))
            if link:
                p['links'][link] = label
        p['links']['https://huggingface.co/papers/'+aid] = 'HF Papers'
        number(p,'votes',row.get('upvotes'))
        number(p,'stars',row.get('githubStars'))
        yield p


def github(q):
    query = q if not re.fullmatch(r'[\w.-]+/[\w.-]+',q) else 'repo:'+q
    rows = request('https://api.github.com/search/repositories',q=query,per_page=12)
    for repo in rows['items'][:12]:
        name = repo.get('full_name','')
        if not re.fullmatch(r'[\w.-]+/[\w.-]+',name):
            continue
        p = item(name,'https://github.com/'+name,repo.get('created_at') or '','代码',
                 summary=repo.get('description'),categories=repo.get('topics',[])[:6],
                 authors=repo.get('language') or '')
        number(p,'stars',repo.get('stargazers_count'))
        page = url(repo.get('homepage'))
        if page and urlsplit(page).hostname!='github.com':
            p['links'][page]='项目'
        yield p


def paper(title,link,stamp,authors,doi,summary,venue,cites):
    doi = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', doi or '',flags=re.I)
    doi = doi if DOI.fullmatch(doi) and url('https://doi.org/'+doi) else ''
    link = url(link) or ('https://doi.org/'+doi if doi else '')
    if not title or not link:
        return
    p = item(title,link,stamp or '', '论文',authors=authors,summary=summary,doi=doi,venue=venue or '')
    number(p,'citations',cites)
    if doi:
        p['links']['https://doi.org/'+doi]='DOI'
    match = re.fullmatch(r'10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?',doi,re.I)
    if match:
        p['arxiv']=match[1]
        p['links']['https://arxiv.org/abs/'+match[1]]='arXiv'
    return p


def openalex(q):
    params = {'filter':'doi:'+q} if DOI.fullmatch(q) else {'search':q}
    rows = request('https://api.openalex.org/works',per_page=12,**params)
    for r in rows['results'][:12]:
        loc = r.get('primary_location') or {}
        source = loc.get('source') or {}
        people = r.get('authorships') or []
        words = r.get('abstract_inverted_index') or {}
        abstract = ' '.join(w for _,w in sorted((i,w) for w,indices in words.items() for i in indices if i<800))
        p = paper(r.get('title'),loc.get('landing_page_url') or r.get('id'),r.get('publication_date'),
                  ', '.join((a.get('author') or {}).get('display_name') or '' for a in people[:30]),
                  r.get('doi'),abstract,source.get('display_name'),r.get('cited_by_count'))
        if p:
            p['orgs']=list(dict.fromkeys(i['display_name'] for a in people for i in a.get('institutions',[])
                                          if i.get('display_name')))[:12]
            oa = url((r.get('open_access') or {}).get('oa_url'))
            if oa and oa not in p['links']:
                p['links'][oa]='开放获取'
            yield p


def crossref(q):
    params = {'filter':'doi:'+q} if DOI.fullmatch(q) else {'query.bibliographic':q}
    data = request('https://api.crossref.org/works',rows=10,**params)
    for r in data['message']['items'][:10]:
        parts = r.get('published',{}).get('date-parts',[[]])[0]
        date = '-'.join(str(v).zfill(2) for v in parts if v)
        names = [clean(a.get('given','')+' '+a.get('family','')) or a.get('name','') for a in r.get('author',[])[:30]]
        p = paper((r.get('title') or [''])[0],r.get('URL'),date,', '.join(names),r.get('DOI'),
                  plain(r.get('abstract')),(r.get('container-title') or [''])[0],r.get('is-referenced-by-count'))
        if p:
            yield p


def matches(q,text):
    words = re.findall(r'[\w.]+',search_text(q))
    corpus = search_text(text)
    return bool(words) and all(w in corpus for w in words)


def web(q):
    r = fetch('https://www.bing.com/search',params={'q':q,'format':'rss'},timeout=TIMEOUT)
    rss = feedparser.parse(r.content)
    if not rss.version:
        raise ValueError('RSS unavailable')
    for result in rss.entries[:15]:
        name,link = result.get('title',''),url(result.get('link'))
        if not name or not link or not matches(q,name+' '+link):
            continue
        if urlsplit(link).hostname in ('github.com','arxiv.org','www.bing.com'):
            continue
        yield item(name,link,'','网页',summary=plain(result.get('summary'))[:500])


def local(q):
    import evidence
    index = evidence.Index()
    review_query = evidence.ReviewQuery(q,index)
    queries = {q,expand(q)}
    ranked = []
    with db.database() as conn:
        for row in conn.execute('SELECT id,meta FROM papers'):
            p = json.loads(row['meta'])
            if review_query.active:
                score, _ = review_query.match(p,index.links(p))
                if score:
                    ranked.append((score,p['date'],dict(p,_pid=row['id'])))
                continue
            title = ' '.join([p['title'], *p.get('shortnames',[]),*p['orgs']])
            text = ' '.join([title,p['summary'],p['authors'],*p['topics'],*p['links'],
                             evidence.link_text(index.links(p))])
            if any(matches(s,text) for s in queries):
                p['_pid']=row['id']
                score = max(int(matches(s,title))+int(matches(s,p['title'])) for s in queries)
                ranked.append((score,p['date'],p))
    for org in INSTITUTIONS:
        if any(matches(s,org['name']) for s in queries) and url(org.get('home')):
            ranked.append((2,'',item(org['name'],org['home'],'','机构主页')))
    return [p for _,_,p in sorted(ranked,key=lambda x:x[:2],reverse=True)[:32]]


SOURCES = {'local':('文库与机构',local),'hf':('HF Papers',huggingface),'openalex':('OpenAlex',openalex),
           'github':('GitHub',github),'arxiv':('arXiv',by_arxiv),'crossref':('Crossref',crossref),
           'web':('Bing 网页',web)}
