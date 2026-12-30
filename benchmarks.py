"""Public benchmark snapshots. A submitter is not necessarily a paper's author."""
from datetime import date, timedelta
import json
import re
import time
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from requests import HTTPError, RequestException, Timeout

from aslite import db
from aslite.arxiv import get_response, parse_response
from aslite.net import fetch
from classics import ARXIV
from discovery import from_arxiv, item

DOJO = 'https://robodojo-benchmark.com/data/leaderboard.generated.json'
TWIN = 'https://robotwin-platform.github.io/data/robotwin_leaderboard.json'
TRACKS = {
    'agent': ('RoboDojo · Agent', '得分（不含 Open）', 'https://robodojo-benchmark.com/leaderboard?mountain=agent#agent'),
    'sim': ('RoboDojo · 仿真', '平均得分', 'https://robodojo-benchmark.com/leaderboard?mountain=sim'),
    'real': ('RoboDojo · 真机', '按平均得分排序', 'https://robodojo-benchmark.com/leaderboard?mountain=realworld'),
    'twin': ('RoboTwin 2.0 · 联合训练', '简单与随机场景平均成功率', 'https://robotwin-platform.github.io/leaderboard'),
}
TOP = 10
# Published project references. The board itself supplies all rankings, teams and scores.
# Keep papers on related versions separate from documentation of an exact entry.
GUIDES = {
    'Galbot-RUA': ('https://linhxkkkk.github.io/galbot-rua-blog/', (), ()),
    'HERON-WorldRUA': ('https://arxiv.org/abs/2612.29099', (), ('2612.29099',)),
    'KnowinAgent-Uni Lite': ('https://arxiv.org/html/2612.01893v2', ('2612.01893',), ()),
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
    'InternVLA-A1': ('https://arxiv.org/abs/2601.02456', ('2601.02456',), ()),
    'GalaxeaVLA (G0)': ('https://arxiv.org/abs/2509.00576', ('2509.00576',), ()),
    'Xiaomi-Robotics-0': ('https://arxiv.org/abs/2602.12684', ('2602.12684',), ()),
    'X-VLA': ('https://arxiv.org/abs/2510.10274', ('2510.10274',), ()),
    'GROOT-N1.7': ('https://huggingface.co/blog/nvidia/gr00t-n1-7', (), ('2503.14734',)),
    'PrismWAM*': ('https://arxiv.org/abs/2610.26564', (), ('2610.26564',)),
    'PICA-WAM': ('https://arxiv.org/abs/2610.26813', ('2610.26813',), ()),
    'CloudRobo-WM': ('https://github.com/Barry-Liang/CloudRobo-WM', (), ()),
    'CloudRobo-WM-Preview': ('https://github.com/Barry-Liang/CloudRobo-WM', (), ()),
    'Motubrain 2.0': ('https://www.motubrain.cn/en/blog/motubrain-2/', (), ('2611.28732',)),
    'WorldScape Policy 2.5-Preview': ('https://huggingface.co/manifoldai-research/WorldScape-Policy-2-5', (), ()),
    'EffectWAM-Preview': ('https://huggingface.co/haocui/xx-wam-mem-0.5-preview', (), ('2611.32053',)),
    'Riemann-RUA': ('https://huggingface.co/bolwang/Riemann-RUA-27B', (), ()),
    'Noe-0-Preview': ('https://lab.noematrix.ai/blog/1-noe-0-research-preview/', (), ()),
    'Awomo-0.6': ('https://huggingface.co/WestlakeDI/Awomo-0.6I', (), ('2612.11741',)),
    'GO-3 Nano Preview': ('https://github.com/XPolicyLab/XPolicyLab/blob/main/policy/GO_3_Nano_preview/README.md', (), ()),
    'GPT-5.5': ('https://deploymentsafety.openai.com/gpt-5-5', (), ()),
    'GPT-6-Astra': ('https://deploymentsafety.openai.com/gpt-6-astra', (), ()),
    'DeepSeek-Flash': ('https://api-docs.deepseek.com/news/news260910/', (), ()),
}
# Primary publications without an arXiv identifier. Unknown publication dates stay empty.
REPORTS = {
    'Galbot-RUA': ('Galbot-RUA: Staged Code Execution for Serial & Streaming Robot-Use Agents',
                   'GALBOT', '2026-12-30', '研究团队介绍了机器人智能体的分阶段代码执行方法，并对比串行与流式执行的成功率和速度。', ''),
    'Motubrain 2.0': ('Motubrain 2.0: An Agentic World Action Model with Aligned and Scaled Data',
                      'Motubrain', '2026-11-24', '研究团队将世界动作模型接入规划和技能更新流程，用于语言引导的机器人操作。',
                      'https://www.motubrain.com/assets/motubrain-2-tech-report.pdf'),
    'CloudRobo-WM': ('CloudRobo-WM: A Simple Multi-Modal World Model for Robotic Manipulation',
                     'CloudRobo Team', '', '多模态世界模型联合预测未来视觉信息和机器人动作。',
                     'https://raw.githubusercontent.com/Barry-Liang/CloudRobo-WM/main/Cloudrobo_WM_20261113.pdf'),
    'GROOT-N1.7': ('NVIDIA Isaac GR00T N1.7: Open Reasoning VLA Model for Humanoid Robots',
                   'NVIDIA Research', '2026-04-17', '面向人形机器人的开放推理视觉语言动作模型。', ''),
    'Noe-0-Preview': ('Noe-0 Research Preview', 'Noematrix', '', '机器人世界模型与动作模型的研究预览，涵盖真实场景数据采集和训练。', ''),
    'GPT-5.5': ('GPT-5.5 System Card', 'OpenAI', '2026-04-23',
                'OpenAI 介绍 GPT-5.5 的能力评估、安全测试和部署措施。榜单成绩可在原榜单核对。',
                'https://deploymentsafety.openai.com/gpt-5-5/gpt-5-5.pdf'),
    'GPT-6-Astra': ('GPT-6 Astra System Card', 'OpenAI', '2026-09-03',
                    'OpenAI 记录 GPT-6 Astra 的能力、安全评估与部署措施。榜单成绩可在原榜单核对。',
                    'https://deploymentsafety.openai.com/gpt-6-astra/gpt-6-astra.pdf?download=1'),
    'DeepSeek-Flash': ('DeepSeek-V4.1-Flash Technical Report', 'DeepSeek', '2026-09-10',
                       'DeepSeek 介绍 V4.1 Flash 的架构与能力。榜单仅提供系列简称，具体评测版本待核对。',
                       'https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/resolve/main/DeepSeek_V41_Tech_Report.pdf'),
}
GENERAL_MODELS = {'GPT-5.5','GPT-6-Astra','DeepSeek-Flash'}
# Reports related to a board entry but not known to describe that exact version.
FAMILY_REPORTS = {'DeepSeek-Flash':'DeepSeek-Flash','CloudRobo-WM-Preview':'CloudRobo-WM'}
REPORT_URLS = frozenset(entry[-1] for entry in REPORTS.values() if entry[-1])
# Evaluator submissions have no company in the source. Show the project/author group
# separately, using only the project or paper referenced in GUIDES.
MAKERS = {'Pi-05':'Physical Intelligence', 'GROOT-N1.7':'NVIDIA', 'Xiaomi-Robotics-0':'Xiaomi Robotics',
          **{name:REPORTS[name][1] for name in GENERAL_MODELS},
          'GalaxeaVLA (G0)':'Galaxea Team', 'InternVLA-A1':'Shanghai AI Lab',
          'X-VLA':'Tsinghua AIR & Shanghai AI Lab'}
# Author affiliations in the papers, independent of model/version identity.
TEAM_PAPERS = {'Riemann Dynamics': ('2612.28879','2608.27033'), 'AGIBOT': ('2609.05588',)}
# Never construct a network address from an arbitrary team name.
PROFILES = {'GALBOT': 'Galbot', 'GigaAI': 'open-gigaai', 'DeepCybo': 'DeepCybo',
            'Shanghai AI Lab': 'InternRobotics'}
WALL_INDEX = 'https://raw.githubusercontent.com/X-Square-Robot/wall-x/HEAD/README.md'
ADAPTER_INDEX = 'https://raw.githubusercontent.com/XPolicyLab/XPolicyLab/main/README.md'
ADAPTER_ROOT = 'https://github.com/XPolicyLab/XPolicyLab/tree/main/policy/'
# Known spelling differences verified against the individual adapter READMEs.
ADAPTER_NAMES = {'Pi-05':'π0.5', 'InternW0-Δ':'InternW0_delta', 'GROOT-N1.7':'GR00T-N1.7',
                 'GalaxeaVLA (G0)':'G0', 'PrismWAM*':'PrismWAM'}


def _adapter_key(text):
    return re.sub(r'[\s_-]+', '', text.casefold())


def refresh_adapters():
    """Read only the public directory index. Never follow README URLs or execute code."""
    data = fetch(ADAPTER_INDEX, timeout=(4,8)).content
    if len(data) > 2_000_000:
        raise ValueError('评测代码目录过大，保留上次结果')
    options = {}
    pattern = re.compile(r'\[([^\]\n]{1,140})\]\((?:\./)?policy/([A-Za-z0-9][A-Za-z0-9_.-]{0,99})/README\.md\)')
    for line in data.decode('utf-8-sig').splitlines():
        if line.lstrip().startswith('|'):
            for label, folder in pattern.findall(line):
                key = _adapter_key(label)
                if key and folder != 'demo_policy':
                    options.setdefault(key, set()).add(folder)
    result = {name:next(iter(paths)) for name,paths in options.items() if len(paths)==1}
    if not result:
        raise ValueError('未识别到评测代码目录，保留上次结果')
    db.set_value('board_adapters',json.dumps(result))
    return len(result)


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
    team = '' if team in (None, '', 'RoboDojo Team', 'RoboTwin Team') else _name(team)
    return dict(model=model, team=team, maker='' if team else MAKERS.get(model,''),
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
            if (match and parts.hostname == 'arxiv.org' and match[1] not in entry['papers']
                    and match[1] not in entry['family']):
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
    adapters = json.loads(db.setting('board_adapters','{}'))
    for name in ('dojo', 'twin'):
        data = json.loads(db.setting('board_' + name, '{}'))
        for key, rows in data.get('tracks', {}).items():
            title, metric, url = TRACKS[key]
            for row in rows:
                name_on_board = row['model']
                folder = adapters.get(_adapter_key(ADAPTER_NAMES.get(name_on_board, name_on_board)))
                if folder:
                    row['adapter'] = ADAPTER_ROOT + folder
            result[key] = dict(date=data['date'], rows=rows, title=title, metric=metric, url=url)
    return result


def entries():
    return [row for board in snapshots().values() for row in board['rows']]


def teams():
    names = (r['team'] or r.get('maker') for r in sorted(entries(), key=lambda r: r['rank']))
    return list(dict.fromkeys(n for n in names if n))


def _organization_names(names):
    return [n for n in names if re.fullmatch(r"[\w .-]{5,60}", n) and not n.endswith(' Team')]


def affiliated_works(names):
    """Query public submitter names only. Verify the raw author affiliations before joining."""
    names = _organization_names(names)
    if not names:
        return {}
    patterns = {n: re.compile(r'(?:^|[,;:/(&]|\band\b)\s*' + re.escape(n) + r'(?!\w)', re.I)
                for n in names}
    start = (date.today() - timedelta(days=365)).isoformat()
    robotics = 'robot|robots|robotic|robotics|embodied|manipulation|VLA|grasping|visuomotor|world action'
    params = dict(filter='raw_affiliation_strings.search:' + '|'.join(names) + ',from_publication_date:' + start
                  + ',title.search:' + robotics,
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
    # Broad institutions must not crowd out specialist teams in one global top-100 query.
    # Cache completed groups today, including empty responses. Keep the old group on error.
    names = _organization_names(teams())
    data = {k:v for k,v in json.loads(db.setting('board_affiliations','{}')).items() if k in names}
    day = date.today().isoformat()
    previous = json.loads(db.setting('board_affiliation_checks','{}'))
    checked = {k for k,v in previous.items() if v==day}
    retried = False
    for offset in range(0,len(names),10):
        group = names[offset:offset+10]
        key = '|'.join(sorted(group))
        if key in checked:
            continue
        try:
            matches = affiliated_works(group)
        except HTTPError as exc:
            response = exc.response
            delay = response.headers.get('Retry-After','') if response is not None else ''
            if (retried or response is None or response.status_code!=429
                    or not re.fullmatch(r'[0-9]{1,2}',delay) or not 1<=int(delay)<=15):
                raise
            time.sleep(int(delay))
            retried = True
            matches = affiliated_works(group)
        for name in group:
            data.pop(name,None)
        data.update(matches)
        checked.add(key)
        with db.database() as conn:
            conn.executemany('INSERT OR REPLACE INTO settings VALUES(?,?)',[
                ('board_affiliations',json.dumps(data)),
                ('board_affiliation_checks',json.dumps(dict.fromkeys(sorted(checked),day)))])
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
    published = set()
    for row in rows:
        ids.extend(row['papers'] + row['family'])
        name = FAMILY_REPORTS.get(row['model'],row['model'])
        if name in REPORTS and name not in published:
            title, team, stamp, summary, pdf = REPORTS[name]
            topic = '通用 AI' if name in GENERAL_MODELS else '具身智能'
            report = item(title, GUIDES[name][0], stamp, '技术报告', team, topics=[topic],
                          summary=summary, research_backfill=True)
            if pdf:
                report['pdf'] = pdf
                report['links'][pdf] = '官方 PDF'
            yield report
            published.add(name)
    for team in teams():
        ids.extend(TEAM_PAPERS.get(team, ()))
        ids.extend(affiliations.get(team, []))
        ids.extend(indexes.get(team, {}).get('ids', []))
    yield from hydrate(ids)


def _copy_pdf(response, out):
    if response.status_code != 200:
        raise ValueError('报告来源地址有变，请打开原文核对')
    for block in response.iter_content(65536):
        if out.tell()+len(block)>128*1024*1024:
            raise ValueError('报告超过 128 MB，请从官网手动下载')
        out.write(block)


def _report_response(url):
    # Retry only connection/response setup. A partial PDF must never be appended to.
    options = dict(stream=True, timeout=(20, 60), allow_redirects=False)
    try:
        return fetch(url, **options)
    except Timeout:
        return fetch(url, **options)


def write_report(url, out):
    if url not in REPORT_URLS:
        raise ValueError('未知的报告地址')
    with _report_response(url) as response:
        if url != REPORTS['DeepSeek-Flash'][-1] or response.status_code != 302:
            return _copy_pdf(response,out)
        # This specific Hugging Face file is delivered through a short-lived CDN URL.
        location = response.headers.get('Location','')
    parts = urlsplit(location)
    if parts.scheme != 'https' or parts.netloc not in ('us.aws.cdn.hf.co','cas-bridge.xethub.hf.co'):
        raise ValueError('报告分发地址有变，请打开原文核对')
    try:
        with _report_response(location) as response:
            _copy_pdf(response,out)
    except RequestException:
        raise ValueError('报告下载暂时不可用，请稍后重试') from None


def find_models():
    """One bounded query for distinctive new model names with no verified paper yet."""
    models = list(dict.fromkeys(r['model'] for r in entries()
        if not (r['papers'] or r['family']) and r['model'] not in REPORTS
        and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._-]{5,60}',r['model'])
        and title_match(r['model'],r['model'])))[:20]
    if not models:
        return
    query = ' OR '.join('ti:"' + re.sub(r'[_.-]+',' ',m) + '"' for m in models)
    for entry in parse_response(get_response(query, limit=40, timeout=(4,10))):
        p = from_arxiv(entry)
        if '具身智能' in p['topics'] and any(title_match(m, p['title']) for m in models):
            yield dict(p, research_backfill=True)
