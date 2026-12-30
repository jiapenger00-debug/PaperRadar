"""Index curated GitHub reading lists, enriching only missing records via arXiv."""
from datetime import date
from html import unescape
import json
import re

from aslite import db
from aslite.arxiv import get_response, parse_response
from aslite.net import fetch
from discovery import from_arxiv, item

COMPANION = 'chonghanqin/Awesome-Agentic-Robots'
EMBODIED = 'NJUAgent/Awesome-Embodied-Agents'
AGENTIC = 'YanjieZe/awesome-agentic-robotics'
ROBOT_LISTS = (COMPANION, EMBODIED, AGENTIC)
CATALOGS = {
    'keon/awesome-physical-ai': ('Physical AI', '具身智能'),
    'Psi-Robot/Awesome-VLA-Papers': ('VLA', '具身智能'),
    'xlite-dev/Awesome-LLM-Inference': ('LLM 推理优化', '推理优化'),
    COMPANION: ('Agentic Robots · 综述配套清单', '具身智能'),
    EMBODIED: ('Embodied Agents · 机器人方向', '具身智能'),
    AGENTIC: ('Agentic Robotics · 近期 120 篇', '具身智能'),
}
ARXIV = re.compile(r'https?://(?:(?:www|browse|export)\.)?arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?\b', re.I)
CODE = re.compile(r'https://github\.com/[\w.-]+/[\w.-]+(?:/[^\s)<>"\x27]*)?', re.I)
PROJECT = re.compile(r'\[[^]\n]*(?:website|project|homepage)[^]\n]*\]\]?\((https://[^\s)<>"\x27]+)\)', re.I)


def label(prefix):
    """Recognize named bullets, dated inference tables, and platform tables."""
    if prefix.lstrip().startswith('|'):
        cells = prefix.strip().strip('|').split('|')
        if len(cells) > 1 and re.match(r'\s*\d{4}', cells[0]):
            title = re.sub(r'\(@.*', '', cells[1]).strip(' 🔥')
            match = re.match(r'\[([^]]+)\]\s*(.*)', title)
            if match:
                return match[1].strip('* '), match[2].strip()
            return '', title
        return cells[0].strip('* '), ''
    name = re.search(r'\*\*([^*]+)\*\*', prefix)
    title = re.search(r'"([^"]+)"|(?<!\*)\*([^*]+)\*(?!\*)', prefix)
    return (name[1] if name else '', (title[1] or title[2]).strip() if title else '')


def robot_title(repo, line, match):
    if repo == COMPANION:
        title = re.match(r'["\x27]>([^<]+)</a>', line[match.end():])
    elif repo == EMBODIED:
        title = re.search(r'\[([^\]]+)\]\($', line[:match.start()])
    else:
        title = re.match(r'\),\s*(.*?)(?:,\s*\[|\s+Task\s+·|$)', line[match.end():])
    return unescape(title[1]).strip()[:500] if title else ''


def parse(repo, markdown):
    records = {}
    for line in markdown.splitlines():
        if repo == EMBODIED and not re.search(
                r'robot|manipulation|navigation|locomotion|embodied (?:control|execution)|physical ai', line, re.I):
            continue
        matches = list(ARXIV.finditer(line))
        if not matches:
            continue
        ids = {m[1] for m in matches}
        # Never assign one project's links to all papers on an ambiguous line.
        alias, title = '', ''
        if len(ids) == 1:
            if repo in ROBOT_LISTS:
                title = robot_title(repo, line, matches[0])
            else:
                alias, title = label(line[:matches[0].start()])
        for aid in sorted(ids):
            if aid not in records:
                records[aid] = item(title or alias or 'arXiv ' + aid, 'https://arxiv.org/abs/' + aid,
                                    '', '论文', topics=[CATALOGS[repo][1]], arxiv=aid, version=0,
                                    classics=[repo], shortnames=[], catalog_only=True)
            paper = records[aid]
            if title and paper['title'] == 'arXiv ' + aid:
                paper['title'] = title
            if alias and alias not in paper['shortnames']:
                paper['shortnames'].append(alias)
            if len(ids) == 1:
                for link in CODE.findall(line):
                    paper['links'][link.rstrip('/')] = '代码'
                for link in PROJECT.findall(line):
                    if not link.startswith(('https://github.com/', 'https://arxiv.org/')):
                        paper['links'][link] = '项目'
    if not records:
        raise ValueError('未识别到 arXiv 链接，请检查清单格式')
    if repo == AGENTIC:
        return [records[aid] for aid in sorted(records, reverse=True)[:120]]
    return records.values()


def read(repo):
    response = fetch(f'https://raw.githubusercontent.com/{repo}/HEAD/README.md')
    return parse(repo, response.content.decode('utf-8'))


def subscriptions(conn=None):
    if conn is None:
        return json.loads(db.setting('custom_catalogs','{}'))
    row = conn.execute("SELECT value FROM settings WHERE key='custom_catalogs'").fetchone()
    return json.loads(row[0]) if row else {}


def labels():
    return {repo: label for repo, (label, _) in CATALOGS.items()} | {r:r for r in subscriptions()}


def repository(value):
    match = isinstance(value,str) and re.fullmatch(
        r'(?:https://github\.com/)?([a-z0-9][a-z0-9-]{0,38}/[a-z0-9_.-]{1,100})/?',
        value.strip(),re.ASCII|re.I)
    if not match:
        raise ValueError('请填写公开 GitHub 仓库地址或 owner/repo')
    repo = match[1].removesuffix('.git')
    if not repo.split('/')[1].strip('.') or '..' in repo:
        raise ValueError('GitHub 仓库名无效')
    return repo


def custom_records(repo, text):
    """Import paper identifiers and provisional titles only. Do not follow arbitrary README links."""
    records, reviews = {}, set()
    review_section = False
    for line in text.splitlines():
        heading = re.match(r'^#{1,6}\s+(.+)',line)
        if heading:
            review_section = bool(re.search(r'\b(?:surveys?|literature reviews?)\b|综述',heading[1],re.I))
        matches = list(ARXIV.finditer(line))
        if not matches:
            continue
        ids = {m[1] for m in matches}
        title = ''
        if len(ids)==1:
            prefix = line[:matches[0].start()]
            name = re.search(r'\[([^]\n]{8,500})\]\($',prefix) or re.search(r'\*\*([^*]{4,500})\*\*',prefix)
            if name:
                title = unescape(name[1]).strip(' *')
        for aid in ids:
            if review_section:
                reviews.add(aid)
            if aid not in records or (title and records[aid]['title'].startswith('arXiv ')):
                records[aid] = item(title or 'arXiv '+aid,'https://arxiv.org/abs/'+aid,'','论文',
                                    arxiv=aid,version=0,classics=[repo],catalog_only=True)
    if not records:
        raise ValueError('README.md 中没有可识别的 arXiv 论文链接')
    priority = sorted(records,key=lambda aid:(aid in reviews,aid),reverse=True)[:500]
    return [records[aid] for aid in priority], sorted(reviews.intersection(priority))


def _load_custom(repo):
    url = 'https://raw.githubusercontent.com/'+repository(repo)+'/HEAD/README.md'
    body = bytearray()
    with fetch(url,stream=True,timeout=(5,10),allow_redirects=False) as result:
        if result.status_code != 200:
            raise ValueError('无法读取这个仓库的 README.md，请检查仓库地址')
        for chunk in result.iter_content(65536):
            body.extend(chunk)
            if len(body)>3*1024*1024:
                raise ValueError('清单太大，当前支持 3 MB 以内的 README.md')
    return custom_records(repo,body.decode('utf-8-sig',errors='replace'))


def _change(repo, action, records=(), reviews=()):
    """Commit list membership and subscription together, retaining all papers and reading data."""
    with db.database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        lists = subscriptions(conn)
        if action=='add':
            if repo.casefold() in {r.casefold() for r in (*lists,*CATALOGS)}:
                raise ValueError('这份论文清单已收录')
        elif repo not in lists:
            if action=='refresh':
                return 0  # unsubscribed during the download
            raise ValueError('只能移除自己订阅的清单')
        current = set(db.store(records, connection=conn))
        if action!='add':
            previous = conn.execute("""SELECT id,meta FROM papers WHERE EXISTS
                (SELECT 1 FROM json_each(papers.meta,'$.classics') WHERE value=?)""",(repo,)).fetchall()
            for pid, raw in previous:
                if pid in current:
                    continue
                meta = json.loads(raw)
                meta['classics'].remove(repo)
                if not meta['classics']:
                    del meta['classics']
                conn.execute("UPDATE papers SET meta=? WHERE id=?",(json.dumps(meta),pid))
        if action=='remove':
            del lists[repo]
            conn.execute("DELETE FROM sources WHERE name=?",('GitHub · 自选 · '+repo,))
        else:
            lists[repo]=dict(updated=date.today().isoformat(),count=len(current),reviews=reviews)
        conn.execute("INSERT OR REPLACE INTO settings VALUES('custom_catalogs',?)",(json.dumps(lists),))
    return len(current)


def change_subscription(value, action):
    repo = repository(value)
    if action=='remove':
        return repo,_change(repo,'remove')
    if action!='add':
        raise ValueError('请选择添加或移除清单')
    if repo.casefold() in {r.casefold() for r in labels()}:
        raise ValueError('这份论文清单已收录')
    return repo,_change(repo,'add',*_load_custom(repo))


def refresh_subscription(repo):
    return _change(repo,'refresh',*_load_custom(repo))


def review_ids():
    return {aid for info in subscriptions().values() for aid in info.get('reviews', [])}


def pending():
    reviews = review_ids()
    with db.database() as conn:
        rows = conn.execute("SELECT meta FROM papers WHERE json_extract(meta,'$.catalog_only')=1")
        return sorted((json.loads(r[0])['arxiv'] for r in rows),
                      key=lambda aid: (aid in reviews,aid),reverse=True)


def metadata(limit=None):
    ids = pending()[:limit]
    missing = 0
    for offset in range(0, len(ids), 50):
        batch = ids[offset:offset + 50]
        response = get_response('', limit=len(batch), ids=batch, timeout=(7, 23))
        wanted = set(batch)
        for entry in parse_response(response):
            if entry['_id'] in wanted:
                wanted.remove(entry['_id'])
                yield from_arxiv(entry)
        missing += len(wanted)
    if missing:
        raise ValueError(f'{missing} 篇书目信息暂缺，下次同步将继续补全')
