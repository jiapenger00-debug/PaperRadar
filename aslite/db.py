"""SQLite storage and atomic files, adapted from arxiv-sanity-lite/aslite/db.py."""
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path

# A one-file build extracts read-only assets into a temporary directory.
# Keep the database, PDFs and credentials beside the executable across launches.
RESOURCES = Path(__file__).resolve().parents[1]
ROOT = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else RESOURCES
DATA = Path(os.environ.get('RADAR_DATA', ROOT / 'data')).resolve()
PDF = DATA / 'pdf'
THUMBS = DATA / 'thumbs'
REPORTS = DATA / 'reports'


def resource(name):
    local = ROOT / name
    return local if local.is_file() else RESOURCES / name


@contextmanager
def open_atomic(filepath, mode='wb', **kwargs):
    """Only publish fully written files, including when two workers race."""
    fd, name = tempfile.mkstemp(dir=filepath.parent)
    try:
        with os.fdopen(fd, mode, **kwargs) as f:
            yield f
        os.replace(name, filepath)
    finally:
        Path(name).unlink(missing_ok=True)


@contextmanager
def database():
    conn = sqlite3.connect(DATA / 'library.sqlite3', timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    for folder in (PDF, THUMBS, REPORTS):
        folder.mkdir(parents=True, exist_ok=True)
    with database() as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS papers(
                id INTEGER PRIMARY KEY, meta TEXT NOT NULL, added TEXT, changed TEXT,
                saved INTEGER DEFAULT 0, read INTEGER DEFAULT 0, note TEXT DEFAULT '',
                downloaded TEXT DEFAULT '', filename TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS pdf_history(
                id INTEGER PRIMARY KEY, paper INTEGER REFERENCES papers ON DELETE CASCADE,
                filename TEXT, pdf_dir TEXT, version INTEGER, downloaded TEXT, digest TEXT, trash INTEGER
            );
            CREATE TABLE IF NOT EXISTS aliases(
                key TEXT PRIMARY KEY, paper INTEGER REFERENCES papers ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS folders(
                id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE NOT NULL
            );
            CREATE TABLE IF NOT EXISTS membership(
                paper INTEGER REFERENCES papers ON DELETE CASCADE,
                folder INTEGER REFERENCES folders ON DELETE CASCADE,
                PRIMARY KEY(paper,folder)
            );
            CREATE TABLE IF NOT EXISTS sources(
                name TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1, checked TEXT,
                error TEXT DEFAULT '', count INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            INSERT OR IGNORE INTO settings(key,value)
                SELECT 'welcome', CASE WHEN EXISTS(SELECT 1 FROM papers)
                    OR EXISTS(SELECT 1 FROM settings) THEN 'done' ELSE 'pending' END;
            CREATE TABLE IF NOT EXISTS translations(
                paper INTEGER REFERENCES papers ON DELETE CASCADE,
                fingerprint TEXT NOT NULL, result TEXT NOT NULL,
                PRIMARY KEY(paper, fingerprint)
            );
            CREATE TABLE IF NOT EXISTS reading_progress(
                paper INTEGER PRIMARY KEY REFERENCES papers ON DELETE CASCADE,
                page INTEGER NOT NULL, pages INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS highlights(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE,
                page INTEGER NOT NULL, anchors TEXT NOT NULL, source TEXT NOT NULL,
                translation TEXT NOT NULL DEFAULT '', comment TEXT NOT NULL DEFAULT '',
                UNIQUE(paper, anchors)
            );
            CREATE TABLE IF NOT EXISTS note_activity(
                paper INTEGER PRIMARY KEY REFERENCES papers ON DELETE CASCADE,
                edited TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS interest_signals(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL, sample TEXT NOT NULL, amount INTEGER NOT NULL,
                touched INTEGER NOT NULL, UNIQUE(kind,sample)
            );
            INSERT OR IGNORE INTO interest_signals(kind,sample,amount,touched)
                SELECT 'prior',CAST(p.id AS TEXT),1,CAST(strftime('%s','now') AS INTEGER)
                FROM papers p LEFT JOIN reading_progress r ON r.paper=p.id
                WHERE NOT EXISTS(SELECT 1 FROM settings WHERE key='learn_interests')
                AND (p.read=1 OR r.page>1 OR EXISTS(SELECT 1 FROM highlights WHERE paper=p.id));
            INSERT OR IGNORE INTO settings VALUES('learn_interests','1');
            DELETE FROM interest_signals WHERE touched<CAST(strftime('%s','now') AS INTEGER)-15552000;
            CREATE TABLE IF NOT EXISTS note_history(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper INTEGER REFERENCES papers ON DELETE CASCADE,
                content TEXT NOT NULL, archived TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS studies(
                paper INTEGER PRIMARY KEY REFERENCES papers ON DELETE CASCADE,
                signature TEXT NOT NULL, result TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS study_parts(
                paper INTEGER REFERENCES papers ON DELETE CASCADE,
                fingerprint TEXT NOT NULL, result TEXT NOT NULL,
                PRIMARY KEY(paper, fingerprint)
            );
            CREATE TABLE IF NOT EXISTS daily_reads(
                paper INTEGER PRIMARY KEY REFERENCES papers ON DELETE CASCADE,
                day TEXT NOT NULL, slot INTEGER NOT NULL, title TEXT NOT NULL,
                status TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
                UNIQUE(day,slot)
            );
            CREATE TABLE IF NOT EXISTS cloud_docs(
                paper INTEGER PRIMARY KEY REFERENCES papers ON DELETE CASCADE,
                state TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS versions ON note_history(paper,id);
            CREATE TRIGGER IF NOT EXISTS archive_note BEFORE UPDATE OF note ON papers
            WHEN OLD.note != NEW.note AND OLD.note != ''
            BEGIN
                INSERT INTO note_history(paper,content,archived)
                VALUES(OLD.id,OLD.note,datetime('now','localtime'));
                DELETE FROM note_history WHERE paper=OLD.id AND id NOT IN
                    (SELECT id FROM note_history WHERE paper=OLD.id ORDER BY id DESC LIMIT 30);
            END;
        """)


        if 'pdf_dir' not in {row[1] for row in db.execute('PRAGMA table_info(papers)')}:
            db.execute("ALTER TABLE papers ADD COLUMN pdf_dir TEXT DEFAULT ''")


        columns = {r[1] for r in db.execute('PRAGMA table_info(papers)')}
        for field, kind in (('pdf_version','INTEGER DEFAULT 0'), ('digest',"TEXT DEFAULT ''")):
            if field not in columns:
                db.execute(f'ALTER TABLE papers ADD COLUMN {field} {kind}')


def download_folder():
    return Path(setting('pdf_dir') or PDF)


def pdf_path(p):
    return Path(p['pdf_dir'] or PDF) / p['filename']


def setting(key, default=''):
    with database() as db:
        row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return row[0] if row else default


def set_value(key, value):
    with database() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (key, value))


def note_edited(conn, pid):
    conn.execute('INSERT OR REPLACE INTO note_activity VALUES(?,?)',
                 (pid, datetime.now().isoformat()))


def identity_keys(item):
    if item.get('arxiv'):
        yield 'arxiv:' + item['arxiv']
    if item.get('doi'):
        yield 'doi:' + item['doi'].lower()
    for link, label in item['links'].items():
        if (label in ('项目', '代码') and item['kind'] == '论文') or (label == '项目' and item['kind']=='代码'):
            continue
        yield 'url:' + link.split('#')[0].rstrip('/')
    # Avoid merging e.g. different projects' release tags.
    if not item.get('catalog_only') and item['kind'] in ('论文', '研究动态', '技术报告'):
        title = re.sub(r'[\W_]+', '', item['title'].casefold())
        if len(title) >= 25:
            yield 'title:' + title


def merge(old, new):
    # Prefer an arXiv record and never downgrade the bibliographic metadata.
    preferred = not new.get('catalog_only') and (old['kind'] != '论文' or (
        new['kind'] == '论文' and new.get('version', 0) >= old.get('version', 0)))
    first, second = (new, old) if preferred else (old, new)
    result = {**second, **{k: v for k, v in first.items() if v}}
    if not first.get('announcement'):
        result.pop('announcement', None)
    if not first.get('catalog_only'):
        result.pop('catalog_only', None)
    for key in ('orgs', 'topics', 'categories', 'classics', 'shortnames'):
        if key in old or key in new:
            result[key] = list(dict.fromkeys(old.get(key, []) + new.get(key, [])))
    if len(result['topics']) > 1 and '通用 AI' in result['topics']:
        result['topics'].remove('通用 AI')
    result['links'] = {**old['links'], **new['links']}
    for key in ('votes', 'stars', 'citations', 'venue'):
        if key in new:
            result[key] = new[key]
    return result


def store(items, connection=None):
    now = datetime.now().isoformat(timespec='seconds')
    ids = []
    with (database() if connection is None else nullcontext(connection)) as db:
        if not db.in_transaction:
            db.execute('BEGIN IMMEDIATE')
        for item in items:
            keys = list(identity_keys(item))
            row = None
            for key in keys:
                row = db.execute('SELECT id,meta FROM aliases JOIN papers ON paper=id WHERE key=?',
                                 (key,)).fetchone()
                if row:
                    # Distinct arXiv IDs win over a coincidentally identical title.
                    previous_id = json.loads(row['meta']).get('arxiv')
                    if previous_id and item.get('arxiv') and previous_id != item['arxiv']:
                        row = None
                        continue
                    break
            if row:
                pid = row['id']
                old = json.loads(row['meta'])
                updated = merge(old, item)
                if updated != old:
                    db.execute('UPDATE papers SET meta=?,changed=? WHERE id=?',
                               (json.dumps(updated), now, pid))
            else:
                pid = db.execute('INSERT INTO papers(meta,added,changed) VALUES(?,?,?)',
                                 (json.dumps(item), now, now)).lastrowid
            db.executemany('INSERT OR IGNORE INTO aliases VALUES(?,?)', [(k, pid) for k in keys])
            ids.append(pid)
    return list(dict.fromkeys(ids))


def unpack(row):
    entry = dict(row)
    entry.update(json.loads(entry.pop('meta')))
    if entry['filename']:
        path = pdf_path(entry)
        entry['file_path'] = str(path)
        if not path.is_file():
            entry.update(filename='', offline=True)
        if entry.get('arxiv') and int(entry.get('version') or 0) > entry['pdf_version']:
            entry['update_pdf'] = True
    return entry


PAPER_QUERY = """
    SELECT p.*, r.page AS last_page, r.pages AS page_count, n.edited AS note_edited,
           (SELECT count(*) FROM highlights WHERE paper=p.id) AS highlights
    FROM papers p LEFT JOIN reading_progress r ON r.paper=p.id
    LEFT JOIN note_activity n ON n.paper=p.id
"""


def paper(pid):
    with database() as db:
        row = db.execute(PAPER_QUERY + ' WHERE p.id=?', (pid,)).fetchone()
        if row:
            return unpack(row)


def papers():
    with database() as db:
        rows = db.execute(PAPER_QUERY).fetchall()
        assigned = {}
        for pid, folder in db.execute('SELECT paper,folder FROM membership'):
            assigned.setdefault(pid, []).append(folder)
    return [dict(unpack(row), folders=assigned.get(row['id'], [])) for row in rows]
