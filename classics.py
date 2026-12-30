"""Index curated GitHub reading lists, enriching only missing records via arXiv."""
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


def pending():
    with db.database() as conn:
        rows = conn.execute("SELECT meta FROM papers WHERE json_extract(meta,'$.catalog_only')=1")
        return sorted((json.loads(r[0])['arxiv'] for r in rows), reverse=True)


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
