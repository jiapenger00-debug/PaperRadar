"""PaperRadar — a single-user localhost library, based on arxiv-sanity-lite."""
import argparse
import hashlib
from pypdf import PdfReader
from datetime import date, datetime, timedelta
import json
import socket
import sqlite3
import threading
import webbrowser

from flask import Flask, abort, jsonify, render_template, request, send_file
from requests import RequestException
from werkzeug.exceptions import HTTPException

from aslite import db
from aslite.net import fetch
from discovery import TOPICS, online_search, preview, search_rank, search_text
from institutions import INSTITUTIONS, CHANNELS, focused_orgs, paper_affiliations, publication_source
import classics
import sync
import evidence
import benchmarks
import surveys
import similarity
import picks
import daily
from preferences import preferences
from explore import explore
from highlights_summary import summaries
import interests
from study import study
from cloud import cloud
import translation
from reading import notebook, reading

app = Flask(__name__, root_path=str(db.RESOURCES))
app.register_blueprint(reading)
app.register_blueprint(study)
app.register_blueprint(cloud)
app.register_blueprint(daily.daily)
app.register_blueprint(preferences)
app.register_blueprint(explore)
app.register_blueprint(summaries)
app.register_blueprint(interests.interests)
app.config.update(MAX_CONTENT_LENGTH=128 * 1024, TRUSTED_HOSTS=['localhost', '127.0.0.1'])
db.init()
download_locks = [threading.Lock() for _ in range(32)]


@app.before_request
def local_only():
    if request.method != 'GET' and request.method != 'HEAD':
        if not request.is_json or request.headers.get('X-Radar') != '1':
            abort(403, '请从本地应用操作')


@app.errorhandler(HTTPException)
def api_error(exc):
    return jsonify(error=exc.description), exc.code


@app.errorhandler(RequestException)
def network_error(exc):
    status = exc.response.status_code if exc.response is not None else '连接失败'
    return jsonify(error=f'访问来源失败（{status}），请检查网络或稍后重试'), 502


@app.errorhandler(translation.MissingKey)
def missing_key(exc):
    return jsonify(error=str(exc),setup='ai'),400


@app.errorhandler(ValueError)
def bad_value(exc):
    return jsonify(error=str(exc)), 400


@app.get('/')
def index():
    return render_template('index.html',welcome=db.setting('welcome')=='pending')


@app.get('/settings')
def setup_center():
    return render_template('settings.html')


def get_paper(pid):
    p = db.paper(pid)
    if not p:
        abort(404, '找不到这条记录')
    return p


@app.get('/write/<int:pid>')
def write_note(pid):
    return render_template('write.html', record=get_paper(pid))


@app.route('/api/translation', methods=['GET', 'POST'])
def translation_settings():
    if request.method == 'POST':
        translation.configure(request.json)
    return jsonify(translation.config())


@app.post('/api/translation/test')
def test_model():
    translation.check_connection(request.json)
    return jsonify(ok=True)


@app.route('/api/papers/<int:pid>/translation', methods=['GET', 'POST'])
def paper_translation(pid):
    data = request.json if request.method == 'POST' else {}
    if not isinstance(data, dict):
        abort(400, '请检查翻译请求')
    passage = data.get('passage', '')
    if not isinstance(passage, str) or len(passage) > 6000:
        abort(400, '每次最多翻译 6000 个字符')
    if passage and not passage.strip():
        abort(400, '请输入要翻译的段落')
    result = translation.translate(get_paper(pid), cached_only=request.method != 'POST', passage=passage)
    return jsonify(result)


@app.get('/api/state')
def state():
    sources = sync.sources()
    with db.database() as conn:
        folders = [dict(r) for r in conn.execute("""
            SELECT id,name,count(paper) AS count FROM folders
            LEFT JOIN membership ON folder=id GROUP BY id ORDER BY id
        """)]
        counts = dict(conn.execute("""
            SELECT count(*) AS total, sum(saved) AS saved,sum(read) AS read,
            count(json_extract(meta,'$.classics')) AS classics,
            count(json_extract(meta,'$.catalog_only')) AS pending,
            count(CASE WHEN trim(note)!='' OR id IN (SELECT paper FROM highlights) THEN 1 END) AS notes,
            sum(filename!='') AS downloads,sum(kind IN ('论文','技术报告')
                OR json_extract(meta,'$.arxiv') IS NOT NULL) AS discover,
            sum(saved OR read OR filename!='' OR note!='' OR id IN
                (SELECT paper FROM membership) OR id IN (SELECT paper FROM highlights)) AS library
            FROM (SELECT *, json_extract(meta,'$.kind') AS kind FROM papers)
        """).fetchone())
    orgs = []
    for org in INSTITUTIONS:
        name = org['name']
        orgs.append(dict(name=name, home=org['home'], enabled=sources.get(name, {}).get('enabled', 1),
                         channels=[label for ch, label in CHANNELS.items() if org.get(ch)]))
    return jsonify(folders=folders, topics=list(TOPICS), counts=counts, orgs=orgs,
                   catalogs=classics.labels(), subscriptions=classics.subscriptions(),
                   sources=[s for s in sources.values() if s['checked']],
                   auto=db.setting('auto', '1') == '1', last=db.setting('last_sync'),
                   progress=sync.status(), path=str(db.download_folder()))


@app.get('/api/status')
def status():
    return jsonify(sync.status())


@app.post('/api/research/lists')
def edit_research_list():
    if not isinstance(request.json, dict):
        abort(400,'请填写论文清单信息')
    repo,count = classics.change_subscription(request.json.get('repo'),request.json.get('action'))
    return jsonify(repo=repo,count=count)


@app.post('/api/papers/<int:pid>/references')
def trace_review(pid):
    if not isinstance(request.json,dict):
        abort(400,'请指定追溯操作')
    return jsonify(surveys.trace(get_paper(pid),request.json.get('action')))


@app.post('/api/sync')
def sync_now():
    flags = [request.json.get(k, False) for k in ('backfill', 'classicsOnly', 'researchOnly')]
    if not all(type(flag) is bool for flag in flags) or sum(flags) > 1:
        abort(400, '请一次选择一种同步方式')
    return jsonify(started=sync.start(flags[0], flags[1], research_only=flags[2]))


@app.get('/api/focus-options')
def focus_options():
    return jsonify(chosen=sorted(focused_orgs(sync.sources())),
                   affiliations=list(paper_affiliations().items()))


@app.post('/api/settings')
def settings():
    if 'focus' in request.json:
        focus = request.json['focus']
        known = {org['name'] for org in INSTITUTIONS}.union(paper_affiliations())
        if not isinstance(focus, list) or any(not isinstance(n, str) or n not in known for n in focus):
            abort(400, '未知重点机构')
        db.set_value('focus_orgs', json.dumps(sorted(set(focus))))
    if 'org' in request.json:
        name = request.json['org']
        if name not in {o['name'] for o in INSTITUTIONS}:
            abort(400, '未知机构')
        with db.database() as conn:
            conn.execute("""INSERT INTO sources(name,enabled) VALUES(?,?)
                            ON CONFLICT(name) DO UPDATE SET enabled=excluded.enabled""",
                         (name, int(bool(request.json['enabled']))))
    if 'auto' in request.json:
        db.set_value('auto', '1' if request.json['auto'] else '0')
    return jsonify(ok=True)


@app.post('/api/search')
def search():
    q = request.json.get('q', '').strip()
    if not 1 <= len(q) <= 300:
        abort(400, '查询长度应为 1 到 300 个字符')
    interests.remember_search(q)
    return jsonify(ids=db.store(online_search(q)))


def in_library(p):
    return p['saved'] or p['read'] or p['note'] or p['filename'] or p.get('offline') or p['folders'] or p['highlights']


@app.route('/api/picks', methods=['GET', 'POST'])
def pick_settings():
    return jsonify(picks.settings(request.get_json() if request.method == 'POST' else None))


@app.get('/api/papers')
def list_papers():
    args = request.args
    view = args.get('view', 'discover')
    ids = {int(pid): i for i, pid in enumerate(args.get('ids', '').split(',')) if pid}
    folder = args.get('folder', type=int)
    focused = focused_orgs(sync.sources()) if view == 'focus' else set()
    research_order, research = {}, None
    views = {
        'today': lambda p: p['kind'] in ('论文', '技术报告') or p.get('arxiv') or (
            p['kind'] in ('研究动态', '模型') and p['orgs']),
        'discover': lambda p: p['kind'] in ('论文', '技术报告') or p.get('arxiv'),
        'personal': lambda p: not p['read'] and not p.get('catalog_only') and (
            p['kind'] in ('论文','技术报告') or p.get('arxiv')),
        'classics': lambda p: p.get('classics') and (
            not args.get('catalog') or args['catalog'] in p['classics']),
        'orgs': lambda p: bool(p['orgs']),
        'focus': lambda p: (p['kind'] != '代码' or p.get('arxiv')) and focused.intersection(p['orgs']),
        'notes': lambda p: p['note'] or p['highlights'],
        'library': in_library,
        'saved': lambda p: p['saved'],
        'downloads': lambda p: p['filename'] or p.get('offline'),
        'read': lambda p: p['read'],
        'folder': lambda p: folder in p['folders'],
        'online': lambda p: p['id'] in ids,
        'reports': lambda p: True,
        'research': lambda p: p['id'] in research_order,
    }
    if view not in views:
        abort(400, '未知视图')
    library = sync.digest(7 if args.get('week') == '1' else 1) if view == 'reports' else db.papers()
    index = evidence.Index()
    if view == 'research':
        research, research_order = index.browse(library, args)
    entries = [p for p in library if views[view](p)]
    orgs = sorted({org for p in entries for org in p['orgs']})
    start = args.get('start', '')
    end = args.get('end', '')
    if view == 'focus':
        orgs = sorted(focused)
        if args.get('org') and args['org'] not in focused:
            entries = []
        days = args.get('days', 30, type=int)
        if days not in (0, 7, 30, 90):
            abort(400, '请选择有效的发布时间范围')
        if days and not start and not end:
            start = (date.today() - timedelta(days=days - 1)).isoformat()
            end = date.today().isoformat()
    terms = search_text(args.get('q', '')).split()
    review_query = evidence.ReviewQuery(args.get('q',''),index)
    selected = []
    for p in entries:
        if args.get('org') and args['org'] not in p['orgs']:
            continue
        if args.get('topic') and args['topic'] not in p['topics']:
            continue
        if args.get('kind') and args['kind'] != p['kind']:
            continue
        if (start and p['date'] < start) or (end and (not p['date'] or p['date'] > end)):
            continue
        if args.get('unread') and p['read']:
            continue
        if view != 'notes':
            links = (p['evidence'] if 'evidence' in p else index.links(p)) if terms else []
            if review_query.active:
                p['score'], detail = review_query.match(p,links)
                if detail:
                    p['reviewMatch'] = detail
            else:
                p['score'] = search_rank(p, terms, evidence.link_text(links))
            if terms and not p['score']:
                continue
        selected.append(p)
    sort = args.get('sort')
    if view in ('today','personal') or (sort == 'smart' and view not in ('reports', 'notes')):
        picks.rank(library, selected, focused_orgs(sync.sources()), view == 'today',
                   personal=view=='personal', index=index)
    if view == 'notes':
        selected = list(notebook(selected, terms, args.get('section', '')))
    if sort in ('votes', 'stars', 'citations'):
        selected.sort(key=lambda p: (p.get(sort, -1), p['date']), reverse=True)
    elif sort == 'latest':
        selected.sort(key=lambda p: (p['date'], p.get('arxiv', '')), reverse=True)
    elif sort == 'oldest':
        selected.sort(key=lambda p: (p['date'] or '9999', p.get('arxiv', '')))
    elif sort == 'added':
        selected.sort(key=lambda p: (p['added'], p['id']), reverse=True)
    elif view == 'notes':
        selected.sort(key=lambda p: (p['note_edited'] or '', p['id']), reverse=True)
    elif view == 'online' and sort!='smart':
        selected.sort(key=lambda p: ids[p['id']])
    elif view == 'research' and sort!='smart':
        selected.sort(key=lambda p: (p['score'],research_order[p['id']],p['date'],p['id']),reverse=True)
    elif view not in ('reports', 'today','personal') and sort != 'smart':
        selected.sort(key=lambda p: (p['score'], sync.rank(p)), reverse=True)
    if sort == 'similar' and view not in ('reports', 'notes'):
        similarity.rank(library, selected)
    offset = max(0, args.get('offset', 0, type=int))
    items = selected[offset:offset + 15]
    for p in items:
        if 'evidence' not in p:
            p['evidence'] = index.links(p)
        if not any(e['kind']=='review' for e in p['evidence']) and surveys.can_trace(p):
            p['canTrace'] = True
    if view in ('focus', 'today'):
        for paper in items:
            if view == 'today' and not paper['orgs']:
                continue
            paper['publication'] = publication_source(paper)
            paper['publishers'] = (paper['orgs'][:2] if view == 'today' else
                                   sorted(focused.intersection(paper['orgs'])))
    return jsonify(total=len(selected), items=items, orgs=orgs, research=research)


@app.post('/api/folders')
def folder_update():
    data = request.json
    fid = data.get('id')
    name = data.get('name', '').strip()
    if not data.get('remove') and not 1 <= len(name) <= 48:
        abort(400, '分类名称应为 1 到 48 个字符')
    try:
        with db.database() as conn:
            if data.get('remove'):
                conn.execute('DELETE FROM folders WHERE id=?', (fid,))
            elif fid:
                conn.execute('UPDATE folders SET name=? WHERE id=?', (name, fid))
            else:
                fid = conn.execute('INSERT INTO folders(name) VALUES(?)', (name,)).lastrowid
    except sqlite3.IntegrityError:
        abort(409, '已有同名分类')
    return jsonify(id=fid)


@app.get('/api/papers/<int:pid>')
def detail_record(pid):
    p=get_paper(pid)
    p['evidence'] = evidence.Index().links(p)
    with db.database() as conn:
        p['folders']=[row[0] for row in conn.execute('SELECT folder FROM membership WHERE paper=?',(pid,))]
    return jsonify(p)


@app.post('/api/papers/<int:pid>')
def update_paper(pid):
    request.max_content_length = 2 * 1024 * 1024
    get_paper(pid)
    with db.database() as conn:
        for field in ('saved', 'read', 'note'):
            if field in request.json:
                val = request.json[field]
                if field != 'note':
                    val = int(bool(val))
                elif not isinstance(val, str) or len(val) > 100000:
                    abort(400, '笔记最多 100000 字')
                if field == 'note':
                    # Serialize the version check with updates from other reader tabs.
                    if not conn.in_transaction:
                        conn.execute('BEGIN IMMEDIATE')
                    previous = conn.execute('SELECT note FROM papers WHERE id=?', (pid,)).fetchone()[0]
                    if request.json.get('previous_note', previous) != previous:
                        abort(409, '笔记已在其他页面修改，请复制草稿后刷新')
                    if not val.strip():
                        val = ''
                    if val == previous:
                        continue
                    db.note_edited(conn, pid)
                conn.execute(f'UPDATE papers SET {field}=? WHERE id=?', (val, pid))
                if field=='read':
                    interests.record(conn,'read',pid,val)
        if 'folders' in request.json:
            conn.execute('DELETE FROM membership WHERE paper=?', (pid,))
            try:
                conn.executemany('INSERT INTO membership VALUES(?,?)',
                                 [(pid, f) for f in set(request.json['folders'])])
            except sqlite3.IntegrityError:
                abort(409, '分类已更改，请刷新后重试')
    return jsonify(ok=True)


@app.post('/api/papers/<int:pid>/download')
def download(pid):
    ensure_pdf(pid, request.json.get('upgrade') is True)
    p = get_paper(pid)
    return jsonify({k:p.get(k) for k in ('filename','file_path','pdf_version','update_pdf','offline')})


def file_digest(src):
    hasher = hashlib.sha256()
    for block in iter(lambda: src.read(1024*1024), b''):
        hasher.update(block)
    return hasher.hexdigest()


def archive_current(conn, pid, trash):
    conn.execute("""INSERT INTO pdf_history(paper,filename,pdf_dir,version,downloaded,digest,trash)
                    SELECT id,filename,pdf_dir,pdf_version,downloaded,digest,?
                    FROM papers WHERE id=? AND filename!=''""", (trash,pid))


def ensure_pdf(pid, upgrade=False):
    with download_locks[pid % len(download_locks)]:
        p = get_paper(pid)
        if p.get('offline'):
            abort(409, '文件暂时离线，请连接原磁盘或重新关联')
        if p['filename'] and not (upgrade and p.get('update_pdf')):
            return p['filename']
        aid = p.get('arxiv')
        version = int(p.get('version') or 0) if aid else 0
        suffix = f'v{version}' if version else ''
        if not aid and not p.get('pdf'):
            abort(400, '此条目仅有外部链接')
        filename = aid.replace('/', '_') + suffix + '.pdf' if aid else f"report-{pid}.pdf"
        folder = db.download_folder()
        if not folder.is_dir():
            abort(400,'下载目录不可用，请在设置中心重新选择')
        path = folder / filename
        if path.exists():
            # A matching filename does not prove identity, even for a well-formed PDF.
            try:
                with path.open('rb') as existing:
                    if existing.read(5) != b'%PDF-' or not len(PdfReader(existing).pages):
                        raise ValueError
            except Exception:
                abort(409, '同名文件无效，已保留原文件，请更名或移走后重试')
            abort(409, '已有同名文件，请从文库导入确认归属或更名后重试')
        else:
            with db.open_atomic(path, 'w+b') as out:
                if aid:
                    with fetch('https://arxiv.org/pdf/' + aid + suffix, stream=True, timeout=(10, 60)) as response:
                        for block in response.iter_content(65536):
                            out.write(block)
                elif p['pdf'] in benchmarks.REPORT_URLS:
                    benchmarks.write_report(p['pdf'], out)
                else:
                    from pi_research import write_pdf
                    write_pdf(p['pdf'], out)
                size = out.tell()
                out.seek(0)
                if not out.read(5).startswith(b'%PDF-'):
                    abort(502, '来源未返回 PDF，请稍后重试')
                out.seek(max(0, size - 2048))
                if b'%%EOF' not in out.read():
                    abort(502, 'PDF 下载不完整，请重试')
        with path.open('rb') as src:
            digest = file_digest(src)
        with db.database() as conn:
            archive_current(conn, pid, False)
            conn.execute('UPDATE papers SET filename=?,downloaded=?,pdf_dir=?,pdf_version=?,digest=? WHERE id=?',
                         (filename, datetime.now().isoformat(timespec='seconds'),
                          str(folder) if folder!=db.PDF else '', version, digest, pid))
    return filename


app.extensions['ensure_pdf'] = ensure_pdf


@app.get('/api/papers/<int:pid>/pdf')
@app.get('/reader/<int:pid>', defaults={'reader': True})
def pdf(pid, reader=False):
    p = get_paper(pid)
    if not p['filename'] or not db.pdf_path(p).is_file():
        abort(404, '本地文件不存在，请重新下载')
    # Existing bookmarks also point at /pdf. Keep downloads and raw requests as PDF bytes.
    navigation = request.headers.get('Sec-Fetch-Dest') == 'document'
    if reader or (navigation and 'raw' not in request.args and 'save' not in request.args):
        return render_template('reader.html', paper=p)
    return send_file(db.pdf_path(p), as_attachment='save' in request.args)


@app.post('/api/papers/<int:pid>/remove-file')
def remove_file(pid):
    with download_locks[pid % len(download_locks)]:
        p = get_paper(pid)
        if p['filename']:
            with db.database() as conn:
                conn.execute("UPDATE papers SET filename='', downloaded='' WHERE id=?", (pid,))
                try:
                    db.pdf_path(p).unlink(missing_ok=True)
                except PermissionError:
                    abort(409, '文件正在使用中，关闭 PDF 后重试')
    return jsonify(ok=True)


@app.get('/api/papers/<int:pid>/preview')
def thumb(pid):
    p = get_paper(pid)
    try:
        path = preview(p)
    except RequestException:
        path = None
    if not path:
        return '', 204, {'Cache-Control': 'private,max-age=3600'}
    with path.open('rb') as image:
        mime = {b'\x89P': 'image/png', b'\xff\xd8': 'image/jpeg', b'RI': 'image/webp'}[image.read(2)]
    return send_file(path, mimetype=mime, max_age=86400)


@app.get('/api/reports')
def report():
    label = '周报' if request.args.get('week') == '1' else '日报'
    sync.write_reports()
    return send_file(db.REPORTS / f'{date.today().isoformat()}-{label}.md', as_attachment=True)


def start_schedulers():
    threading.Thread(target=sync.scheduler, daemon=True).start()
    threading.Thread(target=daily.scheduler, args=(app,), daemon=True).start()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    if args.open:
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', args.port)) == 0:
                webbrowser.open(f'http://127.0.0.1:{args.port}/')
                raise SystemExit
    start_schedulers()
    if args.open:
        threading.Timer(1, webbrowser.open, [f'http://127.0.0.1:{args.port}/']).start()
    app.run(host='127.0.0.1', port=args.port, threaded=True, use_reloader=False, load_dotenv=False)
