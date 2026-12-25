"""Adapted from karpathy/arxiv-sanity-lite, aslite/arxiv.py (MIT)."""
import re

import feedparser

from .net import fetch


def get_response(search_query, start_index=0, limit=100, ids=None, sort='submittedDate', timeout=(6, 18)):
    params = dict(sortBy=sort, sortOrder='descending', start=start_index, max_results=limit)
    if ids:
        params['id_list'] = ','.join(ids)
    else:
        params['search_query'] = search_query
    return fetch('https://export.arxiv.org/api/query', params=params, timeout=timeout).content


def encode_feedparser_dict(d):
    """Strip feedparser objects using a deep copy."""
    if isinstance(d, dict):
        return {k: encode_feedparser_dict(d[k]) for k in d.keys()}
    if isinstance(d, list):
        return [encode_feedparser_dict(k) for k in d]
    return d


def parse_arxiv_url(url):
    idv = url.rsplit('/abs/', 1)[-1]
    match = re.fullmatch(r'(\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})(?:v(\d+))?', idv)
    if not match:
        raise ValueError('arXiv 返回了无效论文编号')
    return idv, match[1], int(match[2] or 1)


def parse_response(response):
    out = []
    parsed = feedparser.parse(response)
    if 'opensearch_totalresults' not in parsed.feed:
        raise ValueError('arXiv 没有返回有效检索结果，请稍后重试')
    for entry in parsed.entries:
        j = encode_feedparser_dict(entry)
        if j.get('title') == 'Error':
            raise ValueError(j.get('summary', 'arXiv 查询失败')[:150])
        j['_idv'], j['_id'], j['_version'] = parse_arxiv_url(j['id'])
        j.pop('summary_detail', None)
        j.pop('title_detail', None)
        out.append(j)
    return out
