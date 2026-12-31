"""Incremental, disposable full-text index. Only evidence approved by the reader goes to AI."""
from collections import Counter
from contextlib import closing
import hashlib
import json
import re
import sqlite3
import threading

from flask import abort, jsonify, request
from pypdf import PdfReader

from aslite import db
from discovery import search_text
from library import desk
from search_sources import expand
from similarity import tokens
import study

worker=threading.Lock()


def pieces(text):
    text=' '.join(text.split())
    for offset in range(0,len(text),750):
        chunk=text[offset:offset+900]
        if chunk:
            yield chunk


def words(text):
    return ' '.join([search_text(text),*filter(lambda t:not t.isascii(),tokens(text))])


def refresh(index, papers):
    index.executescript("""
        CREATE TABLE IF NOT EXISTS files(pid INTEGER PRIMARY KEY, stamp TEXT, warning TEXT);
        CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
            pid UNINDEXED, page UNINDEXED, content UNINDEXED, terms, tokenize='porter unicode61');
    """)
    seen={pid:(stamp,warning) for pid,stamp,warning in index.execute('SELECT * FROM files')}
    warnings=[]
    with index:
        for pid in seen.keys()-papers.keys():
            index.execute('DELETE FROM passages WHERE pid=?',(pid,))
            index.execute('DELETE FROM files WHERE pid=?',(pid,))
        for pid,p in papers.items():
            stamp=study.signature(p)
            cached,warning=seen.get(pid,('',''))
            if cached!=stamp:
                index.execute('DELETE FROM passages WHERE pid=?',(pid,))
                count=0
                try:
                    with db.pdf_path(p).open('rb') as f:
                        for page,obj in enumerate(PdfReader(f).pages,1):
                            for chunk in pieces(obj.extract_text() or ''):
                                index.execute('INSERT INTO passages VALUES(?,?,?,?)',
                                              (pid,page,chunk,words(chunk)))
                                count+=1
                    warning='' if count else '没有可搜索文字，扫描件需先做 OCR'
                except Exception:
                    warning='无法完整提取文字'
                index.execute('INSERT OR REPLACE INTO files VALUES(?,?,?)',(pid,stamp,warning))
            if warning:
                warnings.append(p['title']+' · '+warning)
    return warnings


def search(query, personal, saved):
    with db.database() as c:
        rows=c.execute("SELECT * FROM papers WHERE filename!='' OR (? AND note!='')",(personal,)).fetchall()
        notes=[(r['id'],r['note']) for r in rows if r['note']]
        if personal:
            notes.extend(c.execute("SELECT paper,source||' '||translation||' '||comment FROM highlights"))
    papers={r['id']:p for r in rows if (p:=db.unpack(r))['filename']}
    terms=list(dict.fromkeys(tokens(expand(query)+' '+query)))[:22]
    if not terms:
        terms=re.findall(r'\w+',search_text(query))[:10]
    if not terms:
        abort(400,'请输入检索词')
    expression=' OR '.join('"'+t+'"' for t in terms)
    hits={}
    counts=Counter()
    def add(p,page,chunk):
        if not p or (saved and not p['saved']) or counts[p['id']]>=2 or len(hits)>=12:
            return
        hits['S'+str(len(hits)+1)]=dict(id=p['id'],title=p['title'],page=page,text=chunk)
        counts[p['id']]+=1
    with worker,closing(sqlite3.connect(db.DATA/'fulltext.sqlite3')) as index:
        warnings=refresh(index,papers)
        if personal:
            scores=[]
            for pid,body in notes:
                for chunk in pieces(body):
                    score=sum(t in search_text(chunk) for t in terms)
                    if score:
                        scores.append((score,pid,chunk))
            for _,pid,chunk in sorted(scores,reverse=True)[:4]:
                add(papers.get(pid) or db.paper(pid),'笔记',chunk)
        for pid,page,chunk in index.execute("""SELECT pid,page,content FROM passages
              WHERE passages MATCH ? ORDER BY rank,rowid""",(expression,)):
            if len(hits)>=12:
                break
            add(papers.get(pid),page,chunk)
    return hits,warnings,len(papers)


@desk.post('/api/desk/knowledge')
def knowledge():
    data=request.json
    query=str(data.get('q','')).strip()
    if not 1<=len(query)<=500:
        abort(400,'请输入 1 至 500 字的检索词或问题')
    hits,warnings,total=search(query,data.get('notes') is True,data.get('saved') is True)
    stamp=hashlib.sha256(json.dumps([query,hits],sort_keys=True).encode()).hexdigest()
    answer=None
    if 'confirm' in data:
        if stamp!=data['confirm'] or not hits:
            abort(409,'检索证据已变化，请重新核对')
        sections=['直接回答','不同论文的差异','适用条件与局限','待验证的问题']
        sources={k:v['text'] for k,v in hits.items()}
        titles={k:v['title'] for k,v in hits.items()}
        answer=study.ask(sources,sections,lambda raw:study.verify(raw,sources,sections),
                         query+'\n来源标题 '+json.dumps(titles,ensure_ascii=False))
    return jsonify(answer=answer,hits=hits,stamp=stamp,warnings=warnings,total=total)

