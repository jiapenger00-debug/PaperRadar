"""Restore trusted PaperRadar exports to an independent, inert library."""
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile, BadZipFile

from flask import Blueprint, abort, jsonify, request
from aslite import db
from library import file_digest, reserved

migration=Blueprint('migration',__name__)


def validate(root):
    path=root/'library.sqlite3'
    if not path.is_file():
        abort(400,'未找到文库数据库')
    with closing(sqlite3.connect(path)) as con:
        con.row_factory=sqlite3.Row
        con.execute('PRAGMA trusted_schema=OFF')
        with db.database() as live:
            allowed=set(live.execute("SELECT type,name FROM sqlite_master").fetchall())
        allowed={tuple(r) for r in allowed}
        for kind,name,sql in con.execute('SELECT type,name,sql FROM sqlite_master'):
            if (kind,name) not in allowed or 'VIRTUAL TABLE' in (sql or '').upper():
                abort(400,'备份包含未知的数据库结构')
            if kind=='trigger':
                with db.database() as live:
                    if live.execute("SELECT sql FROM sqlite_master WHERE name=?",(name,)).fetchone()[0]!=sql:
                        abort(400,'备份触发器与当前版本不符')
        if con.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or con.execute('PRAGMA foreign_key_check').fetchone():
            abort(400,'数据库完整性检查未通过')
        count=0
        for table in ('papers','pdf_history'):
            if table=='pdf_history' and not con.execute("SELECT 1 FROM sqlite_master WHERE name='pdf_history'").fetchone():
                continue
            for row in con.execute(f"SELECT * FROM {table} WHERE filename!=''"):
                name=row['filename']
                file=root/'pdf'/name
                if row['pdf_dir'] or file.name!=name or not file.is_file() or file.suffix.lower()!='.pdf':
                    abort(400,'缺少 PDF 或文件路径无效')
                with file.open('rb') as f:
                    if f.read(5)!=b'%PDF-':
                        abort(400,'PDF 格式错误')
                    f.seek(0)
                    if 'digest' in row.keys() and row['digest'] and file_digest(f)!=row['digest']:
                        abort(400,'PDF 指纹与备份记录不一致')
                count+=1
        for pid,meta,note in con.execute('SELECT id,meta,note FROM papers'):
            p=json.loads(meta)
            if set(p)&{'id','pdf_dir','filename','file_path'} or any(not u.startswith(('https://','http://','/desk#')) for u in p['links']):
                abort(400,'书目中存在不支持的路径')
            for name in re.findall(fr'/api/papers/{pid}/images/([0-9a-f]{{64}}\.png)',note):
                if not (root/'images'/str(pid)/name).is_file():
                    abort(400,'备份缺少笔记图片')
        con.execute("DELETE FROM settings WHERE key IN ('pdf_dir','proxy')")
        con.execute("INSERT OR REPLACE INTO settings VALUES('auto','0')")
        row=con.execute("SELECT value FROM settings WHERE key='daily_reads'").fetchone()
        if row:
            con.execute("UPDATE settings SET value=? WHERE key='daily_reads'",
                        (json.dumps(dict(json.loads(row[0]),enabled=False)),))
        con.execute("UPDATE daily_reads SET status='failed' WHERE status IN ('queued','reading','publishing')")
        con.commit()
        return count


@migration.post('/api/preferences/restore')
def restore():
    archive=request.files.get('file')
    if not archive:
        abort(400,'请选择自己导出的 ZIP 备份')
    base=db.DATA/'restored'
    base.mkdir(exist_ok=True)
    try:
        with TemporaryDirectory(dir=base) as tmp:
            root=Path(tmp)/'copy'
            data=root/'data'
            data.mkdir(parents=True)
            with ZipFile(archive.stream) as z:
                if len(z.infolist())>100000 or sum(i.file_size for i in z.infolist())>min(8*1024**3,shutil.disk_usage(base).free-128*1024**2):
                    abort(413,'备份过大或空间不足')
                for info in z.infolist():
                    name=info.filename
                    if not re.fullmatch(r'library\.sqlite3|pdf/[^\\/:*?"<>|\x00-\x1f]+\.pdf|images/[0-9]+/[0-9a-f]{64}\.png',name,re.I):
                        abort(400,'不是有效的 PaperRadar 备份')
                    out=data/name
                    if reserved(out.name) or out.exists():
                        abort(400,'备份含保留名称或重复文件')
                    out.parent.mkdir(parents=True,exist_ok=True)
                    with z.open(info) as src,out.open('xb') as dst:
                        shutil.copyfileobj(src,dst)
            count=validate(data)
            if getattr(sys,'frozen',False):
                shutil.copyfile(sys.executable,root/'PaperRadar.exe')
            final=base/('PaperRadar-'+uuid4().hex[:10])
            root.rename(final)
            return jsonify(folder=str(final),count=count,desktop=(final/'PaperRadar.exe').exists())
    except (BadZipFile,RuntimeError,KeyError,TypeError,sqlite3.Error,ValueError,OSError):
        abort(400,'恢复未完成，请检查备份完整性、版本及磁盘空间')

