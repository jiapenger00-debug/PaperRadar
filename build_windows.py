"""Build a portable, single-file Windows application from public assets only."""
import argparse
from io import BytesIO
from pathlib import Path
import subprocess
import sys

from PIL import Image
from playwright.sync_api import sync_playwright, Error

ROOT = Path(__file__).resolve().parent
BUILD = ROOT/'build'/'windows'
ICON = BUILD/'PaperRadar.ico'
ASSETS = ('static', 'templates', 'topics.json', 'institutions.json', 'glossary.txt',
          'LICENSE', 'vendor/md2feishu2md/LICENSE')


def make_icon():
    # Render the existing vector logo once at build time for the PE and tray icons.
    with sync_playwright() as driver:
        for channel in ('chrome','msedge',None):
            try:
                browser = driver.chromium.launch(channel=channel)
                break
            except Error:
                continue
        else:
            raise RuntimeError('生成程序图标需要 Chrome、Edge 或 Playwright Chromium')
        page = browser.new_page(viewport={'width':256,'height':256})
        page.set_content('<style>body{margin:0}svg{display:block;width:100%}</style>'+
                         (ROOT/'static/logo.svg').read_text('utf-8'))
        png = page.screenshot(omit_background=True)
        browser.close()
    with Image.open(BytesIO(png)) as image:
        image.save(ICON, sizes=[(x,x) for x in (16,20,24,32,40,48,64,128,256)])


def build(stage_only=False):
    if sys.platform!='win32':
        raise SystemExit('请在 Windows 上执行打包')
    BUILD.mkdir(parents=True,exist_ok=True)
    make_icon()
    cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
           '--noupx', '--name', 'PaperRadar', '--icon', str(ICON),
           '--specpath', str(BUILD), '--workpath', str(BUILD/'work'),
           '--distpath', str(BUILD/'dist'), '--add-data', f'{ICON};.',
           '--copy-metadata', 'pystray', '--copy-metadata', 'pypdfium2',
           '--copy-metadata', 'playwright']
    for name in ASSETS:
        path = ROOT/name
        destination = name if path.is_dir() else str(Path(name).parent)
        cmd.extend(['--add-data', f'{path};{destination}'])
    # Avoid collecting optional analysis/plotting packages from system Python.
    for name in ('numpy','matplotlib','pandas','IPython','tkinter','pytest','scipy'):
        cmd.extend(['--exclude-module',name])
    subprocess.run(cmd+['windows_app.py'],cwd=ROOT,check=True)
    output = BUILD/'dist'/'PaperRadar.exe'
    if not stage_only:
        output = output.replace(ROOT/output.name)
    print(f'{output} ({output.stat().st_size/1024**2:.1f} MiB)')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage-only', action='store_true',
                        help='Leave the executable in build/windows/dist for testing.')
    build(**vars(parser.parse_args()))
