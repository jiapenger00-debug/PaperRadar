"""Opt-in research briefs and local follow-up alerts."""
from collections import Counter
from datetime import date, datetime
import json
import re
import threading
from flask import request, jsonify, abort
from aslite import db
from library import desk
from discovery import search_text
from search_sources import expand, url
import cloud
import daily
import evidence
import study

guard=threading.RLock()


def setting(key):
    return json.loads(db.setting(key,'{}'))


def save(key,rows):
    db.set_value(key,json.dumps(rows,ensure_ascii=False))


def report_matches(q,p):
    text=search_text(' '.join([p['title'],p['summary'],*p['topics'],*p['orgs'],p['authors'],p.get('arxiv') or '']))
    for term in q.split('|'):
        for phrase in (term.strip(),expand(term.strip())):
            words=search_text(phrase).split()
            if words and all(re.search(r'(?<![a-z0-9])'+re.escape(w)+r'(?![a-z0-9])',text)
                             if w.isascii() and len(w)<=4 else w in text for w in words):
                return True
    return False


def direct(index,p):
    return {f"{e['track']} · {e['model']}":e['rank'] for e in index.links(p) if e['kind']=='model'}


def resources(p):
    return {k:v for k,v in p['links'].items() if v in ('代码','项目','模型','权重') and url(k)}


def related(p,other):
    if p['id']==other['id'] or not other['date'] or other['date']<=p['date']:
        return ''
    overlap=set(p['orgs'])&set(other['orgs'])
    authors={a.strip().casefold() for a in p['authors'].split(',') if len(a.strip())>=5}
    common=authors&{a.strip().casefold() for a in other['authors'].split(',')}
    if common:
        return '同名作者 · '+sorted(common)[0]
    if overlap and set(p['topics'])&set(other['topics']):
        return '同机构与主题 · '+sorted(overlap)[0]
    return ''


def observe():
    with guard:
        watches=setting('paper_watches')
        if not watches:
            return
        index=evidence.Index()
        papers=db.papers()
        lookup={str(p['id']):p for p in papers}
        for key,row in watches.items():
            p=lookup.get(key)
            if not p:
                continue
            before=row.get('state')
            now=dict(version=p.get('version') or 0,venue=p.get('venue') or '',
                     resources=resources(p),ranks=direct(index,p))
            changes=[]
            if before:
                if now['version']>before['version']:
                    changes.append('arXiv 更新到 v'+str(now['version']))
                if now['venue'] and now['venue']!=before['venue']:
                    changes.append('出版信息更新 · '+str(now['venue']))
                changes.extend(label+' · '+link for link,label in now['resources'].items() if link not in before['resources'])
                for model,rank in now['ranks'].items():
                    prior=before['ranks'].get(model)
                    if prior!=rank:
                        changes.append(f'{model} · {prior or "首次记录"} → #{rank}')
            candidates=[(other['id'],why) for other in papers if (why:=related(p,other))]
            seen=set(row.get('seen',[]))
            if before:
                for oid,why in candidates:
                    if oid not in seen:
                        changes.append(why+' · '+lookup[str(oid)]['title'])
            events=[dict(time=datetime.now().isoformat(timespec='minutes'),text=s) for s in changes]
            row.update(title=p['title'],events=(events+row.get('events',[]))[:100],
                       state=now,seen=[i for i,_ in candidates])
        save('paper_watches',watches)


@desk.route('/api/desk/tracking',methods=['GET','POST'])
def tracking():
    with guard:
        if request.method=='POST':
            pid=request.json.get('id')
            watches=setting('paper_watches')
            if type(pid)!=int or not db.paper(pid):
                abort(404,'请选择文献')
            if request.json.get('remove'):
                watches.pop(str(pid),None)
            else:
                watches.setdefault(str(pid),{})
            save('paper_watches',watches)
        observe()
        return jsonify({k:dict(title=v.get('title'),events=v.get('events',[]),state=v.get('state'))
                        for k,v in setting('paper_watches').items()})


@desk.post('/api/desk/check/<int:pid>')
def check(pid):
    from discovery import online_search
    from search_sources import request as get, openalex
    p=db.paper(pid)
    if str(pid) not in setting('paper_watches') or not p:
        abort(404,'请先关注该文献')
    aid=p.get('arxiv')
    errors=[]
    if aid and re.fullmatch(r'\d{4}\.\d{4,5}',aid):
        try:
            db.store([r for r in online_search(aid) if r.get('arxiv')==aid])
        except Exception:
            errors.append('arXiv')
        try:
            hf=get('https://huggingface.co/api/papers/'+aid)
            if hf.get('id')==aid:
                links={}
                for k,label in [('githubRepo','代码'),('projectPage','项目')]:
                    if link:=url(hf.get(k)):
                        links[link]=label
                for r in hf.get('models') or []:
                    name=r.get('id') if isinstance(r,dict) else r
                    if isinstance(name,str) and re.fullmatch(r'[\w.-]+/[\w.-]+',name):
                        links['https://huggingface.co/'+name]='模型'
                if links:
                    with db.database() as c:
                        meta=json.loads(c.execute('SELECT meta FROM papers WHERE id=?',(pid,)).fetchone()[0])
                        meta['links'].update(links)
                        c.execute('UPDATE papers SET meta=? WHERE id=?',(json.dumps(meta),pid))
        except Exception:
            errors.append('HF Papers')
    try:
        matches=[r for r in openalex(p.get('doi') or p['title']) if
                 search_text(r['title'])==search_text(p['title']) and r.get('venue')]
        if len(matches)==1 and (not p.get('doi') or matches[0].get('doi')==p['doi']):
            with db.database() as c:
                c.execute("UPDATE papers SET meta=json_set(meta,'$.venue',?) WHERE id=?",(matches[0]['venue'],pid))
    except Exception:
        errors.append('OpenAlex')
    observe()
    return jsonify(errors=errors)


@desk.route('/api/desk/topics',methods=['GET','POST'])
def topics():
    with guard:
        rows=setting('research_topics')
        if request.method=='POST':
            name=str(request.json.get('name','')).strip()
            q=str(request.json.get('q','')).strip()
            if not name or len(name)>80:
                abort(400,'请填写专题名称')
            if request.json.get('remove'):
                rows.pop(name,None)
            elif q.strip('| ') and len(q)<=300:
                if rows.get(name,{}).get('q')!=q:
                    rows[name]=dict(q=q,ranks={})
            else:
                abort(400,'请填写专题关键词')
            save('research_topics',rows)
        return jsonify(items=[dict(name=k,q=v['q']) for k,v in rows.items()])


def clean(s):
    return re.sub(r'[\[\]<>|!\\]',' ', ' '.join(str(s).split()))[:600]


def brief(name):
    with guard:
        rows=setting('research_topics')
        if name not in rows:
            abort(404,'请选择专题')
        row=rows[name]
        index=evidence.Index()
        papers=[p for p in db.papers() if p['kind'] in ('论文','技术报告') and report_matches(row['q'],p)]
        ranked=[]
        ranks={}
        for p in papers:
            events=index.links(p)
            review=any(e['kind']=='review' for e in events) or bool(re.search(r'\b(survey|review)\b|综述',p['title'],re.I))
            refs=sum(e['kind']=='reference' for e in events)
            board=direct(index,p)
            ranks.update(board)
            p['reason']=' · '.join(filter(None,['综述' if review else '',f'{refs} 篇综述引用' if refs else '',
                '榜单直接关联' if board else '', '已收藏' if p['saved'] else '']))
            ranked.append(((review,bool(p['saved']),bool(board),refs,p['date'],p.get('citations') or 0),p))
        old=row['ranks']
        if old!=ranks:
            row['previous']=old
            row['ranks']=ranks
            save('research_topics',rows)
        top=[p for _,p in sorted(ranked,key=lambda pair:pair[0],reverse=True)[:30]]
    lines=[f'# {clean(name)} · 研究简报',f'{date.today()} · 文库匹配 {len(papers)} 篇，按综述、收藏、榜单、综述引用及日期选取 {len(top)} 篇。']
    def section(heading,items):
        lines.extend(['## '+heading,*(['- '+t for t in items] or ['暂无可核实记录'])])
    def ref(p):
        source=next((u for u in p['links'] if url(u)),None)
        return f"[{clean(p['title'])}]({source})" if source else clean(p['title'])
    section('综述与代表作',[ref(p)+' '+p['reason'] for p in top])
    section('机构与作者',[f"{clean(k)} · {v} 篇" for group in
            (Counter(o for p in top for o in p['orgs']),Counter(a.strip() for p in top for a in p['authors'].split(',') if a.strip()))
            for k,v in group.most_common(6)])
    section('技术时间线',[p['date']+' · '+ref(p) for p in sorted(top,key=lambda p:p['date']) if p['date']])
    methods=[]
    limits=[]
    notes=[]
    for p in top:
        try:
            cached=study.cached(p) or {}
        except OSError:
            cached={}
        result=cached.get('result',{})
        method=(result.get('模型与方法') or {}).get('text')
        if method or p['summary']:
            methods.append(ref(p)+' · '+('精读 · '+clean(method) if method else '摘要摘录 · '+clean(p['summary'][:260])))
        if limit:=(result.get('局限与待验证问题') or {}).get('text'):
            limits.append(ref(p)+' · '+clean(limit))
        if text:=cloud.public_note(p):
            notes.append(ref(p)+' · '+clean(re.sub(r'!\[.*?\]\(.*?\)','',text)[:280]))
    section('技术路线与方法对照',methods)
    section('榜单变化（与上次不同的专题快照相比）',[
        f"{clean(k)} · {row.get('previous',{}).get(k,'首次记录')} → #{v}" for k,v in sorted(ranks.items())])
    section('代码、项目与模型',[f"[{clean(p['title'])} · {label}]({u})" for p in top for u,label in resources(p).items()])
    section('笔记公开部分摘录',notes)
    section('局限与待验证问题（来自已有精读）',limits)
    return '\n\n'.join(lines),[p['id'] for p in top]


@desk.post('/api/desk/brief')
def topic_brief():
    text,ids=brief(request.json.get('name'))
    target=daily.settings().get('target')
    return jsonify(text=text,ids=ids,target=target,stamp=cloud.digest([text,target]))


@cloud.cloud.post('/api/desk/publish')
def topic_publish():
    name=request.json.get('name')
    text,_=brief(name)
    target=daily.settings().get('target')
    if not target or request.json.get('stamp')!=cloud.digest([text,target]):
        abort(409,'报告或位置已变化，请重新预览')
    items=cloud.prepare(0,text)
    if any(i['kind']=='image' for i in items):
        abort(400,'专题报告不支持图片')
    client=cloud.connect()
    with cloud.creation_lock:
        doc,link=client.create(f'{date.today()} · {clean(name)}',cloud.destination(target))
        cloud.write_items(client,doc,0,items,0)
    return jsonify(url=link)

