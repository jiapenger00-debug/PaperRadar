"""Index curated GitHub reading lists, enriching only missing records via arXiv."""
import json
import re

from aslite import db
from aslite.arxiv import get_response, parse_response
from aslite.net import fetch
from discovery import from_arxiv, item

CATALOGS = {
    'keon/awesome-physical-ai': ('Physical AI', '具身智能'),
    'Psi-Robot/Awesome-VLA-Papers': ('VLA', '具身智能'),
    'xlite-dev/Awesome-LLM-Inference': ('LLM 推理优化', '推理优化'),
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


def parse(repo, markdown):
    records = {}
    for line in markdown.splitlines():
        matches = list(ARXIV.finditer(line))
        if not matches:
            continue
        ids = {m[1] for m in matches}
        # Never assign one project's links to all papers on an ambiguous line.
        alias, title = label(line[:matches[0].start()]) if len(ids) == 1 else ('', '')
        for aid in sorted(ids):
            if aid not in records:
                records[aid] = item(title or alias or 'arXiv ' + aid, 'https://arxiv.org/abs/' + aid,
                                    '', '论文', topics=[CATALOGS[repo][1]], arxiv=aid, version=0,
                                    classics=[repo], shortnames=[], catalog_only=True)
            paper = records[aid]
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
    return records.values()


def read(repo):
    response = fetch(f'https://raw.githubusercontent.com/{repo}/HEAD/README.md')
    return parse(repo, response.content.decode('utf-8'))


def pending():
    with db.database() as conn:
        rows = conn.execute("SELECT meta FROM papers WHERE json_extract(meta,'$.catalog_only')=1")
        return sorted(json.loads(r[0])['arxiv'] for r in rows)


def metadata():
    ids = pending()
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
