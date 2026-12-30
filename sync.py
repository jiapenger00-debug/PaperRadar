"""Daily ingestion, independent source diagnostics and local Markdown digests."""
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from requests import RequestException

from aslite import db
import benchmarks
import classics
import surveys
from discovery import TOPICS, recent, daily_papers, announcement_topics
from institutions import INSTITUTIONS, CHANNELS, affiliations, collect, reference_papers

lock = threading.Lock()
progress = {'running': False, 'done': 0, 'total': 0, 'fallback': ''}
active = {}


def status():
    with lock:
        return dict(progress, active=list(active), elapsed=int(time.monotonic() - progress['started'])
                    if progress['running'] else progress.get('elapsed', 0))


def sources():
    with db.database() as conn:
        return {r['name']: dict(r) for r in conn.execute('SELECT * FROM sources ORDER BY name')}


def record(name, count, error=''):
    with db.database() as conn:
        conn.execute("""INSERT INTO sources(name,checked,error,count) VALUES (?,?,?,?)
                        ON CONFLICT(name) DO UPDATE SET checked=excluded.checked,
                        error=excluded.error,count=excluded.count""",
                     (name, datetime.now().isoformat(timespec='seconds'), error, count))


def get_topic(topic, backfill):
    if not backfill:
        yield from recent(topic)
        return
    now = datetime.now(timezone.utc)
    for offset in range(0, 30, 5):
        end = now - timedelta(days=offset)
        start = end - timedelta(days=5)
        window = f'{start:%Y%m%d%H%M} TO {end:%Y%m%d%H%M}'
        yield from recent(topic, days=window)


def enrich():
    cursor = int(db.setting('affiliation_cursor', '0'))
    with db.database() as conn:
        rows = conn.execute(
            "SELECT id,meta FROM papers WHERE json_extract(meta,'$.arxiv') IS NOT NULL "
            "ORDER BY id >= ?, id DESC LIMIT 200",
            (cursor,)).fetchall()
    for start in range(0, len(rows), 40):
        batch = rows[start:start + 40]
        yield from affiliations([json.loads(r['meta']) for r in batch])
        db.set_value('affiliation_cursor', str(batch[-1]['id']))


def run_job(job):
    name, reader = job
    with lock:
        active[name] = True
    stored = set()
    try:
        # Keep successful pages even if a later page times out.
        batch = []
        try:
            records = reader()
            if type(records) is int:
                record(name, records)
                return
            for entry in records:
                batch.append(entry)
                if len(batch) == 100:
                    ready, batch = batch, []
                    stored.update(db.store(ready))
        finally:
            if batch:
                stored.update(db.store(batch))
        record(name, len(stored))
    except Exception as exc:
        logging.warning('%s: %s', name, exc)
        error = str(exc)[:250]
        if isinstance(exc, RequestException) and exc.response is not None:
            if exc.response.status_code == 429 or exc.response.headers.get('X-RateLimit-Remaining') == '0':
                error = f'来源限流（HTTP {exc.response.status_code}），稍后再试'
        record(name, len(stored), error)
    finally:
        with lock:
            active.pop(name, None)
            progress['done'] += 1


def sync_topics(backfill):
    # A failed API endpoint affects all five queries. Only load the bulletin once.
    bulletin = None
    failure = ''

    def read(topic):
        nonlocal bulletin, failure
        if failure:
            raise ValueError(failure)
        if bulletin is None:
            try:
                yield from get_topic(topic, backfill)
                return
            except RequestException as exc:
                code = exc.response.status_code if exc.response is not None else None
                if code and code < 500 and code != 429:
                    raise
                reason = f'HTTP {code}' if code else '连接超时或网络异常'
                if backfill:
                    failure = f'arXiv 接口{reason}，历史回补暂停，请稍后重试'
                    raise ValueError(failure) from exc
                progress['fallback'] = f'arXiv 接口{reason}，已切换到最新公告'
                failure = 'arXiv 接口及最新公告均不可用，请稍后重试'
                bulletin = announcement_topics()
                failure = ''
        yield from bulletin[topic]

    for topic in TOPICS:
        run_job(('arXiv · ' + topic, lambda: read(topic)))


def rank(p):
    # Surface recent first-party reports even when they have no arXiv listing.
    week = (date.today() - timedelta(days=6)).isoformat()
    recent_report = p['kind'] == '技术报告' and p['date'] >= week
    return (recent_report, p['date'], int(p['kind'] == '论文'), int(p['kind'] == '研究动态'),
            int('具身智能' in p['topics']), min(len(p['topics']), 2),
            int(bool(p['orgs'])), p.get('arxiv', ''))


def digest(days):
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    entries = [p for p in db.papers() if p['changed'][:10] >= start
               and (not (p.get('classics') or p.get('research_backfill')) or p['date'] >= start)]
    entries.sort(key=rank, reverse=True)
    groups = {'机构动态': [p for p in entries if p['kind'] != '论文'
                        and (p['kind'] != '代码' or p['summary'])]}
    for topic in TOPICS:
        groups[topic] = [p for p in entries if p['kind'] == '论文' and topic in p['topics']]
    seen = set()
    result = []
    for group, candidates in groups.items():
        limit = (5 if group == '机构动态' else 2) * (3 if days == 7 else 1)
        seen_orgs = set()
        for p in candidates:
            if p['id'] in seen:
                continue
            if group == '机构动态' and p['orgs']:
                org = p['orgs'][0]
                if org in seen_orgs:
                    continue
                seen_orgs.add(org)
            seen.add(p['id'])
            result.append(dict(p, group=group))
            limit -= 1
            if not limit:
                break
    return result


def write_reports():
    for days, label in [(1, '日报'), (7, '周报')]:
        day = date.today().isoformat()
        path = db.REPORTS / f'{day}-{label}.md'
        with db.open_atomic(path, 'w', encoding='utf-8') as out:
            print(f'# PaperRadar {label} · {day}', file=out)
            group = None
            for p in digest(days):
                if p['group'] != group:
                    group = p['group']
                    print(f'\n## {group}', file=out)
                title = re.sub(r'[\[\]<>]', '', p['title'])
                print(f"\n### {title}\n\n{p['kind']} · {', '.join(p['orgs']) or p['authors']} · "
                      f"{p['date'] or '发布日期未知'}\n", file=out)
                sentences = re.split(r'(?<=[.!?]) +', p['summary'])
                result = next((s for s in reversed(sentences[1:]) if re.search(
                    r'\d+(?:\.\d+)?\s*(?:%|×|x\b|ms\b|fps\b|tokens/s|GB\b)', s, re.I)), '')
                for s in dict.fromkeys([sentences[0], result]):
                    if s:
                        print(s[:600].replace('<', '&lt;') + '\n', file=out)
                print('\n' + ' · '.join(f'[{v}](<{k}>)' for k, v in p['links'].items()), file=out)


def sync(backfill=False, classics_only=False, research_only=False):
    try:
        statuses = sources()
        jobs = [('GitHub · ' + label, lambda repo=repo: classics.read(repo))
                for repo, (label, _) in classics.CATALOGS.items()
                if not research_only or repo in classics.ROBOT_LISTS]
        jobs.extend(('GitHub · 自选 · '+repo,lambda repo=repo: classics.refresh_subscription(repo))
                    for repo in classics.subscriptions())
        if classics_only:
            progress.update(total=len(jobs) + 1, done=0)
            with ThreadPoolExecutor(3) as pool:
                list(pool.map(run_job, jobs))
            run_job(('arXiv · 经典论文', classics.metadata))
            return
        jobs.extend([('RoboDojo', lambda: benchmarks.refresh('dojo')),
                     ('RoboTwin 2.0', lambda: benchmarks.refresh('twin')),
                     ('XPolicyLab · 评测代码', benchmarks.refresh_adapters),
                     ('arXiv · 前沿综述', surveys.discover)])
        expansion = [('榜单团队 · ' + team, lambda name=team: benchmarks.refresh_team(name))
                     for team in (*benchmarks.PROFILES, 'X Square Robot')]
        expansion.extend([('OpenAlex · 榜单机构', benchmarks.refresh_affiliations),
                          ('综述 · 参考文献', surveys.refresh)])
        complete = [('arXiv · 新上榜模型', benchmarks.find_models),
                    ('arXiv · 榜单关联论文', benchmarks.works),
                    ('arXiv · 综述引用论文', surveys.works)]
        if not research_only:
            jobs.append(('Hugging Face Daily', daily_papers))
        enabled = []
        for org in ([] if research_only else INSTITUTIONS):
            if not statuses.get(org['name'], {}).get('enabled', 1):
                continue
            enabled.append(org['name'])
            for ch, label in CHANNELS.items():
                if org.get(ch):
                    jobs.append((org['name'] + ' · ' + label,
                                 lambda o=org, c=ch: collect(o, c)))
        total = len(jobs) + len(expansion) + len(complete) + 1
        progress.update(total=total + (0 if research_only else len(TOPICS) + 2), done=0)
        with ThreadPoolExecutor(5) as pool:
            pending = [pool.submit(run_job, job) for job in jobs]
            if not research_only:
                sync_topics(backfill)
                run_job(('arXiv · 机构代表作', lambda: reference_papers(enabled)))
            for job in pending:
                job.result()
            # Make newly listed reviews eligible immediately, before selecting citation seeds.
            run_job(('arXiv · 经典论文', lambda: classics.metadata(limit=150)))
            list(pool.map(run_job, expansion))
        for job in complete:
            run_job(job)
        if research_only:
            return
        run_job(('OpenAlex', enrich))
        write_reports()
        db.set_value('last_sync', datetime.now().isoformat(timespec='seconds'))
    except Exception as exc:
        logging.exception('同步中断')
        progress['error'] = str(exc)[:200]
    finally:
        with lock:
            progress['elapsed'] = int(time.monotonic() - progress.get('started', time.monotonic()))
            progress['running'] = False


def start(backfill=False, classics_only=False, research_only=False):
    with lock:
        if progress['running']:
            return False
        progress.update(running=True, done=0, total=0, error='', fallback='', started=time.monotonic(),
                        classics_only=classics_only, research_only=research_only)
    threading.Thread(target=sync, args=(backfill, classics_only, research_only), daemon=True).start()
    return True


def scheduler():
    while True:
        if db.setting('welcome')=='pending':
            time.sleep(3)
            continue
        last = db.setting('last_sync')
        now = datetime.now()
        if db.setting('auto', '1') == '1' and (not last or (
                now.hour >= 8 and last[:10] != now.date().isoformat())):
            start()
        time.sleep(300)
