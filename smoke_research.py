"""Offline browser checks for the research sources view, without API keys or network calls."""
from datetime import date
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect


def run(folder):
    os.environ['RADAR_DATA'] = folder
    from serve import app
    from aslite import db
    import benchmarks
    import classics
    from discovery import item
    from test_benchmarks import dojo, row

    assert db.DATA == Path(folder).resolve()
    db.set_value('welcome','done')
    requests, errors = [], []
    def route(r):
        url = urlsplit(r.request.url)
        if url.hostname != 'paper.test':
            return r.abort()
        if url.path.endswith('/preview'):
            return r.fulfill(status=204)
        if url.path in ('/api/sync','/api/explore'):
            requests.append(json.loads(r.request.post_data))
            return r.fulfill(json={'started':True,'token':'test','term':'agent'})
        if url.path=='/api/explore/test':
            return r.fulfill(json={'done':True,'status':{},'items':[]})
        if url.path=='/api/paper-summaries':
            return r.fulfill(json={'items':{},'configured':False})
        assert (r.request.method=='GET' or url.path in ('/api/research/lists','/api/interests')
                or url.path.endswith('/references')), url.path
        with app.test_client() as client:
            with client.open(url.path+'?'+url.query,method=r.request.method,
                             headers={'Content-Type':'application/json','X-Radar':'1'},
                             data=r.request.post_data) as res:
                assert res.status_code < 400, (url.path,res.status_code)
                return r.fulfill(body=res.get_data(),content_type=res.content_type,status=res.status_code)

    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome', headless=True)
        ctx=browser.new_context(viewport={'width':1280,'height':840},color_scheme='dark')
        ctx.route('**/*',route)
        ctx.set_offline(True)
        ctx.set_default_timeout(4500)
        page=ctx.new_page()
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto('https://paper.test/')
        entry=page.get_by_role('button',name='研究线索',exact=True)
        expect(entry).to_be_visible(timeout=2500)
        entry.click()
        page.click('[data-action=syncResearch]')
        expect(page.locator('#toast')).to_be_visible()
        assert requests[0]['researchOnly']
        data=dojo()
        today=date.today().isoformat()
        data['updatedAt']['iso']=today
        data['sim'][1].update(model='DexAgent',team='Lab <Test>')
        for rank in range(2,11):
            data['sim'].append(row('Unpublished Policy '+str(rank),rank=rank))
        snap=benchmarks.parse_dojo(data)
        snap['tracks']['agent'][0]['papers']=['2611.12345']
        db.set_value('board_dojo',json.dumps(snap))
        with patch('benchmarks.fetch') as get:
            get.return_value.content=b'| [DexAgent](policy/DexAgent/README.md) |'
            benchmarks.refresh_adapters()
        db.set_value('survey_refs',json.dumps([dict(arxiv='2611.20001',quality=.83,topics=['具身智能'],
            date=today,checked=today,source='arXiv',version=1,title='Robot control: A recent survey',
            citations=8,refs=['2611.12345'])]))
        db.store([item('DexAgent: Robot dexterity','https://arxiv.org/abs/2611.12345',today,
                       '论文',arxiv='2611.12345',classics=[classics.EMBODIED]),
                  item('Robot planning','https://arxiv.org/abs/2611.12346',today,
                       '论文',arxiv='2611.12346',org='Lab <Test>'),
                  item('Robot control: A recent survey','https://arxiv.org/abs/2611.20001',today,
                       '论文',arxiv='2611.20001')])
        page.goto('https://paper.test/?view=research')
        expect(page.locator('#title')).to_have_text('研究线索')
        expect(page.locator('.board-row')).to_have_count(3)
        expect(page.locator('.board-row').first).to_contain_text('Lab <Test>')
        page.click('[data-action=expandBoard]')
        expect(page.locator('.board-row')).to_have_count(10)
        page.locator('[data-action=chooseModel]').first.click()
        expect(page.locator('.board-model').first).to_have_attribute('aria-pressed','true')
        expect(page.locator('#results article')).to_have_count(2)
        expect(page.locator('.board-filter')).to_contain_text('本方案 1 篇')
        expect(page.locator('.board-filter')).to_contain_text('团队其他工作 1 篇')
        expect(page.locator('.board-filter').get_by_role('link',name='评测代码')).to_have_attribute(
            'href','https://github.com/XPolicyLab/XPolicyLab/tree/main/policy/DexAgent')
        page.select_option('[data-field=relation]','model')
        expect(page.locator('#results h2')).to_have_text(['DexAgent: Robot dexterity'])
        page.select_option('[data-field=relation]','team')
        expect(page.locator('#results h2')).to_have_text(['Robot planning'])
        page.select_option('[data-field=track]','sim')
        expect(page.locator('.board-row').first).to_contain_text('First')
        expect(page.locator('.board-filter').get_by_role('link',name='评测代码')).to_have_count(0)
        page.click('[data-path=reviews]')
        expect(page.locator('#results h2')).to_have_text(['Robot control: A recent survey'])
        page.click('[data-action=seeReferences]')
        expect(page.locator('#results h2')).to_have_text(['DexAgent: Robot dexterity'])
        expect(page.locator('[data-field=seed]')).to_have_value('2611.20001')
        page.click('#results h2 button')
        expect(page.locator('#modal .evidence-links')).to_contain_text('RoboDojo')
        expect(page.locator('#modal .evidence-links')).to_contain_text('Robot control: A recent survey')
        page.keyboard.press('Escape')
        page.click('[data-path=lists]')
        expect(page.locator('[data-field=catalog]')).to_be_visible()
        expect(page.locator('#results article')).to_have_count(1)
        page.click('[data-action=manageLists]')
        page.fill('#repoName','https://github.com/lab/Reading-List')
        with patch('classics._load_custom',return_value=classics.custom_records('lab/Reading-List',
                '[Robot reading](https://arxiv.org/abs/2610.12345)')):
            page.click('#addResearchList button')
            expect(page.locator('.custom-list')).to_contain_text('lab/Reading-List')
        page.click('[data-action=openList]')
        expect(page.locator('[data-field=catalog]')).to_have_value('lab/Reading-List')
        expect(page.locator('#results h2')).to_have_text(['Robot reading'])
        page.click('[data-action=manageLists]')
        page.click('[data-action=removeList]')
        expect(page.locator('.custom-list')).to_have_count(0)
        expect(page.locator('[data-field=catalog]')).to_have_value('')
        page.keyboard.press('Escape')
        page.click('[data-view=discover]')
        page.fill('#query','机器人综述')
        expect(page.locator('#results h2')).to_have_text(['Robot control: A recent survey'])
        expect(page.locator('#results .research-line')).to_contain_text('标题命中')
        page.fill('#query','机器人综述引用')
        expect(page.locator('#results .research-line')).to_contain_text('1 篇相关综述引用')
        page.fill('#query','机器人综述')
        page.click('[data-action=seeReferences]')
        expect(page.locator('#title')).to_have_text('研究线索')
        expect(page.locator('[data-field=seed]')).to_have_value('2611.20001')
        db.store([item('A survey of dexterous robots','https://arxiv.org/abs/2611.20002',today,
                       '论文',arxiv='2611.20002',version=1)])
        page.click('[data-view=discover]')
        page.fill('#query','dexterous 综述')
        with patch('surveys.daily_metrics',return_value={}), \
                patch('surveys.references',return_value=('arXiv',['2611.12345'])), \
                patch('surveys.hydrate',return_value=[]):
            page.get_by_role('button',name='追溯引用',exact=True).click()
            expect(page.locator('[data-field=seed]')).to_have_value('2611.20002')
            expect(page.locator('#results h2')).to_have_text(['DexAgent: Robot dexterity'])
            expect(page.locator('.research-source')).to_contain_text('手动追溯')
            page.get_by_role('button',name='移除追溯',exact=True).click()
            expect(page.locator('[data-field=seed]')).to_have_value('')
            expect(page.locator('[data-field=seed] option')).to_have_count(2)
        page.click('[data-path=board]')
        page.select_option('[data-field=track]','agent')
        expect(page.locator('.board-row').first).to_contain_text('DexAgent')
        for theme in ('light','dark'):
            page.emulate_media(color_scheme=theme)
            for width in (390,768,1280):
                page.set_viewport_size({'width':width,'height':820})
                assert page.locator('body').evaluate('b=>b.scrollWidth<=b.clientWidth'), (width,theme)
                assert page.locator('.board-row').first.evaluate('b=>b.scrollWidth<=b.clientWidth')
        page.locator('[data-action=searchModel]').nth(1).click()
        expect(page.locator('#message')).to_contain_text('检索完成')
        assert requests[-1]['q']=='Unpublished Policy 2'
        assert not errors,errors
        browser.close()


if __name__=='__main__':
    with TemporaryDirectory() as folder:
        run(folder)
    print('Research UI smoke checks passed.')
