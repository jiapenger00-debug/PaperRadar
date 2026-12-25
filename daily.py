"""Opt-in local reading queue. Manual runs and retries always produce review drafts."""
from datetime import date, datetime
import json
import logging
import re
import threading
import time

from flask import Blueprint, abort, current_app, jsonify, render_template, request
from requests import RequestException
from werkzeug.exceptions import HTTPException

from aslite import db
import cloud
import deep_read
from institutions import focused_orgs
import picks
import study
import sync
import translation
import vault

daily = Blueprint('daily', __name__)
DEFAULT = dict(enabled=False, time='08:30', count=1, mode='review', target=None)
gate = threading.Lock()


def settings():
    return json.loads(db.setting('daily_reads',json.dumps(DEFAULT)))


def validate(data):
    enabled, hour, count, mode, target = (data.get(k) for k in DEFAULT)
    if (type(enabled) is not bool or not isinstance(hour,str)
            or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',hour)
            or type(count) is not int or not 1<=count<=3 or mode not in ('review','auto')):
        abort(400,'请检查时间、篇数和发布方式')
    if target is not None:
        if not isinstance(target,dict) or not isinstance(target.get('label'),str) or not 0<len(target['label'])<=600:
            abort(400,'请重新选择飞书目录')
        target = dict(cloud.destination(target),label=target['label'])
    if mode=='auto' and enabled and not (target and cloud.credentials()):
        abort(400,'自动发布需要先配置飞书并选择目标目录')
    if enabled:
        require_model()
    return dict(enabled=enabled,time=hour,count=count,mode=mode,target=target)


def require_model():
    cfg = translation.config()
    if not cfg['providers'][cfg['provider']]['configured'] and not (
            cfg['provider'] in translation.MINIMAX and cfg['fallback'] and cfg['providers']['deepseek']['configured']):
        raise translation.MissingKey('请先在设置中心配置模型密钥')


def candidates():
    library = db.papers()
    with db.database() as conn:
        used = {r[0] for r in conn.execute('SELECT paper FROM daily_reads UNION SELECT paper FROM cloud_docs')}
    selected = [p for p in library if p['id'] not in used and not p['note'] and not p['highlights']
                and (p['filename'] or p.get('arxiv') or p.get('pdf'))]
    picks.rank(library, selected, focused_orgs(sync.sources()), True)
    return [dict(id=p['id'], title=p['title'], date=p['date'], orgs=p['orgs'], pick=p['pick'],
                 url=next(iter(p['links']))) for p in selected]


def history():
    with db.database() as conn:
        rows = conn.execute("""SELECT d.*,json_extract(p.meta,'$.title') AS name,c.state,p.filename
            FROM daily_reads d JOIN papers p ON d.paper=p.id LEFT JOIN cloud_docs c ON d.paper=c.paper
            ORDER BY day DESC,slot LIMIT 90""").fetchall()
    result = []
    for row in rows:
        item = dict(row)
        binding = json.loads(item.pop('state') or '{}')
        if binding and item['status']!='publishing':
            item['url'] = binding['url']
            if 'remote' in binding:
                item.update(status='published',message=binding.get('documentTitle',item['title']))
            else:
                item.update(status='partial',message='文档已创建，写入未完成。请在笔记的飞书面板核对后处理。')
        result.append(item)
    return result


def mark(pid, status, message='', title=None):
    with db.database() as conn:
        conn.execute('UPDATE daily_reads SET status=?, message=?, title=coalesce(?,title) WHERE paper=?',
                     (status,message,title,pid))


def reserve(today, count, ids=None):
    choices = candidates()
    if ids is not None:
        available = {p['id'] for p in choices}
        if (not isinstance(ids,list) or not 1<=len(ids)<=count or
                any(type(pid) is not int or pid not in available for pid in ids) or len(set(ids))!=len(ids)):
            abort(409,'候选论文已变化，请刷新后重新选择')
    else:
        ids = [item['id'] for item in choices[:count]]
    if not ids:
        return []
    with db.database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM daily_reads WHERE day=?',(today,)).fetchone():
            abort(409,'今日已安排精读，请在任务记录中查看或重试')
        jobs = []
        for slot,pid in enumerate(ids,1):
            title = today if len(ids)==1 else f'{today} · {slot:02d}'
            conn.execute("INSERT INTO daily_reads(paper,day,slot,title,status) VALUES(?,?,?,?,'queued')",
                         (pid,today,slot,title))
            jobs.append((pid,title))
        return jobs


def error_message(exc):
    if isinstance(exc,HTTPException):
        return exc.description
    if isinstance(exc,cloud.FeishuError):
        return '飞书写入失败，请检查授权、目录和已创建文档'
    if isinstance(exc,RequestException):
        return '网络请求失败，请检查连接和飞书目录后重试'
    if isinstance(exc,ValueError):
        return str(exc)[:250]
    logging.warning('Daily reading error (%s)',type(exc).__name__)
    return '操作中断，请检查本地 PDF、磁盘和服务状态后重试'


def send(pid,title,target,stamp):
    if not target:
        abort(400,'请先选择并保存飞书发布位置')
    mark(pid,'publishing','正在发布到飞书')
    try:
        info = cloud.publish_note(pid,dict(target,documentTitle=title,stamp=stamp))
    except Exception as exc:
        mark(pid,'draft',error_message(exc))
        raise
    mark(pid,'published','已发布到飞书',title)
    return info['url']


def safe_to_publish(analysis):
    return (not analysis['warning'] and '实验结果' in analysis['result']
            and '模型与方法' in analysis['result'] and len(analysis['result'])>=4)


def process(pid, title, automatic):
    mark(pid,'reading','正在下载 PDF')
    paper = cloud.load_paper(pid)
    if paper['note'] or paper['highlights'] or cloud.binding(pid):
        raise ValueError('已有个人笔记、高亮或云文档，已保留原内容')
    current_app.extensions['ensure_pdf'](pid)
    paper = cloud.load_paper(pid)
    mark(pid,'reading','正在提取 PDF 文字')
    analysis = deep_read.analyze(paper,lambda msg: mark(pid,'reading',msg))
    note = study.report(paper,analysis,personal=False)
    if len(note)>100000:
        raise ValueError('生成的笔记超过 10 万字，请在编辑器中精简')
    auto = bool(automatic and automatic['mode']=='auto')
    ready = auto and safe_to_publish(analysis) and settings()==automatic
    message = analysis['coverage']+f" · {len(analysis['figures'])} 张图 · {analysis['model']}"
    if auto and not ready:
        message = '计划已更改、图表提取失败或证据不足，已转为人工审核'
    with db.database() as conn:
        saved = conn.execute("""UPDATE papers SET note=? WHERE id=? AND note='' AND filename=?
            AND NOT EXISTS(SELECT 1 FROM cloud_docs WHERE paper=?)
            AND NOT EXISTS(SELECT 1 FROM highlights WHERE paper=?)""",
            (note,pid,paper['filename'],pid,pid))
        if not saved.rowcount:
            raise ValueError('精读期间论文或笔记有变动，已保留原内容')
        db.note_edited(conn,pid)
        conn.execute("UPDATE daily_reads SET status=?,message=? WHERE paper=?",
                     ('publishing' if ready else 'draft',message,pid))
    if ready:
        if settings()!=automatic:
            mark(pid,'draft','计划已更改，已转为人工审核')
            return
        # Derive the stamp only from the exact generated text, never from a re-read user edit.
        stamp = cloud.digest(cloud.public_note(dict(note=note)))
        send(pid,title,automatic['target'],stamp)


def worker(app,jobs,automatic):
    with app.app_context():
        for pid,title in jobs:
            try:
                if automatic and settings()!=automatic:
                    mark(pid,'failed','计划已更改，后续任务已停止')
                    continue
                process(pid,title,automatic)
            except Exception as exc:
                # A publish failure leaves the saved draft available without another model call.
                with db.database() as conn:
                    conn.execute("""UPDATE daily_reads SET status='failed',message=?
                        WHERE paper=? AND status IN ('queued','reading')""",(error_message(exc),pid))


def launch(jobs,automatic=None):
    app = current_app._get_current_object()
    threading.Thread(target=worker,args=(app,jobs,automatic),daemon=True).start()


def due(now):
    config = settings()
    if not config['enabled'] or now.strftime('%H:%M')<config['time'] or sync.status()['running']:
        return False
    today = now.date().isoformat()
    with gate:
        with db.database() as conn:
            if conn.execute("""SELECT 1 FROM daily_reads WHERE day=? OR
                    status IN ('reading','queued','publishing')""",(today,)).fetchone():
                return False
        jobs = reserve(today,config['count'])
        if jobs:
            launch(jobs,config)
        return bool(jobs)


def recover():
    with db.database() as conn:
        conn.execute("""UPDATE daily_reads SET status='failed',message='上次精读中断，可手动重试'
                        WHERE status IN ('queued','reading')""")
        conn.execute("""UPDATE daily_reads SET status='draft',message='上次发布中断，请核对飞书后再操作'
                        WHERE status='publishing'""")


def scheduler(app):
    with app.app_context():
        recover()
        while True:
            try:
                due(datetime.now())
            except Exception as exc:
                logging.warning('Daily schedule error (%s)',type(exc).__name__)
            time.sleep(60)


@daily.get('/daily')
def dashboard():
    return render_template('daily.html')


@daily.route('/api/daily',methods=['GET','POST'])
def state():
    if request.method=='POST':
        db.set_value('daily_reads',json.dumps(validate(request.json)))
    cfg = translation.config()
    model = cfg['providers'][cfg['provider']]
    return jsonify(config=settings(),today=date.today().isoformat(),jobs=history(),model=model['model'],
                   fallback=cfg['provider'] in translation.MINIMAX and cfg['fallback'],
                   ready=bool(cloud.credentials()),managed=bool(vault.read('feishu')),syncing=sync.status()['running'],
                   syncEnabled=db.setting('auto','1')=='1')


@daily.get('/api/daily/candidates')
def suggest():
    return jsonify(items=candidates())


@daily.post('/api/daily/run')
def run():
    require_model()
    with gate:
        jobs = reserve(date.today().isoformat(),settings()['count'],request.json.get('ids'))
        if not jobs:
            abort(409,'没有符合条件的论文，请同步文库后重试')
        launch(jobs)
    return jsonify(ok=True),202


@daily.post('/api/daily/<int:pid>/retry')
def retry(pid):
    require_model()
    with gate, db.database() as conn:
        job = conn.execute("SELECT * FROM daily_reads WHERE paper=? AND status='failed'",(pid,)).fetchone()
        if not job or cloud.binding(pid):
            abort(409,'该任务不可重试，请刷新')
        conn.execute("UPDATE daily_reads SET status='queued',message='' WHERE paper=?",(pid,))
    launch([(pid,job['title'])])
    return jsonify(ok=True),202


@daily.post('/api/daily/<int:pid>/publish')
def publish(pid):
    data = request.json
    title = data.get('documentTitle')
    target = settings()['target']
    if not isinstance(title,str) or not title.strip() or not target or target!=data.get('target'):
        abort(409,'请核对名称与保存的发布目录，重新预览')
    with gate, db.database() as conn:
        changed = conn.execute("UPDATE daily_reads SET status='publishing' WHERE paper=? AND status='draft'",(pid,))
        if not changed.rowcount:
            abort(409,'请刷新后确认草稿状态')
    try:
        url = send(pid,title.strip(),target,data.get('stamp'))
    except cloud.FeishuError as exc:
        return cloud.failure(exc)
    return jsonify(url=url)
