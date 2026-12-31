"""Local file lifecycle. Imported originals never leave their source folder."""
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import threading
from uuid import uuid4

from flask import Blueprint, abort, jsonify, render_template, request
from pypdf import PdfReader

from aslite import db
from discovery import item, search_text
from surveys import is_review


desk = Blueprint('desk', __name__)
locks = [threading.RLock() for _ in range(32)]
import_lock = threading.Lock()
DEFAULT = '{year} - {title} [{id}]'
AID = re.compile(r'(\d{4}\.\d{4,5})(?:v(\d+))?',re.I)
DOI = re.compile(r'10\.\d{4,9}/[-._;()/:A-Za-z0-9]+',re.I)


def file_digest(src):
    hasher = hashlib.sha256()
    for block in iter(lambda: src.read(1024*1024), b''):
        hasher.update(block)
    return hasher.hexdigest()


def archive_current(conn, pid, trash):
    conn.execute("""INSERT INTO pdf_history(paper,filename,pdf_dir,version,downloaded,digest,trash)
                    SELECT id,filename,pdf_dir,pdf_version,downloaded,digest,?
                    FROM papers WHERE id=? AND filename!=''""", (trash,pid))


def safe(s,limit=70):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+','-',str(s)).strip(' .')[:limit].rstrip(' .')


def reserved(s):
    return os.path.isreserved(s) if hasattr(os.path,'isreserved') else Path(s).is_reserved()


def target(p,version=0):
    root = db.download_folder()
    if not root.is_dir():
        abort(409,'下载目录不可用，请连接磁盘或修改设置')
    config = json.loads(db.setting('filing','{}'))
    fields = dict(year=p['date'][:4] or '未注明',author=p['authors'].split(',')[0][:30],
                  title=safe(p['title']),org=next(iter(p['orgs']),''),topic=p['topics'][0],
                  id=p.get('arxiv') or 'report-'+str(p['id']))
    if version:
        fields['id'] += 'v'+str(version)
    def interpolate(template):
        return re.sub(r'\{(\w+)\}',lambda m:str(fields.get(m[1],'')),template)
    folder = root
    for key in config.get('tree','').split('/'):
        if key:
            name = safe(fields[key],32) or '未分类'
            if reserved(name):
                name = '_'+name
            folder /= name
    if not folder.resolve().is_relative_to(root.resolve()):
        abort(400,'文件目录异常')
    folder.mkdir(parents=True,exist_ok=True)
    template = config.get('name',DEFAULT)
    if '{id}' not in template:
        template += ' [{id}]'
    stem = safe(interpolate(template),120)
    if reserved(stem) or not stem.endswith((fields['id'],fields['id']+']')):
        stem = '_'+stem[:85]+' ['+safe(fields['id'])+']'
    path = folder/(stem+'.pdf')
    if path.exists():
        path = folder/(stem+'-'+uuid4().hex[:8]+'.pdf')
    return path


def store_pdf(pid,path,version,digest,replace=False):
    with db.database() as c:
        if not replace:
            archive_current(c,pid,False)
        c.execute('UPDATE papers SET filename=?,downloaded=?,pdf_dir=?,pdf_version=?,digest=? WHERE id=?',
                  (path.name,datetime.now().isoformat(timespec='seconds'),
                   str(path.parent) if path.parent!=db.PDF else '',version,digest,pid))


@desk.get('/desk')
def workspace():
    return render_template('desk.html')


@desk.route('/api/desk/filing',methods=['GET','POST'])
def filing():
    if request.method=='POST':
        name = str(request.json.get('name','')).strip()
        tree = request.json.get('tree','')
        if tree not in ('','year','topic','topic/year','year/topic','org/year') or not 1<=len(name)<=90:
            abort(400,'请检查命名或目录规则')
        db.set_value('filing',json.dumps(dict(tree=tree,name=name)))
    return jsonify(dict(dict(name=DEFAULT,tree=''),**json.loads(db.setting('filing','{}'))))


@desk.post('/api/desk/reveal/<int:pid>')
def reveal(pid):
    p=db.paper(pid)
    if not p or not p['filename']:
        abort(404,'本地文件不可用')
    if os.name!='nt':
        abort(400,'请手动打开 '+str(db.pdf_path(p).parent))
    os.startfile(str(db.pdf_path(p).parent))
    return jsonify(ok=True)


@desk.get('/api/desk/history')
def history():
    with db.database() as c:
        return jsonify([dict(r,offline=not db.pdf_path(r).is_file()) for r in c.execute("""SELECT h.id,h.paper,h.pdf_dir,h.version,h.trash,h.filename,
            json_extract(p.meta,'$.title') title FROM pdf_history h JOIN papers p ON p.id=h.paper
            ORDER BY h.id DESC""")])


@desk.post('/api/desk/history/<int:hid>')
def restore_file(hid):
    with db.database() as c:
        row=c.execute('SELECT * FROM pdf_history WHERE id=?',(hid,)).fetchone()
        if not row:
            abort(404,'记录不存在')
        pid=row['paper']
        with locks[pid%len(locks)]:
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('DELETE FROM pdf_history WHERE id=?',(hid,)).rowcount:
                abort(409,'状态已变化，请刷新')
            path=db.pdf_path(row)
            if not path.is_file():
                abort(409,'文件已离线')
            if row['digest']:
                with path.open('rb') as src:
                    if file_digest(src)!=row['digest']:
                        abort(409,'文件内容已变化，请重新导入')
            archive_current(c,pid,False)
            c.execute('UPDATE papers SET filename=?,pdf_dir=?,pdf_version=?,downloaded=?,digest=? WHERE id=?',
                      (row['filename'],row['pdf_dir'],row['version'],row['downloaded'],row['digest'],pid))
    return jsonify(ok=True)


def inspect_pdf(src,filename):
    digest=file_digest(src)
    src.seek(0)
    try:
        if src.read(5)!=b'%PDF-':
            raise ValueError
        reader=PdfReader(src)
        page=reader.pages[0]
        text=(page.extract_text() or '')[:6000]
        info=reader.metadata or {}
    except Exception:
        abort(400,'PDF 无效或已加密')
    aid=re.search(r'arXiv:\s*'+AID.pattern,text[:2500],re.I) or AID.search(filename)
    doi=DOI.search(text[:1100]) if not aid else None
    title=str(info.get('/Title') or '').strip()
    if not title or title.lower()=='untitled':
        title=next((s.strip() for s in text.splitlines()[:5] if len(s.strip())>15),Path(filename).stem)
    match=re.search(r'(?is)\babstract\b[\s.:—–-]*(.{60,3500}?)(?=\n\s*(?:(?:1\.?|i\.?)\s+)?(?:introduction|keywords|index terms)\b)',text)
    return dict(summary=' '.join(match[1].split()) if match else '',title=title[:300],authors=str(info.get('/Author') or '')[:400],
                arxiv=aid[1] if aid else '',version=int(aid[2] or 0) if aid else 0,
                doi=doi[0].rstrip('.,)') if doi else '',digest=digest)


def ingest(src,info,link):
    digest=info.pop('digest')
    aid,doi=info['arxiv'],info['doi']
    if (aid and not re.fullmatch(r'\d{4}\.\d{4,5}',aid)) or (doi and not DOI.fullmatch(doi)):
        abort(400,'请核对 arXiv 编号或 DOI')
    with db.database() as c:
        # Hash pre-upgrade PDFs once, on demand, to catch duplicates without slowing startup.
        for row in c.execute("SELECT id,filename,pdf_dir FROM papers WHERE filename!='' AND digest=''").fetchall():
            try:
                with db.pdf_path(row).open('rb') as f:
                    fingerprint=file_digest(f)
            except OSError:
                continue
            c.execute("UPDATE papers SET digest=? WHERE id=? AND filename=? AND digest=''",
                      (fingerprint,row['id'],row['filename']))
        match=c.execute('SELECT id FROM papers WHERE digest=?',(digest,)).fetchone()
        key='arxiv:'+aid if aid else 'doi:'+doi.lower() if doi else ''
        known=c.execute('SELECT paper FROM aliases WHERE key=?',(key,)).fetchone()
        if not known and not key:
            rows=c.execute("SELECT id FROM papers WHERE lower(json_extract(meta,'$.title'))=lower(?)",(info['title'],)).fetchall()
            if len(rows)==1:
                known=rows[0]
    pid=link or (match or known or [0])[0]
    if pid and not db.paper(pid):
        abort(404,'待关联文献不存在')
    if not pid:
        url='https://arxiv.org/abs/'+aid if aid else 'https://doi.org/'+doi if doi else '/desk#'+digest
        pid,=db.store([item(info['title'],url,'','论文',authors=info['authors'],arxiv=aid,
                            version=info['version'],doi=doi,summary=info['summary'],local_import=True)])
    with locks[pid%len(locks)]:
        p=db.paper(pid)
        if link and ((aid and p.get('arxiv') and aid!=p['arxiv']) or (doi and p.get('doi') and doi.lower()!=p['doi'].lower())):
            abort(409,'原文编号与所选文献不符')
        if match and match[0]!=pid or known and known[0]!=pid:
            abort(409,'文件对应另一篇文献，请核对编号')
        if p['filename']:
            if p['digest']==digest:
                return jsonify(id=pid,status='已在文库，跳过重复文件')
            abort(409,'已有不同版本，请在详情中检查或先移入回收站')
        if p.get('offline') and p['digest'] and p['digest']!=digest:
            abort(409,'文件与原文指纹不符')
        path=target(p,info['version'])
        src.seek(0)
        with db.open_atomic(path) as dst:
            shutil.copyfileobj(src,dst)
        store_pdf(pid,path,info['version'] or p['pdf_version'],digest,replace=bool(p.get('offline')))
        return jsonify(id=pid,status='已入库',topics=p['topics'])


@desk.post('/api/desk/import')
def upload():
    f=request.files.get('file')
    if not f or not f.filename.lower().endswith('.pdf'):
        abort(400,'请选择 PDF')
    info=inspect_pdf(f.stream,f.filename)
    if request.form.get('stage')=='preview':
        return jsonify(info)
    for k in ('title','authors','doi','arxiv'):
        if k in request.form:
            if k=='arxiv' and info[k]!=request.form[k]:
                info['version']=0
            info[k]=request.form[k].strip()[:500]
    if not info['title']:
        abort(400,'请填写标题')
    with import_lock:
        return ingest(f.stream,info,request.form.get('link',type=int))


@desk.post('/api/desk/enrich/<int:pid>')
def enrich(pid):
    from aslite.arxiv import get_response, parse_response
    from discovery import from_arxiv
    from search_sources import openalex
    p=db.paper(pid)
    if not p:
        abort(404)
    if p.get('arxiv'):
        rows=[from_arxiv(e) for e in parse_response(get_response('',ids=[p['arxiv']],limit=1,timeout=(5,15)))
              if e['_id']==p['arxiv']]
    else:
        rows=[r for r in openalex(p.get('doi') or p['title'])
              if (p.get('doi') and p['doi'].lower()==r.get('doi','').lower()) or
              (not p.get('doi') and search_text(p['title'])==search_text(r['title']))]
    if len(rows)!=1:
        abort(404,'未找到唯一匹配的书目')
    with db.database() as c:
        row=rows[0]
        for key in db.identity_keys(row):
            if c.execute('SELECT 1 FROM aliases WHERE key=? AND paper!=?',(key,pid)).fetchone():
                abort(409,'已有其他文献使用这个编号')
        old=json.loads(c.execute('SELECT meta FROM papers WHERE id=?',(pid,)).fetchone()[0])
        c.execute('UPDATE papers SET meta=? WHERE id=?',(json.dumps(db.merge(old,row)),pid))
        c.executemany('INSERT OR IGNORE INTO aliases VALUES(?,?)',[(k,pid) for k in db.identity_keys(row)])
    return jsonify(ok=True)


def filters():
    with db.database() as c:
        return dict(follow={int(i) for i in json.loads(db.setting('paper_watches','{}'))},folders=[dict(r) for r in c.execute('SELECT * FROM folders ORDER BY name')],
                    picked={int(r[0]) for r in c.execute("SELECT sample FROM interest_signals WHERE kind='search_paper'") if r[0].isdigit()},
                    cloud={r[0] for r in c.execute('SELECT paper FROM cloud_docs')})


def matches(p,mode,ctx):
    if mode=='reviews':
        return is_review(p) and (date.today()-timedelta(days=90)).isoformat()<=p['date']<=date.today().isoformat()
    if mode=='follow':
        return p['id'] in ctx['follow']
    return {'all':True,'saved':p['saved'],'picked':p['id'] in ctx['picked'],
            'reading':p['last_page'] and not p['read'],'notes':p['note'] or p['highlights'],
            'pending':p['note'] and p['id'] not in ctx['cloud'],'updates':p.get('update_pdf'),
            'offline':p.get('offline'),'download':p['filename'],'unread':not p['read'],
            'stale':p['filename'] and p['downloaded'][:10] and p['downloaded'][:10]<=(date.today()-timedelta(days=7)).isoformat() and not p['read'],
            'library':p['saved'] or p['filename'] or p['note'] or p.get('offline') or p['folders'] or p['read'] or p['highlights']
            }.get(mode,False)


def find(options,ctx):
    mode=options.get('mode','library')
    terms=search_text(options.get('q','')).split()
    folder=int(options.get('folder') or 0)
    folders={f['id'] for f in ctx['folders'] if f['id']==folder}
    for f in ctx['folders']:
        if f['id']==folder:
            folders.update(x['id'] for x in ctx['folders'] if x['name'].startswith(f['name']+'/'))
    for p in db.papers():
        if folder and not folders.intersection(p['folders']) or not matches(p,mode,ctx):
            continue
        if terms:
            text=search_text(' '.join([p['title'],p['authors'],p.get('arxiv') or '',p['summary'],*p['orgs'],*p['topics']]))
            if not all(t in text for t in terms):
                continue
        yield p


@desk.get('/api/desk')
def listing():
    ctx=filters()
    rows=sorted(find(request.args,ctx),key=lambda p:(p['downloaded'],p['date']),reverse=True)
    start=max(0,request.args.get('start',0,type=int))
    keys='id title date filename file_path offline update_pdf pdf_version version arxiv pdf topics folders authors saved'.split()
    return jsonify(follow=list(ctx['follow']),folders=ctx['folders'],total=len(rows),items=[{k:p.get(k) for k in keys} for p in rows[start:start+50]])


@desk.post('/api/desk/assign')
def assign():
    ids=request.json.get('ids')
    name=str(request.json.get('name','')).strip()
    if not isinstance(ids,list) or not 1<=len(ids)<=500 or not 1<=len(name)<=48 or '' in name.split('/'):
        abort(400,'请选择文献并填写分类，例如 机器人/操作')
    with db.database() as c:
        parts=name.split('/')
        for n in range(1,len(parts)+1):
            c.execute('INSERT OR IGNORE INTO folders(name) VALUES(?)',('/'.join(parts[:n]),))
        fid=c.execute('SELECT id FROM folders WHERE name=?',(name,)).fetchone()[0]
        c.executemany('INSERT OR IGNORE INTO membership VALUES(?,?)',[(pid,fid) for pid in ids])
    return jsonify(ok=True)


@desk.route('/api/desk/rules',methods=['GET','POST'])
def rules():
    rows=json.loads(db.setting('smart_rules','[]'))
    if request.method=='POST':
        data=request.json
        name=str(data.get('remove') or data.get('name','')).strip()[:48]
        if not name:
            abort(400,'请填写名称')
        rows=[r for r in rows if r['name']!=name]
        if 'remove' not in data:
            rows.append(dict(name=name,**{k:str(data.get(k,''))[:200] for k in ('q','mode','folder')}))
        db.set_value('smart_rules',json.dumps(rows))
    return jsonify(rows)

@desk.post('/api/desk/detach/<int:pid>')
def detach(pid):
    """Manually forget an unavailable path. Never unlink an external file."""
    history=request.json.get('history')
    with locks[pid%len(locks)], db.database() as c:
        c.execute('BEGIN IMMEDIATE')
        if history:
            row=c.execute('SELECT * FROM pdf_history WHERE id=? AND paper=?',(history,pid)).fetchone()
        else:
            row=c.execute('SELECT * FROM papers WHERE id=?',(pid,)).fetchone()
        if not row or not row['filename'] or db.pdf_path(row).is_file():
            abort(409,'仅可解除离线文件的关联，请刷新')
        if history:
            c.execute('DELETE FROM pdf_history WHERE id=?',(history,))
        else:
            c.execute("UPDATE papers SET filename='',pdf_dir='',downloaded='',digest='',pdf_version=0 WHERE id=?",(pid,))
    return jsonify(ok=True)
