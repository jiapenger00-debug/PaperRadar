"""Windows launcher for the local PaperRadar server."""
import argparse
import ctypes
import http.client
import logging
import multiprocessing
import os
from pathlib import Path
import sys
import threading
import traceback

HOST = '127.0.0.1'


def running(port):
    """Only reuse a listener that actually serves PaperRadar."""
    connection = http.client.HTTPConnection(HOST, port, timeout=3)
    try:
        connection.request('GET', '/')
        response = connection.getresponse()
        if response.status == 200 and b'<title>PaperRadar' in response.read(2048):
            return True
        raise RuntimeError(f'端口 {port} 已被其他应用占用，请关闭占用程序后重试。')
    except ConnectionRefusedError:
        return False
    except (OSError, http.client.HTTPException) as exc:
        raise RuntimeError(f'无法确认端口 {port} 上的应用，请稍后重试。') from exc
    finally:
        connection.close()


def message(text, flags=0x10):
    return ctypes.windll.user32.MessageBoxW(None, text, 'PaperRadar', flags)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    url = f'http://{HOST}:{args.port}/'

    def open_home():
        try:
            os.startfile(url)
        except OSError:
            message(f'请在浏览器中打开 {url}')

    if running(args.port):
        if not args.no_browser:
            open_home()
        return

    import pystray
    from PIL import Image
    from werkzeug.serving import make_server
    from aslite import db
    from serve import app, start_schedulers
    import sync

    logging.getLogger('werkzeug').setLevel(logging.WARNING)

    def quit_app(icon):
        with db.database() as conn:
            active = conn.execute("""SELECT 1 FROM daily_reads
                WHERE status IN ('queued','reading','publishing') LIMIT 1""").fetchone()
        if active or sync.status()['running']:
            if message('同步或精读仍在运行。退出将中断当前任务，确定退出？', 0x124) != 6:
                return
        icon.stop()

    def setup(icon):
        icon.visible = True
        if not args.no_browser:
            open_home()

    menu = pystray.Menu(
        pystray.MenuItem('打开 PaperRadar', open_home, default=True),
        pystray.MenuItem('每日论文学习', lambda: os.startfile(url+'daily')),
        pystray.MenuItem('打开数据目录', lambda: os.startfile(db.DATA)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('退出 PaperRadar', quit_app))
    with Image.open(db.RESOURCES/'PaperRadar.ico') as image:
        tray = pystray.Icon('PaperRadar', image.copy(), 'PaperRadar · 论文文库', menu)
    try:
        server = make_server(HOST, args.port, app, threaded=True)
    except SystemExit:
        # Handle a second copy that finished extracting while we loaded modules.
        if running(args.port):
            if not args.no_browser:
                open_home()
            return
        raise RuntimeError(f'无法启动本地服务，请检查端口 {args.port}。') from None
    with server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            start_schedulers()
            tray.run(setup=setup)
        finally:
            server.shutdown()


if __name__ == '__main__':
    multiprocessing.freeze_support()
    # A windowed executable has no console. Some dependencies expect a stream.
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w')
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w')
    try:
        main()
    except Exception as exc:
        root = Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent
        log = root/'PaperRadar-startup.log'
        hint = '请将程序放在可写目录，并检查配置。'
        try:
            log.write_text(traceback.format_exc(), encoding='utf-8')
            hint += f'\n详情见 {log}'
        except OSError:
            pass
        message(f'启动失败\n{exc}\n{hint}')
        raise SystemExit(1)
