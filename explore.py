"""Progressive multi-source search with bounded, short-lived server-side results."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from flask import Blueprint, abort, jsonify, render_template, request
import requests

from aslite import db
from discovery import item, search_text
from search_sources import SOURCES, expand, matches, url
from interests import record, remember_search

explore = Blueprint('explore',__name__)
_pool = ThreadPoolExecutor(max_workers=10,thread_name_prefix='search')
_jobs = {}
_lock = threading.Lock()


def category(p):
    return 'paper' if p['kind'] in ('论文','技术报告') else 'code' if p['kind']=='代码' else 'page'


def canonical(link):
    s = urlsplit(link)
    path = s.path.rstrip('/')
    if s.hostname=='github.com':
        path = path.removesuffix('.git').lower()
    return (s.hostname or '')+path+('?'+s.query if s.query else '')


def identities(p):
    if category(p)=='paper':
        if p.get('arxiv'):
            yield 'arxiv:'+p['arxiv']
        if p.get('doi'):
            yield 'doi:'+p['doi'].lower()
        t = re.sub(r'[\W_]+','',search_text(p['title']))
        if len(t)>=25:
            yield 'title:'+t
    yield category(p)+':'+canonical(next(iter(p['links'])))


def resources(p):
    yield p
    for link,label in p['links'].items():
        if label not in ('代码','项目','研究动态','项目页'):
            continue
        if link==next(iter(p['links'])) and category(p)!='paper':
            continue
        if label=='代码':
            repo = urlsplit(link).path.strip('/')
            if not repo:
                continue
            extra = item(repo,link,'','代码',summary='关联论文 · '+p['title'])
            if 'stars' in p:
                extra['stars']=p['stars']
            yield extra
        else:
            yield item(p['title'],link,'','项目页',summary='来自 '+p['title'])


def merge_results(q,batches):
    # Fuse by reciprocal rank. Each source votes at most once for each distinct record.
    lookup,groups = {},[]
    weights={'local':1.16,'hf':1.06,'web':.63,'crossref':.87}
    for source,records in batches.items():
        for i,record in enumerate(records):
            for p in resources(record):
                keys = list(identities(p))
                group = next((lookup[k] for k in keys if k in lookup and
                              not any(p.get(a) and lookup[k]['p'].get(a) and p[a].lower()!=lookup[k]['p'][a].lower()
                                      for a in ('arxiv','doi') if k.startswith('title:') or a=='arxiv')),None)
                if group is None:
                    key=hashlib.sha256(keys[0].encode()).hexdigest()[:24]
                    group=dict(p=p,key=key,via=[],weight=0)
                    groups.append(group)
                else:
                    old=group['p']
                    # Retain full local metadata, preferring actual repo records over derived links.
                    if old.get('_pid') or (category(old)=='code' and not p['date']):
                        p,old=old,p
                    group['p']=db.merge(old,p)
                for key in keys:
                    lookup.setdefault(key,group)
                if source not in group['via']:
                    group['via'].append(source)
                    group['weight']+=weights.get(source,1)*12/(12+i)
    for g in groups:
        p=g['p']
        if matches(q,p['title']):
            g['weight']+=.55
        if search_text(q) in (search_text(p['title']),p.get('arxiv'),p.get('doi')):
            g['weight']+=2
    return sorted(groups,key=lambda g:-g['weight'])


def search_one(name,q):
    try:
        results=[]
        for row in SOURCES[name][1](q):
            links={k:v for k,v in row['links'].items() if url(k)}
            if category(row)=='paper':
                # Only surface links actually printed in the abstract. Never fetch them here.
                for s in re.findall(r'https://[^\s<>{}]+',row.get('summary',''))[:8]:
                    link=url(s.rstrip('.,;:)]'))
                    host=urlsplit(link).hostname or ''
                    if host=='github.com' and re.fullmatch(r'/[\w.-]+/[\w.-]+/?',urlsplit(link).path):
                        links.setdefault(link,'代码')
                    elif host.endswith(('.github.io','.pages.dev')):
                        links.setdefault(link,'项目')
            if row.get('title') and links:
                results.append(dict(row,links=links))
        return results,''
    except requests.Timeout:
        return [],'连接超时'
    except requests.HTTPError as e:
        code=e.response.status_code if e.response is not None else 0
        return [],'请求受限' if code in (403,429) else 'HTTP '+str(code)
    except requests.RequestException:
        return [],'连接失败'
    except (TypeError,ValueError,KeyError,IndexError,AttributeError):
        return [],'返回格式异常'


def expire(key):
    for f in _jobs.pop(key)['futures'].values():
        f.cancel()


def cleanup():
    for key in list(_jobs):
        if time.monotonic()-_jobs[key]['start']>900:
            expire(key)


@explore.get('/explore')
def page():
    return render_template('explore.html',sources={k:v[0] for k,v in SOURCES.items()})


@explore.post('/api/explore')
def start():
    data=request.json
    if not isinstance(data,dict):
        abort(400,'请检查检索条件')
    q=data.get('q')
    sources=data.get('sources',list(SOURCES))
    if not isinstance(q,str) or not 1<=len(q.strip())<=300 or not re.search(r'\w',q):
        abort(400,'请输入关键词、作者、论文编号或标题')
    if not isinstance(sources,list) or not sources or not all(isinstance(s,str) and s in SOURCES for s in sources):
        abort(400,'请选择检索来源')
    q=q.strip()
    term=expand(q) if data.get('expand',True) else q
    remember_search(q)
    key=secrets.token_hex(16)
    with _lock:
        cleanup()
        while len(_jobs)>=10:
            expire(next(iter(_jobs)))
        futures={k:_pool.submit(search_one,k,q if k=='local' else term) for k in SOURCES if k in sources}
        _jobs[key]=dict(q=term,start=time.monotonic(),futures=futures,records={},saved={})
    return jsonify(token=key,term=term)


@explore.get('/api/explore/<token>')
def progress(token):
    with _lock:
        cleanup()
        job=_jobs.get(token)
        if not job:
            abort(404,'结果已过期，请重新检索')
        batches,status={},{}
        for k,future in job['futures'].items():
            if future.done():
                if future.cancelled():
                    results,error=[],'已停止等待'
                elif future.exception():
                    results,error=[],'来源异常'
                else:
                    results,error=future.result()
            elif time.monotonic()-job['start']>15:
                future.cancel()
                results,error=[],'等待超时'
            else:
                status[k]=None
                continue
            batches[k]=results
            status[k]=error or len(results)
        done=len(status)==len(batches)
        version=len(batches)
        if request.args.get('version',type=int)==version:
            return jsonify(status=status,done=done,version=version)
        rows=[]
        for g in merge_results(job['q'],batches):
            p=g['p']
            key=g['key']
            job['records'][key]=p
            rows.append(dict(key=key,type=category(p),kind=p['kind'],via=g['via'],title=p['title'],
                             links=[dict(url=u,label=l) for u,l in p['links'].items()],
                             date=p['date'],authors=p['authors'][:180],summary=p['summary'][:720],
                             cites=p.get('citations'),stars=p.get('stars'),venue=p.get('venue'),
                             pid=job['saved'].get(key),local=p.get('_pid')))
    return jsonify(status=status,done=done,items=rows,version=version)


@explore.post('/api/explore/<token>/save', defaults={'save':True})
@explore.post('/api/explore/<token>/select', defaults={'save':False})
def select_result(token,save):
    key=request.json.get('key') if isinstance(request.json,dict) else None
    with _lock:
        cleanup()
        job=_jobs.get(token)
        if not isinstance(key,str) or not job or key not in job['records']:
            abort(404,'找不到结果，请重新检索')
        paper=job['records'][key].copy()
    is_paper=category(paper)=='paper'
    if not save and (not is_paper or db.setting('learn_interests','1')!='1'):
        return jsonify(ok=True)
    # Never accept arbitrary metadata, paths or download URLs from a browser.
    pid=paper.pop('_pid',None)
    if pid is None:
        pid,=db.store([paper])
    with db.database() as conn:
        if save:
            conn.execute('UPDATE papers SET saved=1 WHERE id=?',(pid,))
        if is_paper:
            record(conn,'search_paper',pid)
    if save:
        with _lock:
            job['saved'][key]=pid
    return jsonify(pid=pid)


@explore.post('/api/explore/<token>/stop')
def stop(token):
    with _lock:
        job=_jobs.get(token)
        if job:
            for future in job['futures'].values():
                future.cancel()
    return jsonify(ok=True)
