"""HTTP access shared by interactive search, previews, and the daily worker."""
import os
import threading
import time
from urllib.parse import urlsplit

import requests
from aslite import db

_arxiv_lock = threading.Lock()
_next_call = 0


def proxy_url():
    return os.getenv('RADAR_PROXY') or db.setting('proxy')


def fetch(url, **kwargs):
    global _next_call
    proxy = proxy_url()
    options = dict(timeout=(6, 18), headers={'User-Agent': 'PaperRadar/1.0 (local research library)'})
    if proxy:
        options['proxies'] = {'http': proxy, 'https': proxy}
    options.update(kwargs)
    parts = urlsplit(url)
    if parts.hostname == 'export.arxiv.org' or (
            parts.hostname == 'arxiv.org' and parts.path.startswith('/html/') and parts.path.count('/') == 2):
        with _arxiv_lock:
            time.sleep(max(0, _next_call - time.monotonic()))
            try:
                response = requests.get(url, **options)
            finally:
                _next_call = time.monotonic() + 3.2
    else:
        response = requests.get(url, **options)
    response.raise_for_status()
    return response
