"""Find captioned figures locally and render the original PDF graphics, including vectors."""
from io import BytesIO
import re
from threading import Lock

import pypdfium2 as pdfium

from reading import store_image

# PDFium is process-global and not thread safe.
pdf_lock = Lock()
CAPTION = re.compile(r'(?im)^[ \t]*(?:fig(?:ure)?\.?|图)\s*(\d+[a-z]?)\s*[:.：]\s*([^\r\n]+)')
CATEGORIES = {
    '架构图': (r'architecture|架构|framework|pipeline|系统框架', r'overview|model|模型|整体'),
    '实验图': (r'evaluat|results?|performance|benchmark|实验|性能|评测', r'%|hours?|success|对比'),
    '消融图': (r'ablat|消融', r'component|design|模块'),
}


def classify(line):
    for label in ('消融图', '架构图', '实验图'):
        pattern, bonus = CATEGORIES[label]
        if re.search(pattern, line, re.I):
            return label, 1 + bool(re.search(bonus, line, re.I))


def candidates(page, text, number):
    count = text.count_chars()
    if not 0 < count < 100000:
        return
    raw = text.get_text_range(0, count)
    width, height = page.get_size()
    if min(width, height) < 100 or page.get_rotation():
        return
    for match in CAPTION.finditer(raw):
        caption = match[2].strip()
        kind = classify(caption)
        if not kind:
            continue
        # Search the PDF text layer for actual char indices (ligatures may shift offsets).
        search = text.search(match[0].strip()[:25], match_case=True)
        try:
            hit = search.get_next()
            if not hit:
                continue
            left, _, _, top = text.get_charbox(hit[0])
        finally:
            search.close()
        if not 0 < top < height or left > width * .72:
            continue
        # Bound the crop by preceding prose. Avoid cutting multi-panel figures at
        # internal gutters. Use the full page for uncertain or side-by-side layouts.
        bottom = height - top - 2
        upper = .06 * height
        if left < width * .36:
            for line in re.finditer(r'(?m)^[^\r\n]{24,}', raw[:match.start()]):
                if line.start() >= count:
                    continue
                y = height - text.get_charbox(line.start())[1]
                prose = len(line[0]) >= 65 and len(line[0].split()) >= 7
                if upper < y < bottom and (prose or y-upper < 14 and line[0].endswith('.')):
                    upper = y + 5
        overview = left >= width * .36 or bottom-upper < .11 * height
        label, score = kind
        yield dict(label=label, number=match[1], page=number, caption=caption[:160],
                   score=score, overview=overview, bounds=(upper,bottom))


def extract(pid, path):
    best = {}
    results = []
    with pdf_lock, pdfium.PdfDocument(path) as doc:
        for index in range(len(doc)):
            page = doc[index]
            try:
                text = page.get_textpage()
                try:
                    for fig in candidates(page,text,index+1):
                        label = fig['label']
                        if label not in best or fig['score'] > best[label]['score']:
                            best[label] = fig
                finally:
                    text.close()
            finally:
                page.close()
        for label in CATEGORIES:
            if label not in best:
                continue
            fig = best[label]
            page = doc[fig['page']-1]
            try:
                width,height = page.get_size()
                scale = min(2.5, 1700 / max(width,height))
                bitmap = page.render(scale=scale)
                try:
                    img = bitmap.to_pil().convert('RGB')
                finally:
                    bitmap.close()
                upper, bottom = fig.pop('bounds')
                if not fig['overview']:
                    img = img.crop((0, round(upper*scale), img.width, round(bottom*scale)))
                buf = BytesIO()
                img.save(buf, format='PNG')
                fig['url'] = store_image(pid, buf.getvalue())
                results.append(fig)
            finally:
                page.close()
    return results
