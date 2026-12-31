"""Local browser smoke test against an isolated server. No scheduler or external requests."""
from pathlib import Path
import logging
import os
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server


def run(tmp):
    os.environ['RADAR_DATA']=str(tmp/'data')
    os.environ['RADAR_PROXY']='http://127.0.0.1:1'
    from aslite import db
    db.ROOT=tmp
    from serve import app
    from test_figures import write_pdf
    db.set_value('welcome','done')
    db.set_value('auto','0')
    path=tmp/'paper.pdf'
    write_pdf(path,['Intro','Action chunking for advanced robot control.'])
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    server=make_server('127.0.0.1',0,app,threaded=True)
    url='http://127.0.0.1:'+str(server.server_port)
    thread=Thread(target=server.serve_forever,daemon=True)
    thread.start()
    errors=[]
    with sync_playwright() as pw, patch('translation.credential',return_value=''):
        browser=pw.chromium.launch(channel='chrome',headless=True)
        ctx=browser.new_context(viewport={'width':1330,'height':870})
        ctx.set_default_timeout(7500)
        ctx.route('**/*',lambda r:r.continue_() if r.request.url.startswith(url+'/') else r.abort())
        page=ctx.new_page()
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('dialog',lambda d:d.accept('Test group'))
        page.on('response',lambda r:errors.append((r.status,r.url)) if r.status>=400 and '/preview' not in r.url else None)
        page.goto(url+'/')
        page.click('#scope')
        expect(page.locator('[data-action=fulltext]')).to_be_visible()
        page.goto(url+'/desk')
        page.click('#bring')
        page.locator('#pdf').set_input_files(path)
        page.fill('#title','Robot motion and action chunking')
        page.click('#accept')
        expect(page.locator('#list article')).to_have_count(1)
        page.check('#all')
        page.click('#assign')
        expect(page.locator('#folder')).to_contain_text('Test group')
        page.click('#saveRule')
        expect(page.locator('#savedRules')).to_contain_text('Test group')
        page.check('#all')
        page.click('#exchange')
        with page.expect_download() as download:
            page.click('[data-format=bib]')
        assert 'Robot motion' in download.value.path().read_text('utf8')
        page.click('#dismiss')
        page.click('[data-act=track]')
        page.click('.rowMore summary')
        page.click('[data-act=trash]')
        expect(page.locator('#list article')).to_have_count(0)
        page.click('#bin')
        page.click('[data-restore]')
        expect(page.locator('#list article')).to_have_count(1)
        page.screenshot(path='build/desk-check.png')
        page.click('a[href*="tab=fulltext"]')
        page.fill('#ask','action chunking')
        page.click('#question button')
        expect(page.locator('#evidence article a')).to_contain_text('第 2 页')
        page.click('a[href*="tab=topics"]')
        page.fill('#topicName','Robot Research')
        page.fill('#aliases','Robot')
        page.click('#createTopic button')
        expect(page.locator('#report .md')).to_contain_text('Robot motion')
        page.click('a[href*="tab=tracking"]')
        expect(page.locator('#changes')).to_contain_text('Robot motion')
        page.goto(url+'/settings?section=data')
        with page.expect_download() as backup:
            page.click('#backup')
        page.locator('#restoreFile').set_input_files(backup.value.path())
        expect(page.locator('#restoreResult')).to_contain_text('已恢复')
        page.goto(url+'/desk')
        page.set_viewport_size({'width':375,'height':810})
        expect(page.locator('#list article')).to_have_count(1)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        browser.close()
    server.shutdown()
    server.server_close()
    assert not errors,errors
    print('Desk browser smoke passed')


if __name__=='__main__':
    with TemporaryDirectory() as folder:
        run(Path(folder))

