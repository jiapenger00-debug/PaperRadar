"""Chapter-sized, page-addressable PDF reading. Only verified quotes reach synthesis."""
import hashlib
import json
import re

from pypdf import PdfReader

from aslite import db
import figures
import study
import translation

LIMIT = 20000
HEADING = re.compile(
    r'^(?:\d{1,2}\.?[ \t]+[A-Z\u4e00-\u9fff][^\n]{1,75}|'
    r'Abstract|Introduction|Related Work|Method(?:ology)?|Experiments?|Results|Discussion|'
    r'Conclusions?|References|Appendix(?: [A-Z])?|[一二三四五六七八九十]+、.{2,40}|摘要|参考文献)$')
PROMPT = ('按章节提取有原文依据的发现。尤其注意动作表示、训练目标、对照方法、实验条件和定量差异。'
          '本段未涉及的项目返回 null。仅含文献列表时所有项返回 null。本段属于 ')


def extract(path):
    try:
        with path.open('rb') as file:
            pdf = PdfReader(file, strict=False)
            if len(pdf.pages) > 200:
                raise ValueError
            pages = [p.extract_text() or '' for p in pdf.pages]
    except Exception:
        raise ValueError('无法读取 PDF，请检查是否损坏、加密或超过 200 页') from None
    if not any(s.strip() for s in pages):
        raise ValueError('PDF 缺少文字层，暂不支持扫描件精读')
    if sum(map(len,pages)) > 500000:
        raise ValueError('全文超过 50 万字符，请改用抽样精读')
    return pages


def chapters(pages, limit=LIMIT):
    """Split on major headings, preserving page IDs across chapter and size boundaries."""
    title, sources, size = '开篇', {}, 0
    for page, text in enumerate(pages,1):
        key = str(page)
        for line in text.splitlines(keepends=True):
            heading = line.strip()
            if HEADING.fullmatch(heading) and not heading.endswith(('.', '?')):
                if size >= min(1200, limit):
                    yield title, sources
                    sources, size = {}, 0
                title = heading
            while line:
                if size == limit:
                    yield title, sources
                    sources, size = {}, 0
                take = min(len(line), limit-size)
                sources[key] = sources.get(key,'') + line[:take]
                size += take
                line = line[take:]
    if size:
        yield title, sources


def read_part(pid, sources, question, allow_empty):
    cfg = translation.config()
    key = [study.SYSTEM, study.SECTIONS, sources, question, cfg['provider'], cfg['fallback'],
           cfg['terms'], {k:v['model'] for k,v in cfg['providers'].items() if k!='custom'}]
    if cfg['provider']=='custom':
        key.append([cfg['providers']['custom']['model'],cfg['providers']['custom']['endpoint']])
    fingerprint = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    with db.database() as conn:
        row = conn.execute('SELECT result FROM study_parts WHERE paper=? AND fingerprint=?',
                           (pid,fingerprint)).fetchone()
    if row:
        return json.loads(row[0])

    def validate(raw):
        if allow_empty and all(k in raw and raw[k] is None for k in study.SECTIONS):
            return {}
        return study.verify(raw, sources, study.SECTIONS)

    data = study.ask(sources, study.SECTIONS, validate, question)
    with db.database() as conn:
        conn.execute('INSERT OR REPLACE INTO study_parts VALUES(?,?,?)',
                     (pid,fingerprint,json.dumps(data)))
    return data


def analyze(p, progress=lambda message: None):
    if not p['filename']:
        raise ValueError('全文精读需要先下载 PDF')
    path = db.pdf_path(p)
    stamp = study.signature(p)
    pages = extract(path)
    parts = [(title,src) for title,src in chapters(pages) if any(t.strip() for t in src.values())]
    if len(parts)>36:
        raise ValueError('全文分段超过 36 段，请改用抽样精读')
    answers, outline, evidence, page_ids = [], [], {}, {}
    result = {}
    for i,(title,sources) in enumerate(parts,1):
        progress(f'精读 {i}/{len(parts)} · 第 {min(map(int,sources))}–{max(map(int,sources))} 页')
        answer = read_part(p['id'], sources, PROMPT + title, True)
        answers.append(answer)
        rows = answer['result']
        if not rows:
            continue
        for section,row in rows.items():
            result.setdefault(section,row)
            key = f'E{len(evidence)+1}'
            evidence[key] = row['quote']
            page_ids[key] = row['source']
        # Keep one page-addressable observation per chapter, including later appendices.
        point = next(rows[k] for k in ('实验结果','模型与方法','核心创新',*study.SECTIONS) if k in rows)
        outline.append(dict(title=title,point=point))
    if not result:
        raise ValueError('全部章节均未找到可匹配原文的引文')
    if len(outline)>1:
        progress('汇总各章节并复核引文')
        answer = read_part(p['id'], evidence,
                           '从各章节已核实的原文摘录中按主题归纳。优先量化结果、比较基线与限制。', False)
        answers.append(answer)
        for section,row in answer['result'].items():
            result[section] = dict(row, source=page_ids[row['source']])
    progress('提取架构图、实验图和消融图')
    warning = ''
    try:
        images = figures.extract(p['id'], path)
    except (ValueError, OSError, RuntimeError, IndexError, OverflowError, figures.pdfium.PdfiumError):
        warning = '图表提取失败，请在阅读器手动截取。'
        images = []
    count = sum(bool(page.strip()) for page in pages)
    data = dict(result=result, model=' / '.join(dict.fromkeys(a['model'] for a in answers)),
                provider=' / '.join(dict.fromkeys(a['provider'] for a in answers)),
                fallback=any(a['fallback'] for a in answers),
                coverage=f'全文 · {count}/{len(pages)} 页有文字层 · 共 {len(parts)} 段',
                outline=outline, figures=images, warning=warning, full=True)
    if stamp != study.signature(p):
        raise ValueError('精读期间 PDF 已更改，请重试')
    with db.database() as conn:
        conn.execute('INSERT OR REPLACE INTO studies VALUES(?,?,?)',
                     (p['id'],stamp,json.dumps(data)))
    return data
