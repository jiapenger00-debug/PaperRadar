"""Offline browser regression. Run from the repository root with Chrome installed."""
from datetime import date
from io import BytesIO
from mimetypes import guess_type
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright
from pypdf import PdfWriter


def check_appearance(pw,route):
    # Auto darkening can change rendered pixels even when computed CSS says white.
    browser = pw.chromium.launch(channel='chrome',headless=True,
                                 args=['--enable-features=WebContentsForceDark'])
    ctx = browser.new_context(color_scheme='dark',viewport={'width':1280,'height':800})
    ctx.route('**/*',route)
    ctx.set_offline(True)
    ctx.set_default_timeout(12000)
    errors = []
    ctx.on('weberror',lambda event:errors.append(str(event.error)))

    def select(page,preference):
        if not page.locator('#themeMenu').is_visible():
            page.click('#appearance')
        page.click('[data-preference='+preference+']')
        expect(page.locator('[data-preference='+preference+']')).to_have_attribute('aria-pressed','true')

    def pixel(page):
        with Image.open(BytesIO(page.screenshot(clip=dict(x=5,y=200,width=1,height=1)))) as shot:
            return shot.getpixel((0,0))[:3]

    home = ctx.new_page()
    home.goto('https://paper.test/')
    expect(home.locator('#systemAppearance')).to_have_text('当前深色')
    assert max(pixel(home))<70
    other = ctx.new_page()
    other.goto('https://paper.test/daily')
    select(home,'light')
    expect(other.locator('html')).to_have_attribute('data-theme','light')
    other.close()
    home.bring_to_front()
    assert min(pixel(home))>245
    home.reload()
    assert min(pixel(home))>245
    select(home,'system')
    assert max(pixel(home))<70
    home.emulate_media(color_scheme='light')
    expect(home.locator('#systemAppearance')).to_have_text('当前浅色')
    assert min(pixel(home))>245
    blocked = ctx.new_page()
    blocked.add_init_script("""Object.defineProperty(window,'localStorage',{
        get(){throw new DOMException('Storage disabled','SecurityError')}})""")
    for path in ('','daily','lab','write/1','reader/1'):
        blocked.goto('https://paper.test/'+path)
        expect(blocked.locator('head meta[name=darkreader-lock]')).to_have_count(1)
        select(blocked,'dark')
        expect(blocked.locator('html')).to_have_attribute('data-theme','dark')
        select(blocked,'light')
        expect(blocked.locator('#themeHint')).to_be_visible()
        expect(blocked.locator('html')).to_have_attribute('data-theme','light')
        expect(blocked.locator('html')).not_to_have_class('dark-paper')
    assert not errors, errors
    browser.close()


def run(folder):
    # Set the data root before importing the application or creating tables.
    os.environ['RADAR_DATA'] = folder
    from serve import app
    from aslite import db
    from discovery import item
    from test_cloud import Docs
    from test_figures import write_pdf

    assert db.DATA == Path(folder).resolve()
    today = date.today().isoformat()
    db.store([item('Robot control', 'https://example.org/robot', today, '技术报告',
                   org='Physical Intelligence', topics=['具身智能']),
              item('DexVLA', 'https://example.org/vla', today, '论文',
                   summary='A diffusion policy for dexterous control and robot manipulation.'),
              item('Visual reasoning for robot manipulation','https://example.org/daily',today,
                   '论文',org='Physical Intelligence',arxiv='1234.1234')])
    write_pdf(db.PDF/'1234.1234.pdf',['Figure 1: Model architecture and robot control.'])
    pdf = PdfWriter()
    pdf.add_blank_page(width=600, height=800)
    buf = BytesIO()
    pdf.write(buf)
    (db.PDF/'test.pdf').write_bytes(buf.getvalue())
    with db.database() as conn:
        conn.execute("UPDATE papers SET filename='test.pdf', note='First draft' WHERE id=1")

    def route(r):
        url = urlsplit(r.request.url)
        if url.hostname != 'paper.test':
            return r.abort()
        if url.path.startswith('/static/'):
            file = Path(url.path[1:]).resolve()
            assert file.is_relative_to(db.ROOT/'static')
            mime = 'application/javascript' if file.suffix == '.mjs' else guess_type(str(file))[0]
            return r.fulfill(path=file, content_type=mime or 'application/octet-stream')
        if url.path.endswith('/preview'):
            return r.fulfill(status=204)
        if url.path=='/api/preferences/network':
            return r.fulfill(json={'ok':True})
        if url.path.endswith('/pdf'):
            return r.fulfill(body=buf.getvalue(), content_type='application/pdf')
        if url.path in ('/api/sync','/api/search') or url.path.endswith('/download'):
            return r.abort()
        with app.test_client() as client:
            with client.open(url.path+'?'+url.query,method=r.request.method,
                             headers={'Content-Type':'application/json','X-Radar':'1'},
                             data=r.request.post_data) as res:
                assert res.status_code < 400 or (res.status_code==400 and res.json.get('setup')=='ai'), (url.path,res.status_code)
                return r.fulfill(body=res.get_data(),content_type=res.content_type,status=res.status_code)

    def answer(provider,model,key,system,payload):
        if payload.get('test')=='connection':
            return {'ok':True}
        if 'papers' in payload:
            return {pid:'这项研究使用扩散策略控制机器人完成灵巧操作。' for pid in payload['papers']}
        label = payload['sections'][0]
        source = next(iter(payload['sources']))
        return {label:dict(source=source,quote=payload['sources'][source][:80],text='离线示例')}

    with (sync_playwright() as pw, patch('cloud.connect',return_value=Docs()),
          patch('cloud.credentials',return_value=('mock','mock')),
          patch('translation.credential',return_value='mock'),patch('translation.completion',answer)):
        db.set_value('welcome','done')
        check_appearance(pw,route)
        db.set_value('welcome','pending')
        browser = pw.chromium.launch(channel='chrome',headless=True)
        ctx = browser.new_context(service_workers='block',viewport={'width':1280,'height':800})
        ctx.route('**/*',route)
        ctx.set_offline(True)
        ctx.set_default_timeout(9000)
        errors = []
        page = ctx.new_page()
        page.on('pageerror',lambda e: errors.append(str(e)))
        page.on('dialog',lambda d:d.accept())
        open_page = lambda path:page.goto('https://paper.test/'+path)
        open_page('')
        expect(page.locator('#title')).to_have_text('欢迎使用 PaperRadar')
        expect(page.locator('#network')).to_contain_text('arXiv 可连接')
        page.click('#saveSettings')
        page.select_option('#provider','minimax')
        page.fill('#key','offline-temporary-key')
        if page.locator('#remember').is_visible():
            page.uncheck('#remember')
        page.click('#testAI')
        expect(page.locator('#aiResult')).to_contain_text('连接成功')
        page.click('#saveSettings')
        page.click('#testCloud')
        expect(page.locator('#cloudResult')).to_contain_text('连接成功')
        page.click('#chooseWiki')
        page.click('[data-dir]')
        page.click('#useHere')
        page.click('#saveSettings')
        expect(page.locator('#sectionTitle')).to_have_text('准备开始阅读')
        page.click('#saveSettings')
        page.wait_for_selector('[data-action=preferences]')
        assert db.setting('welcome')=='done'
        page.click('[data-action=explore]')
        expect(page.locator('#term')).to_be_visible()
        for box in page.locator('[name=provider]:not([value=local])').all():
            box.uncheck()
        page.fill('#term','Robot control')
        page.press('#term','Enter')
        expect(page.locator('#message')).to_contain_text('检索完成')
        page.click('[data-kind=paper]')
        expect(page.locator('#hits article')).to_have_count(2)
        expect(page.locator('#hits article h2').first).to_have_text('Robot control')
        page.set_viewport_size({'width':390,'height':780})
        assert page.locator('body').evaluate('b=>b.scrollWidth<=b.clientWidth')
        page.set_viewport_size({'width':1280,'height':800})
        open_page('?paper=1')
        expect(page.locator('#modal h2')).to_contain_text('Robot control')
        page.keyboard.press('Escape')
        star=page.locator('#results article[data-id="1"] .favorite-star')
        expect(star).to_have_attribute('aria-pressed','false')
        star.click()
        expect(star).to_have_attribute('aria-pressed','true')
        page.click('[data-view=saved]')
        expect(page.locator('#title')).to_have_text('我的收藏')
        expect(star).to_have_text('★')
        star.click()
        expect(star).to_have_count(0)
        assert not db.paper(1)['saved']
        page.click('[data-view=discover]')
        expect(page.locator('#title')).to_have_text('论文发现')
        excerpt=page.locator('#results article[data-id="2"] .excerpt')
        excerpt.scroll_into_view_if_needed()
        expect(excerpt).to_contain_text('这项研究使用扩散策略控制机器人完成灵巧操作。')
        expect(excerpt.locator('.summary-label')).to_have_text('一句话摘要')
        page.click('[data-action=toggleSummaries]')
        expect(page.locator('[data-action=toggleSummaries]')).to_have_attribute('aria-pressed','false')
        page.click('[data-view=personal]')
        expect(page.locator('#title')).to_have_text('为你推荐')
        expect(page.locator('.why').first).to_contain_text('匹配搜索')
        page.locator('#results [data-vote="1"]').first.click()
        expect(page.locator('#results [data-vote="0"]')).to_have_count(1)
        page.click('[data-action=profile]')
        expect(page.locator('#modal .profileTerms')).to_contain_text('robot')
        expect(page.locator('.profileRow')).to_have_count(2)
        page.click('[data-opt=pause]')
        expect(page.locator('[data-opt=pause]')).to_have_text('恢复学习')
        page.click('[data-opt=pause]')
        expect(page.locator('[data-opt=pause]')).to_have_text('暂停学习')
        page.set_viewport_size({'width':390,'height':780})
        assert page.locator('#modal').evaluate('m=>m.scrollWidth<=m.clientWidth')
        page.click('[data-opt=clear]')
        expect(page.locator('.profileRow')).to_have_count(0)
        page.fill('#interestKeyword','efficient cache reuse')
        page.click('#pinInterest button')
        expect(page.locator('.profileRow')).to_contain_text('efficient cache reuse')
        page.check('#preferSurveys')
        expect(page.locator('#preferSurveys')).to_be_enabled()
        page.click('[data-action=unpinInterest]')
        expect(page.locator('.profileRow')).to_have_count(0)
        expect(page.locator('#preferSurveys')).to_be_checked()
        page.uncheck('#preferSurveys')
        expect(page.locator('#preferSurveys')).to_be_enabled()
        page.keyboard.press('Escape')
        page.set_viewport_size({'width':1280,'height':800})
        page.click('[data-action=preferences]')
        page.click('[data-group=data]')
        expect(page.locator('#backup')).to_be_visible()
        page.set_viewport_size({'width':390,'height':780})
        page.click('[data-group=ai]')
        expect(page.locator('#provider')).to_have_value('minimax')
        assert page.locator('body').evaluate('b=>b.scrollWidth<=b.clientWidth')
        page.set_viewport_size({'width':1280,'height':800})
        open_page('?view=today')
        page.locator('.why').first.click()
        page.click('[data-action=pickSettings]')
        expect(page.locator('[data-weight=evidence]')).to_have_value('15')
        page.fill('#pickLimit','12')
        page.click('[data-action=savePicks]')
        expect(page.locator('#modal')).not_to_be_visible()

        open_page('reader/1')
        page.click('#notesToggle')
        page.click('#clip')
        box = page.locator('.page .canvasWrapper canvas').first.bounding_box()
        page.mouse.move(box['x']+70,box['y']+70)
        page.mouse.down()
        page.mouse.move(box['x']+260,box['y']+140,steps=4)
        page.mouse.up()
        expect(page.locator('#paperNoteState')).to_have_text('未保存')
        page.click('#savePaperNote')
        expect(page.locator('#paperNoteState')).to_have_text('已保存')

        open_page('write/1')
        img = page.locator('#preview img')
        img.wait_for()
        assert img.evaluate('i=>i.decode().then(()=>i.naturalWidth)') > 0
        editor = page.locator('#editor')
        editor.fill(editor.input_value()+'\n\n$x_i$\n\n|M|A|\n|---|---|\n|VLA|90|\n\n<!-- private -->\nLocal')
        page.locator('#preview .katex').first.wait_for()
        page.locator('#preview table').wait_for()
        page.click('#cloud')
        expect(page.locator('#cloudPreview')).not_to_contain_text('Local')
        page.click('#dateTitle')
        expect(page.locator('#documentTitle')).to_have_value(today)
        page.click('#chooseWiki')
        page.click('[data-dir]')
        page.click('#publish')
        page.click('#review')
        assert 'VLA' in page.locator('#remoteVersion').input_value()
        page.click('#dismiss')
        page.click('#history')
        page.locator('.entry').first.wait_for()
        page.click('#dismiss')

        with patch('translation.credential',return_value=''):
            open_page('write/2#study')
            page.click('#generate')
            expect(page.locator('#setupHelp')).to_contain_text('需要配置 AI 服务')
            with ctx.expect_page() as opened:
                page.click('#setupHelp a')
            setup=opened.value
            expect(setup.locator('#provider')).to_have_value('minimax')
            setup.fill('#key','example-only')
            if setup.locator('#remember').is_visible():
                setup.uncheck('#remember')
            setup.click('#saveSettings')
            expect(page.locator('#setupHelp')).not_to_be_visible()
            expect(page.locator('#studyResult')).to_have_count(1)
        page.bring_to_front()
        page.click('#generate')
        page.click('#intoNote')
        page.click('#save')
        expect(page.locator('#status')).to_have_text('已保存')

        open_page('lab?ids=1,2')
        expect(page.locator('#comparison')).to_contain_text('离线示例')
        page.fill('#question','dexterous control')
        page.click('#askForm button')
        page.click('#sendQuestion')
        page.locator('#answer blockquote').wait_for()
        open_page('?view=today')
        page.click('[data-action=daily]')
        expect(page.locator('#choices')).to_contain_text('Visual reasoning')
        expect(page.locator('#enabled')).not_to_be_checked()
        expect(page.locator('#time')).to_have_value('08:30')
        page.click('#choose')
        page.click('#wiki')
        page.click('[data-dir]')
        page.click('#use')
        page.click('#savePlan')
        expect(page.locator('#savePlan')).to_have_text('计划已保存')
        expect(page.locator('#target')).to_contain_text('Robotics')
        page.click('#appearance')
        page.click('[data-preference=dark]')
        expect(page.locator('html')).to_have_attribute('data-theme','dark')
        with db.database() as conn:
            conn.execute("UPDATE papers SET filename='1234.1234.pdf' WHERE id=3")
        page.click('#run')
        page.click('[data-review]')
        expect(page.locator('#reviewText')).to_contain_text('离线示例')
        expect(page.locator('#reviewTitle')).to_have_value(today)
        expect(page.locator('#reviewText img')).to_have_count(1)
        page.click('#publish')
        expect(page.locator('#jobs')).to_contain_text('打开飞书')
        page.reload()
        expect(page.locator('#jobs')).to_contain_text('已发布')
        page.set_viewport_size({'width':390,'height':760})
        assert page.locator('body').evaluate('b=>b.scrollWidth<=b.clientWidth')
        open_page('write/3#study')
        page.click('#fullStudy')
        expect(page.locator('#studyResult')).to_contain_text('分章速读')
        expect(page.locator('#studyResult img')).to_have_count(1)
        open_page('lab?ids=1,2')
        assert page.locator('body').evaluate('b=>b.scrollWidth<=b.clientWidth')
        assert not errors, errors
        browser.close()


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        run(folder)
    print('Offline UI smoke checks passed.')
