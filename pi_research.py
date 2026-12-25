"""Physical Intelligence publishes research on its own site, including PDF-only reports."""
import os
import re
import shutil
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.sync_api import Error, sync_playwright

from discovery import item
from aslite.net import proxy_url

SITE = 'https://www.pi.website'
REPORT_PATH = re.compile(r'https://www\.pi\.website/download/[\w.-]+\.pdf')


@contextmanager
def research_page():
    proxy = proxy_url()
    with sync_playwright() as driver:
        for channel in ('chrome', 'msedge', None):
            try:
                browser = driver.chromium.launch(channel=channel, headless=True,
                                                 proxy={'server': proxy} if proxy else None)
                break
            except Error:
                continue
        else:
            raise ValueError('同步 Physical Intelligence 研究页需要 Chrome、Edge 或 Playwright Chromium')
        try:
            page = browser.new_page()
            page.set_default_timeout(20000)
            yield page
        finally:
            browser.close()


def visit(page, url):
    response = page.goto(url, wait_until='domcontentloaded')
    if not response or not response.ok:
        raise ValueError(f'无法读取研究页 {url}（{response.status if response else "连接失败"}）')
    return BeautifulSoup(page.content(), 'html.parser')


def research_entries(org):
    with research_page() as page:
        index = visit(page, org['research'])
        records = []
        for link in index.select('a[href^="/blog/"]'):
            heading = link.select_one('[title]')
            stamp = re.search(r'[A-Za-z]+ \d{1,2}, 20\d\d', link.get_text(' ', strip=True))
            if not heading or not stamp:
                continue
            url = urljoin(SITE, link['href'])
            published = datetime.strptime(stamp[0], '%B %d, %Y').date().isoformat()
            title = heading['title']
            summary = link.find_all('p')[-1].get_text(' ', strip=True) if link.find('p') else ''
            entry = item(title, url, published, '研究动态', org['name'], summary, [org['topic']])
            records.append(entry)
        if not records:
            raise ValueError('Physical Intelligence 研究页未解析到发布条目')
        failures = []
        for entry in records:
            url = next(iter(entry['links']))
            try:
                article = visit(page, url)
            except (ValueError, Error):
                failures.append(url)
                continue
            pdf = next((a['href'] for a in article.select('a[href]') if
                        REPORT_PATH.fullmatch(urljoin(SITE, a['href']))), None)
            if not pdf:
                yield entry
                continue
            entry['pdf'] = urljoin(SITE, pdf)
            entry['kind'] = '技术报告'
            entry['links'][entry['pdf']] = '官方 PDF'
            if entry['pdf'].endswith('/pi0.pdf'):
                entry['arxiv'] = '2410.24164'
                entry['links']['https://arxiv.org/abs/2410.24164'] = 'arXiv'
            if entry['pdf'].endswith('/pi1.pdf'):
                entry['title'] = 'π₁: Action-native pre-training for long-horizon reasoning and dexterous control'
                entry['summary'] = (
                    'Physical Intelligence 将视觉感知、长程推理、连续动作和视频生成结合在同一模型中。'
                    'π₁ 联合训练视觉与动作表示，在真机上测试了烹饪、整理衣物、组装线束等多步骤任务。'
                )
                entry['topics'] = ['具身智能', 'VLM']
            yield entry
        if failures:
            raise ValueError('部分详情未同步，稍后重试 ' + '、'.join(failures))


def write_pdf(url, out):
    if not REPORT_PATH.fullmatch(url):
        raise ValueError('未知的技术报告下载地址')
    with research_page() as page:
        visit(page, SITE + '/blog')
        try:
            with page.expect_download(timeout=120000) as download:
                page.evaluate("""async url => {
                    const response = await fetch(url, {signal: AbortSignal.timeout(115000)});
                    if (!response.ok) throw Error('HTTP ' + response.status);
                    const a = document.createElement('a');
                    a.href = URL.createObjectURL(await response.blob());
                    a.download = 'report.pdf';
                    a.click();
                }""", url)
            with download.value.path().open('rb') as file:
                shutil.copyfileobj(file, out)
        except Error as exc:
            raise ValueError('研究报告下载失败，可在详情中打开官方 PDF') from exc
