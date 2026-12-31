"""Non-secret first-run settings, connectivity checks and portable library snapshots."""
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile, TemporaryDirectory, SpooledTemporaryFile
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED

from flask import Blueprint, abort, jsonify, request, send_file
import requests

from aslite import db
from discovery import TOPICS
from institutions import INSTITUTIONS, paper_affiliations
import picks
import sync

preferences = Blueprint('preferences',__name__)
VERSION = '1.6.0'


def proxy_value(raw):
    if not isinstance(raw,str) or len(raw)>300:
        abort(400,'请检查代理地址')
    value = raw.strip().rstrip('/')
    if not value:
        return ''
    url = urlsplit(value)
    if (url.scheme not in ('http','https') or not url.hostname or not url.port or url.username is not None
            or url.query or url.path or url.fragment or re.search(r'[\s\\]',value)):
        abort(400,'代理格式示例为 http://127.0.0.1:7982，请勿填写密码')
    return value


def folder_value(raw):
    if not isinstance(raw,str):
        abort(400,'请填写本机文件夹路径')
    if not raw.strip():
        return ''
    path = Path(raw.strip())
    if not path.is_absolute() or str(path).startswith('\\\\'):
        abort(400,'请填写本机绝对路径，例如 D:\\Papers')
    try:
        path = path.resolve()
        path.mkdir(parents=True,exist_ok=True)
        with NamedTemporaryFile(dir=path):
            pass
    except (OSError,ValueError):
        abort(400,'无法使用此文件夹，请检查路径和写入权限')
    return '' if path==db.PDF else str(path)


@preferences.route('/api/preferences',methods=['GET','POST'])
def general():
    known = [o['name'] for o in INSTITUTIONS]
    if request.method=='POST':
        data = request.json
        if not isinstance(data,dict):
            abort(400,'请检查设置')
        if data.get('finish') is True:
            db.set_value('welcome','done')
            return jsonify(ok=True)
        topics,focus = data.get('topics'),data.get('focus')
        allowed = set(known).union(paper_affiliations())
        if (not isinstance(topics,list) or not topics or not all(isinstance(t,str) and t in TOPICS for t in topics)
                or not isinstance(focus,list) or not all(isinstance(f,str) and f in allowed for f in focus)
                or type(data.get('auto')) is not bool):
            abort(400,'请至少勾选一个方向，并检查重点机构和自动同步设置')
        proxy = proxy_value(data.get('proxy'))
        folder = folder_value(data.get('folder'))
        with db.database() as conn:
            prefs = conn.execute("SELECT value FROM settings WHERE key='picks'").fetchone()
            updated = dict(json.loads(prefs[0]) if prefs else picks.DEFAULT,topics=topics)
            conn.executemany('INSERT OR REPLACE INTO settings VALUES(?,?)',[
                ('proxy',proxy),('auto',str(int(data['auto']))),('pdf_dir',folder),
                ('focus_orgs',json.dumps(sorted(set(focus)))),('picks',json.dumps(updated))])
    chosen = json.loads(db.setting('focus_orgs',json.dumps(known)))
    return jsonify(welcome=db.setting('welcome')=='pending',topics=list(TOPICS),
                   selected=picks.settings()['topics'],orgs=list(dict.fromkeys(known+chosen)),focus=chosen,
                   proxy=db.setting('proxy'),envProxy=bool(os.getenv('RADAR_PROXY')),
                   folder=str(db.download_folder()),defaultFolder=str(db.PDF),version=VERSION,
                   auto=db.setting('auto','1')=='1',last=db.setting('last_sync'),syncing=sync.status()['running'])


@preferences.post('/api/preferences/network')
def check_network():
    proxy = os.getenv('RADAR_PROXY') or proxy_value(request.json.get('proxy',''))
    try:
        with requests.get('https://arxiv.org/robots.txt',stream=True,timeout=(4,6),
                          proxies={'https':proxy} if proxy else None) as result:
            if result.status_code!=200 or urlsplit(result.url).hostname!='arxiv.org':
                abort(502,'arXiv 未正常响应，请检查网络或代理')
    except requests.RequestException:
        abort(502,'暂时无法连接 arXiv，可检查代理或稍后重试')
    return jsonify(ok=True)


@preferences.post('/api/preferences/backup')
def backup():
    """Take a consistent SQLite snapshot including WAL changes. No environment files."""
    out = SpooledTemporaryFile(max_size=8*1024**2)
    try:
        with TemporaryDirectory() as tmp, ZipFile(out,'w',compression=ZIP_DEFLATED) as archive:
            path = Path(tmp)/'library.sqlite3'
            snapshot = sqlite3.connect(path)
            snapshot.row_factory = sqlite3.Row
            try:
                with db.database() as conn:
                    conn.backup(snapshot)
                names = set()
                for table in ('papers','pdf_history'):
                    for row in snapshot.execute(f"SELECT id,filename,pdf_dir,digest FROM {table} WHERE filename!=''").fetchall():
                        file = db.pdf_path(row)
                        if not file.is_file() or file.suffix.lower()!='.pdf' or file.name!=row['filename']:
                            abort(409,'备份未完成，请重新连接或关联文件：'+file.name)
                        name = file.name
                        while name.casefold() in names:
                            name = str(row['id'])+'-'+name
                        names.add(name.casefold())
                        digest=sha256()
                        with file.open('rb') as src, archive.open('pdf/'+name,'w',force_zip64=True) as dest:
                            for chunk in iter(lambda:src.read(1024*1024),b''):
                                digest.update(chunk)
                                dest.write(chunk)
                        if row['digest'] and row['digest']!=digest.hexdigest():
                            abort(409,'备份未完成，原文内容已变化，请检查文件：'+file.name)
                        snapshot.execute(f"UPDATE {table} SET pdf_dir='',filename=? WHERE id=?",(name,row['id']))
                snapshot.execute("DELETE FROM settings WHERE key IN ('proxy','pdf_dir')")
                schedule = snapshot.execute("SELECT value FROM settings WHERE key='daily_reads'").fetchone()
                if schedule:
                    snapshot.execute("UPDATE settings SET value=? WHERE key='daily_reads'",
                                     (json.dumps(dict(json.loads(schedule[0]),enabled=False)),))
                for pid,note in snapshot.execute("SELECT id,note FROM papers WHERE note!=''"):
                    for image in re.findall(fr'/api/papers/{pid}/images/([0-9a-f]{{64}}\.png)',note):
                        if not (db.DATA/'images'/str(pid)/image).is_file():
                            abort(409,f'备份未完成，第 {pid} 篇文献的笔记图片缺失')
                snapshot.commit()
            finally:
                snapshot.close()
            archive.write(path,path.name)
            for file in (db.DATA/'images').glob('*/*.png'):
                if file.parent.name.isdecimal() and re.fullmatch(r'[0-9a-f]{64}\.png',file.name):
                    archive.write(file,file.relative_to(db.DATA).as_posix())
        out.seek(0)
        return send_file(out,as_attachment=True,download_name=f'PaperRadar-{date.today()}.zip',
                         mimetype='application/zip',max_age=0)
    except Exception:
        out.close()
        raise
