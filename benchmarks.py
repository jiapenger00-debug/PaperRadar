"""Public benchmark snapshots. A submitter is not necessarily a paper's author."""
from datetime import date, timedelta
import json
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from aslite import db
from aslite.arxiv import get_response, parse_response
from aslite.net import fetch
from classics import ARXIV
from discovery import from_arxiv, item

DOJO = 'https://robodojo-benchmark.com/data/leaderboard.generated.json'
TWIN = 'https://robotwin-platform.github.io/data/robotwin_leaderboard.json'
TRACKS = {
    'agent': ('RoboDojo · Agent', 'Score（不含 Open）', 'https://robodojo-benchmark.com/leaderboard?bench=sim'),
    'sim': ('RoboDojo · 仿真', '平均 Score', 'https://robodojo-benchmark.com/leaderboard?bench=sim'),
    'real': ('RoboDojo · 真机', '平均 Score', 'https://robodojo-benchmark.com/leaderboard?bench=realworld'),
    'twin': ('RoboTwin 2.0 · 联合训练', '简单与随机场景平均成功率', 'https://robotwin-platform.github.io/leaderboard'),
}
TOP = 10
# Published project references. The board itself supplies all rankings, teams and scores.
# Keep papers on related versions separate from documentation of an exact entry.
GUIDES = {
    'Galbot-RUA': ('https://linhxkkkk.github.io/galbot-rua-blog/', (), ()),
    'HERON-WorldRUA': ('https://arxiv.org/abs/2612.29099', (), ('2612.29099',)),
    'SOLVE-Base': ('https://serenos.github.io/solve-website/', (), ('2611.34750',)),
    'ActBridge v1.0': ('https://arxiv.org/abs/2612.44558', (), ('2612.44558',)),
    'WALL-OSS-1.0-lite': ('https://x2robot.com/en/blog/wall-oss-1', (), ('2605.30877','2509.11766')),
    'WALL-WM-2.0-Preview': ('https://github.com/X-Square-Robot/wall-x', (), ('2606.01955',)),
    'PhysBrain-1.5-VLA-3B': ('https://github.com/DeepCybo-PhysAI/PhysBrain-1.5-VLA-3B', (), ('2609.14973',)),
    'HWM-0': ('https://horizonrobotics.github.io/HWM/', ('2612.24933',), ()),
    'GigaBrain-0.8-WAM-Preview': ('https://huggingface.co/open-gigaai/GigaBrain-0.8-WAM-RoboDojo-Sim', (), ('2608.15875',)),
    'SLA-Preview': ('https://embodiedsla.github.io/', (), ('2611.08373',)),
    'MWA-Phoenix': ('https://openphoenix-team.github.io/Phoenix-pages/', ('2611.24938',), ()),
    'InternW0-Δ': ('https://internrobotics.github.io/InternW0-Delta/', ('2609.31394',), ('2609.27656',)),
    'OpenWAM-α': ('https://github.com/OpenWAM/OpenWAM', (), ('2609.07398',)),
    'Pi-05': ('https://www.pi.website/blog/pi05', ('2504.16054',), ()),
}
# Never construct a network address from an arbitrary team name.
PROFILES = {'GALBOT': 'Galbot', 'GigaAI': 'open-gigaai', 'DeepCybo': 'DeepCybo',
            'Shanghai AI Lab': 'InternRobotics'}
WALL_INDEX = 'https://raw.githubusercontent.com/X-Square-Robot/wall-x/HEAD/README.md'


def _number(value):
    if type(value) not in (int, float) or not 0 <= value <= 100:
        raise ValueError('榜单指标无效')
    return round(value, 2)


def _name(value):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 140:
        raise ValueError('榜单名称无效')
    return value.strip()


def _entry(model, team, score, sr=None):
    model = _name(model)
    url, papers, family = GUIDES.get(model, ('', (), ()))
    return dict(model=model, team='' if team in (None, '', 'RoboDojo Team', 'RoboTwin Team') else _name(team),
                score=_number(score), sr=_number(sr) if sr is not None else None,
                url=url, papers=list(papers), family=list(family), reported=False)


def _finish(entries, official=False):
    if not entries:
        raise ValueError('未读取到有效榜单')
    entries.sort(key=(lambda r: r['rank']) if official else (lambda r: -r['score']))
    for i, entry in enumerate(entries, 1):
        if official and entry['rank'] != i:
            raise ValueError('榜单赛道或排名结构发生变化')
        entry['rank'] = i
    return entries[:TOP]


def parse_dojo(data):
    stamp = date.fromisoformat(data['updatedAt']['iso'][:10])
    tracks = dict(agent=[], sim=[], real=[])
    for row in data['sim']:
        rank = row['rank']
        if rank is None:
            continue  # starred submissions are not ranked by RoboDojo
        dims = row['dimensions']
        if type(rank) is not int or not {'average','precision','generalization','memory','longHorizon'} <= dims.keys():
            raise ValueError('无法确认 RoboDojo 评测赛道')
        entry = _entry(row['model'], row['team'], row['score'], row['successRate'])
        entry['rank'] = rank
        tracks['sim' if 'open' in dims else 'agent'].append(entry)
    for row in data['realworld']:
        tracks['real'].append(_entry(row['model'], row['team'], row['score'], row['successRate']))
    return dict(date=stamp.isoformat(), tracks={k: _finish(v, k != 'real') for k,v in tracks.items()})


def parse_twin(data):
    if data['board']['id'] != 'robotwin2':
        raise ValueError('RoboTwin 数据版本未知')
    stamp = date.fromisoformat(data['board']['updated'])
    entries = []
    for row in data['entries']:
        if row['setting'] != 'cotrain' or row.get('ranking_eligible', True) is not True:
            continue
        mean = (_number(row['easy_mean']) + _number(row['hard_mean'])) / 2
        entry = _entry(row['name'], row.get('contributor'), mean)
        entry['reported'] = row.get('result_status') == 'submitter-reported'
        for field in ('project_url','report_url'):
            link = row.get(field, '')
            parts = urlsplit(link)
            if parts.scheme != 'https' or not parts.hostname or parts.username or len(link) > 500:
                continue
            entry['url'] = entry['url'] or link
            match = re.fullmatch(r'/(?:abs|pdf|html)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?', parts.path)
            if match and parts.hostname == 'arxiv.org' and match[1] not in entry['papers']:
                entry['papers'].append(match[1])
        entries.append(entry)
    return dict(date=stamp.isoformat(), tracks={'twin': _finish(entries)})


def read_board(name):
    url, parse = {'dojo': (DOJO, parse_dojo), 'twin': (TWIN, parse_twin)}[name]
    try:
        return parse(fetch(url, timeout=(4, 8)).json())
    except (KeyError, IndexError, AttributeError, TypeError, ValueError) as exc:
        raise ValueError('榜单数据格式变化，保留上次结果') from exc


def team_publications(team):
    """An organization's own publication index, not arbitrary mentions in abstracts."""
    if team == 'X Square Robot':
        content = fetch(WALL_INDEX, timeout=(4, 8)).content.decode('utf-8')
        ids = [m[1] for m in ARXIV.finditer(content)]
        url = 'https://github.com/X-Square-Robot/wall-x'
    elif team in PROFILES:
        url = 'https://huggingface.co/' + PROFILES[team] + '/papers'
        soup = BeautifulSoup(fetch(url, timeout=(4, 8)).content, 'html.parser')
        ids = [m[1] for link in soup.select('article a[href]')
               if (m := re.fullmatch(r'/papers/(\d{4}\.\d{4,5})', link['href']))]
    else:
        return '', []
    if not ids:
        raise ValueError('机构论文页暂无可核对的 arXiv 编号')
    return url, list(dict.fromkeys(ids))[:12]


def title_match(model, title):
    """A conservative candidate link, labelled as a title match and never as authorship."""
    parts = re.findall(r'[a-z]+|\d+', model.casefold())
    if len(''.join(parts)) < 6 or len(parts) < 2:
        return False
    pattern = r'[\s_.-]*'.join(parts)
    return bool(re.match(pattern + r'(?=$|[\s:：,])', title.casefold().strip()))


def refresh(name):
    data = read_board(name)
    key = 'board_' + name
    old = json.loads(db.setting(key, '{}'))
    if data['date'] < old.get('date', ''):
        raise ValueError('榜单更新时间早于已有记录，保留上次结果')
    db.set_value(key, json.dumps(data))
    return sum(len(rows) for rows in data['tracks'].values())


def snapshots():
    result = {}
    for name in ('dojo', 'twin'):
        data = json.loads(db.setting('board_' + name, '{}'))
        for key, rows in data.get('tracks', {}).items():
            title, metric, url = TRACKS[key]
            result[key] = dict(date=data['date'], rows=rows, title=title, metric=metric, url=url)
    return result


def entries():
    return [row for board in snapshots().values() for row in board['rows']]


def teams():
    return list(dict.fromkeys(r['team'] for r in sorted(entries(), key=lambda r: r['rank']) if r['team']))


def affiliated_works(names):
    """Query public submitter names only. Verify the raw author affiliations before joining."""
    names = [n for n in names if re.fullmatch(r"[\w .-]{5,60}", n) and not n.endswith(' Team')][:20]
    if not names:
        return {}
    patterns = {n: re.compile(r'(?<!\w)' + re.escape(n) + r'(?!\w)', re.I) for n in names}
    start = (date.today() - timedelta(days=365)).isoformat()
    params = dict(filter='raw_affiliation_strings.search:' + '|'.join(names) + ',from_publication_date:' + start,
                  sort='publication_date:desc', per_page=100, select='ids,display_name,authorships')
    rows = fetch('https://api.openalex.org/works', params=params, timeout=(4, 10)).json()['results']
    result = {}
    for row in rows:
        match = ARXIV.fullmatch(row['ids'].get('arxiv') or '')
        if not match or not re.search(r'robot|embodied|manipulation|\bVLA\b|grasping|visuomotor|world.action',
                                      row.get('display_name') or '', re.I):
            continue
        names_in_paper = [s for a in row['authorships'] for s in a.get('raw_affiliation_strings', []) if s]
        for name, pattern in patterns.items():
            if any(pattern.search(text) for text in names_in_paper):
                ids = result.setdefault(name, [])
                if len(ids) < 8 and match[1] not in ids:
                    ids.append(match[1])
    return result


def refresh_affiliations():
    data = affiliated_works(teams())
    db.set_value('board_affiliations', json.dumps(data))
    return sum(len(v) for v in data.values())


def refresh_team(name):
    if name not in teams():
        return 0
    url, ids = team_publications(name)
    db.set_value('board_team_' + name, json.dumps(dict(url=url, ids=ids)))
    return len(ids)


def team_indexes():
    with db.database() as conn:
        return {key[len('board_team_'):]:json.loads(value) for key,value in conn.execute(
            "SELECT key,value FROM settings WHERE key GLOB 'board_team_*'")}


def hydrate(ids, limit=100):
    """Only request missing arXiv records, in bounded batches. Never infer an affiliation."""
    with db.database() as conn:
        known = {r[0] for r in conn.execute("""SELECT json_extract(meta,'$.arxiv') FROM papers
            WHERE json_extract(meta,'$.kind')='论文' AND json_extract(meta,'$.catalog_only') IS NULL""")}
    ids = [s for s in dict.fromkeys(ids) if s not in known and re.fullmatch(r'\d{4}\.\d{4,5}',s)][:limit]
    for offset in range(0, len(ids), 50):
        batch = ids[offset:offset+50]
        response = get_response('', ids=batch, limit=len(batch), timeout=(5, 13))
        for paper in parse_response(response):
            if paper['_id'] in batch:
                yield dict(from_arxiv(paper), research_backfill=True)


def works():
    rows = entries()
    indexes = team_indexes()
    affiliations = json.loads(db.setting('board_affiliations','{}'))
    ids = []
    for row in rows:
        ids.extend(row['papers'] + row['family'])
        if row['url'] == 'https://linhxkkkk.github.io/galbot-rua-blog/':
            yield item('Galbot-RUA: Staged Code Execution for Serial & Streaming Robot-Use Agents',
                       row['url'], '2026-12-30', '技术报告', 'GALBOT', topics=['具身智能'],
                       summary='研究团队介绍了机器人智能体的分阶段代码执行方法，并对比串行与流式执行的成功率和速度。')
    for team in teams():
        ids.extend(affiliations.get(team, []))
        ids.extend(indexes.get(team, {}).get('ids', []))
    yield from hydrate(ids)
