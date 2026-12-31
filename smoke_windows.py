"""Test the real one-file executable in a disposable library, without external writes."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

import psutil
from PyInstaller.archive.readers import CArchiveReader
import requests


def check_archive(exe):
    entries = {name.replace('\\','/').lower() for name in CArchiveReader(str(exe)).toc}
    assert not any(name.startswith('data/') or Path(name).name=='.env'
                   or name.endswith(('.sqlite3','.pdf')) for name in entries)
    required = {'templates/index.html','static/app.js','paperRadar.ico'.lower(),'glossary.txt',
                'static/research.js','static/research.css','templates/desk.html','static/desk.js','static/desk.css',
                'topics.json','institutions.json','playwright/driver/node.exe',
                'playwright/driver/package/cli.js','pypdfium2_raw/pdfium.dll'}
    assert not required-entries, required-entries


def close_tray(process):
    # Only send pystray's stop event to this test instance's own windows.
    user = ctypes.windll.user32
    pids = {p.pid for p in psutil.Process(process.pid).children()} | {process.pid}

    @ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    def visit(hwnd,_):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(wintypes.HWND(hwnd),ctypes.byref(owner))
        if owner.value in pids:
            name = ctypes.create_unicode_buffer(256)
            user.GetClassNameW(wintypes.HWND(hwnd),name,len(name))
            if name.value.startswith('PaperRadar') and name.value.endswith('SystemTrayIcon'):
                user.PostMessageW(wintypes.HWND(hwnd),0x400+10,0,0)
        return True

    user.EnumWindows(visit,0)


@contextmanager
def launch(command, session, url):
    proc = subprocess.Popen(command,cwd=command[0].parent.parent)
    try:
        deadline = time.monotonic()+60
        while time.monotonic()<deadline:
            log = command[0].parent/'PaperRadar-startup.log'
            if log.exists():
                raise RuntimeError(log.read_text('utf-8'))
            assert proc.poll() is None, proc.returncode
            try:
                if session.get(url+'/',timeout=2).ok:
                    break
            except requests.RequestException:
                pass
            time.sleep(.25)
        else:
            raise RuntimeError('Startup timeout')
        yield
        close_tray(proc)
        assert proc.wait(timeout=15)==0
    finally:
        if proc.poll() is None:
            for child in psutil.Process(proc.pid).children():
                child.terminate()
            proc.wait(timeout=15)


def run(folder, original=Path(__file__).resolve().with_name('PaperRadar.exe')):
    check_archive(original)
    exe = folder/'PaperRadar.exe'
    shutil.copyfile(original,exe)
    os.environ['RADAR_DATA'] = str(folder/'data')
    from aslite import db
    from discovery import item
    from test_figures import write_pdf
    from test_deep_read import reply
    import deep_read

    assert db.DATA==folder/'data'
    db.init()
    db.set_value('auto','0')
    db.set_value('translation','{"provider":"minimax"}')
    pid, = db.store([item('Offline test','https://example.org/offline','2026-01-01','论文')])
    with db.database() as conn:
        conn.execute("UPDATE papers SET filename='test.pdf' WHERE id=?",(pid,))
    write_pdf(db.PDF/'test.pdf',['Figure 1: Model architecture of the robot.'])
    # Seed only verified model responses. The EXE must parse and render the PDF itself.
    with patch('translation.credential',return_value='mock'), patch('translation.completion',reply):
        deep_read.analyze(db.paper(pid))
    for image in db.DATA.rglob('*.png'):
        image.unlink()
    del os.environ['RADAR_DATA']
    for key in ('MINIMAX_API_KEY','FEISHU_APP_ID','FEISHU_APP_SECRET','FEISHU_CONFIG_PATH'):
        os.environ.pop(key,None)
    os.environ['RADAR_PROXY']='http://127.0.0.1:1'
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        port = s.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    cmd = [exe,'--port',str(port),'--no-browser']
    session = requests.Session()
    session.trust_env = False
    session.headers['X-Radar']='1'
    path = f'{url}/api/papers/{pid}'
    with launch(cmd,session,url):
        for route in ('/static/app.js','/static/research.js','/static/research.css','/api/state'):
            session.get(url+route,timeout=5).raise_for_status()
        state=session.get(url+'/api/state',timeout=5).json()
        assert not state['subscriptions'] and len(state['catalogs'])>=6
        research=session.get(url+'/api/papers?view=research',timeout=5).json()['research']
        assert not research['boards'] and not research['reviews']
        assert session.get(url+'/api/picks',timeout=5).json()['weights']['evidence']==15
        for route in ('/','/desk','/daily','/lab','/settings','/explore',f'/reader/{pid}',f'/write/{pid}'):
            page = session.get(url+route,timeout=5)
            page.raise_for_status()
            assert '<meta name="darkreader-lock">' in page.text, route
        desk=url+'/api/desk'
        assert session.get(desk+'?mode=download',timeout=5).json()['total']==1
        assert session.post(desk+'/knowledge',json={'q':'architecture'},timeout=10).json()['hits']['S1']['page']==1
        for kind in ('ris','bib'):
            assert 'Offline test' in session.post(desk+'/export',json={'ids':[pid],'kind':kind}).json()['text']
        session.post(desk+'/topics',json={'q':'offline','name':'Offline'}).raise_for_status()
        assert session.post(desk+'/brief',json={'name':'Offline'}).json()['ids']==[pid]
        assert 'color-scheme: only light' in session.get(url+'/static/theme.css',timeout=5).text
        assert not session.get(url+'/api/daily').json()['ready']
        assert session.get(url+'/api/preferences').json()['welcome']
        assert session.get(url+'/api/interests').json()['total']==0
        search = session.post(url+'/api/explore',json={'q':'Offline','sources':['local']}).json()
        for _ in range(25):
            results = session.get(url+'/api/explore/'+search['token']).json()
            if results['done']:
                break
            time.sleep(.1)
        assert results['done'] and results['items'][0]['local']==pid
        assert session.get(url+'/api/interests').json()['terms'][0]['term']=='offline'
        assert session.get(url+'/api/papers?view=personal').json()['items'][0]['id']==pid
        import json
        import benchmarks
        from test_benchmarks import dojo
        data=benchmarks.parse_dojo(dojo())
        data['tracks']['agent'][0]['papers']=['2611.10001']
        db.set_value('board_dojo',json.dumps(data))
        db.store([item('Robot navigation','https://arxiv.org/abs/2611.10001','2026-11-01',
                       '论文',arxiv='2611.10001')])
        found=session.get(url+'/api/papers?view=research&track=agent&model=Act',timeout=5).json()
        assert found['total']==1 and found['items'][0]['evidence'][0]['kind']=='model'
        assert found['research']['boards']['agent']['rows'][0]['matches']['model']==1
        config = session.get(url+'/api/translation').json()
        assert config['secure']
        assert not config['providers']['minimax']['configured']
        response = session.post(path+'/study',json={'full':True},timeout=15)
        assert response.ok and '/images/' in response.json()['content'], response.text[:150]
        assert list(db.DATA.rglob('*.png'))
        session.post(path,json={'note':'中文笔记'}).raise_for_status()
        session.post(url+'/api/feishu/config',json={'app':'mock','secret':'mock'}).raise_for_status()
        subprocess.run(cmd,cwd=folder.parent,timeout=35,check=True)
        assert session.get(url+'/api/status').ok
    assert (folder/'.env').is_file()
    with (folder/'.env').open('a',encoding='utf-8') as env:
        env.write('MINIMAX_API_KEY=mock\n')
    with launch(cmd,session,url):
        assert session.get(url+'/api/daily').json()['ready']
        assert session.get(url+'/api/translation').json()['providers']['minimax']['configured']
        assert session.get(path+'/highlights?include_note=1').json()['note']=='中文笔记'
        assert session.get(url+'/api/interests').json()['total']==1
    print('Windows EXE smoke checks passed.')


if __name__=='__main__':
    with TemporaryDirectory(prefix='论文 雷达 ') as temp:
        run(Path(temp).resolve())
