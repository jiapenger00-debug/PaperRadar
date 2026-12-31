"""Interoperate through common bibliographic formats and Zotero's desktop API."""
import hashlib
import json
import re
from tempfile import SpooledTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED

import bibtexparser
from bibtexparser.bibdatabase import BibDatabase
from flask import Blueprint, abort, jsonify, request, send_file
import requests
import rispy

from aslite import db
from discovery import item
from library import AID, DOI, safe
from search_sources import url
import reading

exchange=Blueprint('exchange',__name__)


def normalize(row):
    title=' '.join(str(row.get('title') or row.get('primary_title') or '').split())[:600]
    if not title:
        return
    link=url(row.get('url') or (row.get('urls') or [''])[0])
    doi=re.sub(r'^https?://(?:dx\.)?doi.org/','',row.get('doi') or '',flags=re.I)
    if not DOI.fullmatch(doi):
        doi=''
    match=AID.fullmatch(row.get('eprint','')) or re.search(r'arxiv(?:\.org/(?:abs|pdf)/|\.)'+AID.pattern,link+' '+doi,re.I)
    aid=match[1] if match else ''
    year=re.search(r'(?:19|20)\d{2}',row.get('year') or row.get('publication_year') or '')
    if isinstance(row.get('authors'),list):
        authors=row['authors']
    else:
        authors=re.split(r'\s+and\s+',row.get('author',''))
    authors=[' '.join(reversed(a.split(', ',1))) for a in authors]
    key=hashlib.sha256((title+str(authors)).encode()).hexdigest()
    source='https://arxiv.org/abs/'+aid if aid else link or ('https://doi.org/'+doi if doi else '/desk#'+key)
    p=item(title,source,year[0] if year else '','论文',authors=', '.join(authors)[:1500],
           doi=doi,arxiv=aid,version=int(match[2] or 0) if match else 0,
           summary=(row.get('abstract') or '')[:8000],venue=row.get('journal') or '')
    if link and link!=source:
        p['links'][link]='来源'
    return p


def add(rows):
    papers=[p for r in rows if (p:=normalize(r))]
    if not 1<=len(papers)<=2000:
        abort(400,'每次请导入 1 至 2000 篇有标题的文献')
    with db.database() as c:
        c.execute('BEGIN IMMEDIATE')
        ids=[]
        for p in papers:
            old=next((r for k in db.identity_keys(p) if (r:=c.execute('SELECT paper FROM aliases WHERE key=?',(k,)).fetchone())),None)
            if old:
                ids.append(old[0])
            else:
                ids.extend(db.store([p],c))
        c.execute("INSERT OR IGNORE INTO folders(name) VALUES('导入书目')")
        c.executemany("INSERT OR IGNORE INTO membership SELECT ?,id FROM folders WHERE name='导入书目'",[(i,) for i in ids])
    return jsonify(count=len(set(ids)))


@exchange.post('/api/desk/bibliography')
def bibliography():
    file=request.files.get('file')
    if not file or not file.filename.lower().endswith(('.ris','.bib')):
        abort(400,'请选择 .bib 或 .ris 文件')
    raw=file.read(8*1024**2+1)
    if len(raw)>8*1024**2:
        abort(413,'书目文件请控制在 8 MB 内')
    try:
        text=raw.decode('utf-8-sig')
        rows=rispy.loads(text) if file.filename.lower().endswith('.ris') else bibtexparser.loads(text).entries
    except Exception:
        abort(400,'无法解析书目，请检查格式和 UTF-8 编码')
    return add(rows)


@exchange.post('/api/desk/zotero')
def zotero():
    with requests.Session() as session:
        session.trust_env=False
        rows=[]
        for offset in range(0,2000,100):
            try:
                response=session.get('http://127.0.0.1:23119/api/users/0/items/top',
                                     params=dict(limit=100,start=offset,format='json'),
                                     timeout=(2,12),allow_redirects=False)
                if response.status_code!=200:
                    abort(409,'请在 Zotero 高级设置允许其他本机应用访问')
                entries=response.json()
            except (ValueError,requests.RequestException):
                abort(409,'请先启动 Zotero 或选择导入导出的 BibTeX / RIS 文件')
            for entry in entries:
                r=entry['data']
                if r.get('itemType') in ('attachment','annotation','note'):
                    continue
                authors=[a.get('name') or (a.get('firstName','')+' '+a.get('lastName','')).strip()
                         for a in r.get('creators',[]) if a.get('creatorType')=='author']
                rows.append(dict(title=r.get('title'),doi=r.get('DOI'),authors=authors,url=r.get('url'),
                                 abstract=r.get('abstractNote'),year=r.get('date'),journal=r.get('publicationTitle')))
            if len(entries)<100:
                break
    return add(rows)


def render_refs(papers,kind):
    bib=BibDatabase()
    ris=[]
    plain=[]
    for p in papers:
        link=next((u for u in p['links'] if url(u)),'')
        authors=[a.strip() for a in p['authors'].split(',') if a.strip()]
        year=p['date'][:4]
        doi=p.get('doi') or ''
        entry=dict(ENTRYTYPE='article' if p.get('venue') else 'misc',ID='radar'+str(p['id']),
                   title=p['title'],author=' and '.join(authors),year=year,doi=doi,
                   url=link,journal=p.get('venue'),abstract=p['summary'])
        if p.get('arxiv'):
            entry.update(eprint=p['arxiv'],archiveprefix='arXiv')
        bib.entries.append({k:' '.join(str(v).split()).replace('{','').replace('}','') for k,v in entry.items() if v})
        ris.append({k:v for k,v in dict(type_of_reference='JOUR',title=p['title'],year=year,authors=authors,
                    doi=doi,urls=[link] if link else [],abstract=' '.join(p['summary'].split()),journal_name=p.get('venue')).items() if v})
        plain.append('. '.join(filter(None,[p['authors'],p['title'],p.get('venue'),year,'https://doi.org/'+doi if doi else link])))
    return bibtexparser.dumps(bib) if kind=='bib' else rispy.dumps(ris) if kind=='ris' else '\n\n'.join(plain)


@exchange.post('/api/desk/export')
def export():
    ids=request.json.get('ids')
    kind=request.json.get('kind')
    if kind not in ('bib','ris','txt','zip') or not isinstance(ids,list) or not 1<=len(ids)<=500 or not all(type(i)==int for i in ids):
        abort(400,'请选择 1 至 500 篇文献')
    papers=[db.paper(i) for i in dict.fromkeys(ids)]
    if not all(papers):
        abort(404,'文献不存在')
    if kind!='zip':
        return jsonify(text=render_refs(papers,kind))
    output=SpooledTemporaryFile(max_size=8*1024**2)
    try:
        with ZipFile(output,'w',compression=ZIP_DEFLATED) as z:
            for k in ('bib','ris'):
                z.writestr('references.'+k,render_refs(papers,k))
            for p in papers:
                pid=p['id']
                prefix=str(pid)+'-'+safe(p['title'])+'/'
                if p.get('offline'):
                    abort(409,'请先重新连接离线文件：'+p['title'])
                if p['filename']:
                    z.write(db.pdf_path(p),prefix+'paper.pdf')
                body='# '+p['title']+'\n\n'+p['note']
                base=f'/api/papers/{pid}/images/'
                for f in set(re.findall(base+r'([a-f0-9]{64}\.png)',body)):
                    image=reading.image_path(pid,f)
                    if not image.is_file():
                        abort(409,'笔记图片缺失')
                    z.write(image,prefix+'images/'+f)
                for n in reading.notes(pid):
                    body+=f"\n\n## 第 {n['page']} 页\n\n"+'\n\n'.join(n[key] for key in ('source','translation','comment') if n[key])
                z.writestr(prefix+'notes.md',body.replace(base,'images/'))
        output.seek(0)
        return send_file(output,mimetype='application/zip',as_attachment=True,download_name='PaperRadar.zip')
    except Exception:
        output.close()
        raise

