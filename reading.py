"""Per-paper reading position, text-layer highlights and local Markdown export."""
from io import BytesIO
import base64
import hashlib
from zipfile import ZipFile
from PIL import Image
import json
import re

from flask import Blueprint, abort, jsonify, request, send_file

from aslite import db
from discovery import search_text
from interests import record

reading = Blueprint('reading', __name__, url_prefix='/api/papers/<int:pid>')


@reading.before_request
def check_paper():
    if request.endpoint == 'reading.image_upload':
        request.max_content_length = 12 * 1024 * 1024
    if not db.paper(request.view_args['pid']):
        abort(404, '找不到这条记录')
    if request.method == 'POST' and not isinstance(request.json, dict):
        abort(400, '请检查笔记数据')


@reading.post('/progress')
def progress(pid):
    page, pages = request.json.get('page'), request.json.get('pages')
    if type(page) is not int or type(pages) is not int or not 1 <= page <= pages <= 1000000:
        abort(400, '页码超出范围')
    with db.database() as conn:
        conn.execute('INSERT OR REPLACE INTO reading_progress VALUES(?,?,?)', (pid, page, pages))
    return jsonify(ok=True)


def field(key, limit):
    value = request.json.get(key, '')
    if not isinstance(value, str) or len(value) > limit:
        abort(400, '笔记格式或长度有误')
    return value.strip()


def positions():
    anchors = request.json.get('anchors')
    if not isinstance(anchors, list) or not anchors:
        abort(400, '未找到高亮位置')
    previous = 0
    result = []
    for a in anchors:
        if not isinstance(a, dict):
            abort(400, '高亮位置无效')
        page, start, quote = a.get('page'), a.get('start'), a.get('quote')
        if (type(page) is not int or not previous < page <= 1000000
                or type(start) is not int or not 0 <= start <= 10000000
                or not isinstance(quote, str) or not quote):
            abort(400, '高亮位置无效')
        result.append(dict(page=page, start=start, quote=quote))
        previous = page
    return result


def notes(pid):
    with db.database() as conn:
        rows = conn.execute("""SELECT id,page,anchors,source,translation,comment FROM highlights
                               WHERE paper=? ORDER BY page,json_extract(anchors,'$[0].start'),id""",
                            (pid,))
        return [dict(row, anchors=json.loads(row['anchors'])) for row in rows]


def notebook(papers, terms, section):
    """Group matching notes by paper, without returning PDF text-layer coordinates."""
    by_paper = {}
    if section != 'paper':
        with db.database() as conn:
            rows = conn.execute("""
                SELECT paper,id,page,json_extract(anchors,'$[#-1].page') AS last_page,
                       source,translation,comment FROM highlights
                ORDER BY paper,page,json_extract(anchors,'$[0].start'),id
            """)
            for row in rows:
                if section != 'comment' or row['comment']:
                    by_paper.setdefault(row['paper'], []).append(dict(row))
    for paper in papers:
        title = search_text(' '.join([paper['title'], *paper.get('shortnames', [])]))
        missing = [term for term in terms if term not in title]
        show_note = section in ('', 'paper') and bool(paper['note'].strip())
        excerpts = by_paper.get(paper['id'], [])
        if missing:
            general = search_text(paper['note'])
            show_note = show_note and all(term in general for term in missing)
            matches = []
            for note in excerpts:
                content = note['comment'] if section == 'comment' else ' '.join(
                    note[k] for k in ('source', 'translation', 'comment'))
                content = search_text(content)
                if all(term in content for term in missing):
                    matches.append(note)
            excerpts = matches
        if show_note or excerpts:
            paper.update(show_note=show_note, excerpts=excerpts)
            yield paper


@reading.route('/highlights', methods=['GET', 'POST'])
def highlights(pid):
    if request.method == 'GET' and request.args.get('include_note') == '1':
        return jsonify(note=db.paper(pid)['note'], highlights=notes(pid))
    if request.method == 'POST':
        anchors = positions()
        source = field('source', 6000)
        if not source:
            abort(400, '请选择原文')
        with db.database() as conn:
            # Re-selecting a saved passage can add a translation, never erase a user's note.
            conn.execute("""
                INSERT INTO highlights(paper,page,anchors,source,translation,comment)
                VALUES(?,?,?,?,?,?) ON CONFLICT(paper,anchors) DO UPDATE SET
                translation=coalesce(nullif(excluded.translation,''),highlights.translation)
            """, (pid, anchors[0]['page'], json.dumps(anchors, ensure_ascii=False),
                  source, field('translation', 12000), field('comment', 6000)))
            db.note_edited(conn, pid)
            record(conn,'highlight',pid)
    return jsonify(notes(pid))


@reading.post('/highlights/<int:nid>')
def edit_highlight(pid, nid):
    with db.database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT comment FROM highlights WHERE paper=? AND id=?', (pid, nid)).fetchone()
        if not row:
            abort(404, '这条笔记已不存在')
        if request.json.get('previous_comment', row['comment']) != row['comment']:
            abort(409, '批注已在其他页面修改，请复制草稿后刷新')
        if request.json.get('delete') is True:
            conn.execute('DELETE FROM highlights WHERE paper=? AND id=?', (pid, nid))
            if not conn.execute('SELECT 1 FROM highlights WHERE paper=?',(pid,)).fetchone():
                record(conn,'highlight',pid,0)
        elif 'comment' in request.json:
            conn.execute('UPDATE highlights SET comment=? WHERE paper=? AND id=?',
                         (field('comment', 6000), pid, nid))
        else:
            abort(400, '缺少批注')
        db.note_edited(conn, pid)
    return jsonify(notes(pid))


def markdown(text):
    # Keep PDF text and model output literal, even in renderers that allow HTML.
    return re.sub(r'([\\*\x60_{}\[\]<>#|~])', r'\\\1', text).replace('\n', '\n> ')


@reading.get('/history')
def history(pid):
    with db.database() as conn:
        return jsonify([dict(row) for row in conn.execute(
            'SELECT id,archived,content FROM note_history WHERE paper=? ORDER BY id DESC', (pid,))])


@reading.route('/template', methods=['GET', 'POST'])
def template(pid):
    if request.method == 'POST':
        text = field('template', 8000)
        db.set_value('note_template', text)
    default = '# {标题}\n\n{来源}\n\n## 主要贡献\n\n## 方法与实验\n\n## 局限与疑问\n\n## 我的想法\n'
    return jsonify(template=db.setting('note_template') or default)


def image_path(pid, name):
    if not re.fullmatch(r'[0-9a-f]{64}\.png', name):
        abort(404)
    return db.DATA / 'images' / str(pid) / name


def store_image(pid, raw):
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('图片最大 8 MB')
    buffer = BytesIO()
    try:
        with Image.open(BytesIO(raw), formats=['PNG', 'JPEG', 'WEBP']) as img:
            if img.width * img.height > 16000000:
                raise ValueError('图片不得超过 1600 万像素')
            img.convert('RGBA').save(buffer, format='PNG')
    except (Image.DecompressionBombError, OSError, SyntaxError):
        raise ValueError('请选择有效的 PNG、JPEG 或 WebP 图片') from None
    content = buffer.getvalue()
    name = hashlib.sha256(content).hexdigest() + '.png'
    file = image_path(pid, name)
    file.parent.mkdir(parents=True, exist_ok=True)
    if not file.exists():
        with db.open_atomic(file) as stream:
            stream.write(content)
    return f'/api/papers/{pid}/images/{name}'


@reading.post('/images')
def image_upload(pid):
    raw = base64.b64decode(field('data', 12 * 1024 * 1024), validate=True)
    return jsonify(url=store_image(pid, raw))


@reading.get('/images/<name>')
def image_read(pid, name):
    file = image_path(pid, name)
    if not file.is_file():
        abort(404)
    return send_file(file, mimetype='image/png')


@reading.get('/highlights.md')
def export(pid):
    paper = db.paper(pid)
    lines = ['# ' + markdown(paper['title']), '']
    if paper.get('arxiv'):
        lines.extend([f"[arXiv {paper['arxiv']}](https://arxiv.org/abs/{paper['arxiv']})", ''])
    elif paper['links']:
        lines.extend([f"[查看原文](<{next(iter(paper['links']))}>)", ''])
    if paper['note']:
        lines.extend(['## 阅读笔记', '', paper['note'], ''])
    for note in notes(pid):
        first, last = note['anchors'][0]['page'], note['anchors'][-1]['page']
        pages = str(first) if first == last else f'{first}–{last}'
        url = f"{request.host_url}reader/{pid}#page={first}&note={note['id']}"
        lines.extend([f'## [第 {pages} 页]({url})', ''])
        for key, label in [('source', '原文'), ('translation', '译文'), ('comment', '批注')]:
            if note[key]:
                lines.extend([f'**{label}**', '', '> ' + markdown(note[key]), ''])
    body = '\n'.join(lines)
    prefix = f'/api/papers/{pid}/images/'
    body = body.replace(f'](/reader/{pid}#', f']({request.host_url}reader/{pid}#')
    if request.args.get('zip') == '1':
        bundle = BytesIO()
        with ZipFile(bundle, 'w') as archive:
            total = 0
            for name in set(re.findall(prefix + r'([a-f0-9]{64}\.png)', body)):
                file = image_path(pid, name)
                if not file.is_file():
                    abort(404, '笔记中的图片已丢失')
                total += file.stat().st_size
                if total > 128 * 1024 * 1024:
                    abort(413, '图片总大小超过 128 MB')
                archive.write(file, 'images/' + name)
            archive.writestr('notes.md', body.replace(prefix, 'images/'))
        bundle.seek(0)
        return send_file(bundle, mimetype='application/zip', as_attachment=True,
                         download_name=f'PaperRadar-{pid}.zip')
    body = body.replace('](' + prefix, '](' + request.host_url + prefix[1:])
    return send_file(BytesIO(body.encode('utf-8')), mimetype='text/markdown',
                     as_attachment=True, download_name=f'PaperRadar-{pid}.md')
