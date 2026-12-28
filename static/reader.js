import * as pdfjs from './vendor/pdfjs/pdf.min.mjs';
import { EventBus, FindState, LinkTarget, PDFFindController, PDFLinkService, PDFViewer } from './vendor/pdfjs/web/pdf_viewer.mjs';
import { enableTranslation } from './selection.js';
import { notify } from './notes.js';
import './clip.js';

const $ = selector => document.querySelector(selector);
const assets = new URL('./vendor/pdfjs/', import.meta.url).href;
pdfjs.GlobalWorkerOptions.workerSrc = assets + 'pdf.worker.min.mjs';

const viewport = $('#viewport');
const events = new EventBus();
const links = new PDFLinkService({ eventBus: events, externalLinkTarget: LinkTarget.BLANK });
const find = new PDFFindController({ eventBus: events, linkService: links });
const viewer = new PDFViewer({
  container: viewport,
  viewer: $('#viewer'),
  eventBus: events,
  linkService: links,
  findController: find,
  imageResourcesPath: assets + 'web/images/',
  annotationEditorMode: pdfjs.AnnotationEditorType.DISABLE,
  enableSelectionRendering: false
});
links.setViewer(viewer);

function showError(message) {
  const loading = $('#loading');
  loading.textContent = message;
  loading.hidden = false;
}

function setPage(number) {
  if (Number.isInteger(number) && number > 0 && number <= viewer.pagesCount) {
    viewer.currentPageNumber = number;
  }
  $('#pageNumber').value = viewer.currentPageNumber;
}

function updatePage(number) {
  $('#pageNumber').value = number;
  $('#previous').disabled = number <= 1;
  $('#next').disabled = number >= viewer.pagesCount;
  if ($('#thumbs').hidden) return;
  $('#thumbs [aria-current]')?.removeAttribute('aria-current');
  const thumb = $('#thumbs').children[number - 1];
  thumb.setAttribute('aria-current', 'page');
  thumb.scrollIntoView({ block: 'nearest' });
}

let progressTimer;
let pendingPage;
async function saveProgress() {
  clearTimeout(progressTimer);
  if (!pendingPage) return;
  const page = pendingPage;
  pendingPage = null;
  try {
    const response = await fetch(document.body.dataset.api + '/progress', {
      method: 'POST', keepalive: true,
      headers: {'Content-Type': 'application/json', 'X-Radar': '1'},
      body: JSON.stringify({page, pages: viewer.pagesCount})
    });
    if (!response.ok) throw new Error();
  } catch {
    if (viewer.currentPageNumber === page) pendingPage = page;
    notify('未能保存阅读进度');
  }
}
window.addEventListener('pagehide', saveProgress);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) saveProgress();
});

events.on('pagesinit', () => {
  trackActiveReading();
  $('#total').textContent = '/ ' + viewer.pagesCount;
  viewer.currentScaleValue = 'page-width';
  if (location.hash) links.setHash(location.hash.slice(1));
  else setPage(Math.min(viewer.pagesCount, Number(document.body.dataset.page)));
  updatePage(viewer.currentPageNumber);
  events.on('pagechanging', ({ pageNumber }) => {
    updatePage(pageNumber);
    pendingPage = pageNumber;
    clearTimeout(progressTimer);
    progressTimer = setTimeout(saveProgress, 400);
  });
  if (location.hash) {
    pendingPage = viewer.currentPageNumber;
    progressTimer = setTimeout(saveProgress, 400);
  }
});

function trackActiveReading() {
  const pid = Number(document.body.dataset.api.split('/').pop());
  let activity = performance.now(), previous = activity, seconds = 0;
  for(const event of ['pointerdown','pointermove','keydown','wheel','touchstart','focus']){
    window.addEventListener(event,()=>{activity=performance.now();},{passive:true});
  }
  setInterval(()=>{
    const now=performance.now(), elapsed=now-previous;
    previous=now;
    if(document.hidden || !document.hasFocus() || elapsed>3500 || now-activity>90000)return;
    seconds+=elapsed/1000;
    if(seconds<15)return;
    seconds-=15;
    fetch('/api/interests',{method:'POST',headers:{'Content-Type':'application/json','X-Radar':'1'},
      body:JSON.stringify({action:'dwell',pid})}).catch(()=>{});
  },1000);
}
events.on('pagerendered', ({ error }) => {
  if (error) showError('页面渲染失败，请点击右上角打开原始 PDF。');
  else $('#loading').hidden = true;
});
// PI's report draws π as a vector path. Only the lowered numeral is selectable.
// Restore the missing glyph in its gap, without rewriting ordinary numbers.
const piModel = /^π([₀-₉])[:：]/.exec($('h1').textContent);
if (piModel) {
  events.on('textlayerrendered', ({ source, error }) => {
    if (error) return;
    const layer = source.textLayer.div;
    const digit = piModel[1].normalize('NFKC');
    const fontSize = node => parseFloat(node.style.getPropertyValue('--font-height'));
    for (const span of layer.querySelectorAll('span[role="presentation"]')) {
      if (span.textContent !== digit) continue;
      const before = span.previousElementSibling;
      const after = span.nextElementSibling;
      if (before?.textContent === 'π') continue;
      const base = before?.textContent === ' ' ? before : after;
      if (!base || (base === after && !after.textContent.startsWith(':'))) continue;
      if (!(fontSize(span) < fontSize(base) * 0.8 && parseFloat(span.style.top) > parseFloat(base.style.top))) continue;
      const symbol = document.createElement('span');
      symbol.setAttribute('role', 'presentation');
      symbol.style.setProperty('--font-height', fontSize(base) + 'px');
      symbol.style.top = base.style.top;
      symbol.style.left = 'calc(' + span.style.left + ' - 0.48em)';
      symbol.textContent = 'π';
      span.before(symbol);
    }
  });
}
enableTranslation(viewer, events);
events.on('scalechanging', ({ scale }) => {
  $('#zoom option').textContent = Math.round(scale * 100) + '%';
  $('#zoom').value = 'current';
});

$('#previous').onclick = () => setPage(viewer.currentPageNumber - 1);
$('#next').onclick = () => setPage(viewer.currentPageNumber + 1);
$('#pageNumber').onfocus = event => event.target.select();
$('#pageNumber').onchange = event => setPage(Number(event.target.value));
$('#pageNumber').onkeydown = event => {
  if (event.key === 'Enter') event.target.blur();
};
$('#zoom').onchange = event => { viewer.currentScaleValue = event.target.value; };
$('#larger').onclick = () => viewer.increaseScale();
$('#smaller').onclick = () => viewer.decreaseScale();
$('#rotate').onclick = () => { viewer.pagesRotation = (viewer.pagesRotation + 90) % 360; };
new ResizeObserver(() => {
  const scale = viewer.currentScaleValue;
  if (scale === 'page-width' || scale === 'page-fit') viewer.currentScaleValue = scale;
}).observe(viewport);

const thumbs = $('#thumbs');
function createThumbnails(pdf) {
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const canvas = entry.target;
      observer.unobserve(canvas);
      drawThumb(pdf, canvas).catch(() => { canvas.hidden = true; });
    }
  }, { root: thumbs, rootMargin: '180px' });
  for (let page = 1; page <= pdf.numPages; page++) {
    const button = document.createElement('button');
    const canvas = document.createElement('canvas');
    canvas.width = 228;
    canvas.height = 296;
    button.append(canvas, String(page));
    button.setAttribute('aria-label', '第 ' + page + ' 页');
    button.onclick = () => {
      setPage(page);
      if (window.innerWidth <= 1050) toggleThumbs();
    };
    thumbs.append(button);
    observer.observe(canvas);
  }
}

async function drawThumb(pdf, canvas) {
  const page = await pdf.getPage(Number(canvas.parentElement.textContent));
  const scale = canvas.width / page.getViewport({ scale: 1 }).width;
  const view = page.getViewport({ scale });
  canvas.height = Math.ceil(view.height);
  await page.render({ canvas, viewport: view }).promise;
}

function toggleThumbs() {
  if (!viewer.pagesCount) return;
  thumbs.hidden = !thumbs.hidden;
  $('#thumbToggle').setAttribute('aria-pressed', String(!thumbs.hidden));
  if (!thumbs.hidden) {
    if (!thumbs.childElementCount) createThumbnails(viewer.pdfDocument);
    updatePage(viewer.currentPageNumber);
  }
}
$('#thumbToggle').onclick = toggleThumbs;

const bar = $('#findBar');
const query = $('#query');
function showFind(open) {
  bar.hidden = !open;
  if (open) {
    query.focus();
    query.select();
    if (query.value) search();
  } else {
    events.dispatch('findbarclose', { source: bar });
    viewport.focus();
  }
}
function search(type = '', findPrevious = false) {
  events.dispatch('find', {
    source: bar, type, query: query.value, findPrevious, highlightAll: true,
    caseSensitive: false, entireWord: false, matchDiacritics: false
  });
}
function updateMatches({ matchesCount, state }) {
  const { current, total } = matchesCount;
  $('#matchCount').textContent = state === FindState.PENDING ? '…' : current + ' / ' + total;
}
events.on('updatefindcontrolstate', updateMatches);
events.on('updatefindmatchescount', updateMatches);
$('#findToggle').onclick = () => showFind(bar.hidden);
$('#findClose').onclick = () => showFind(false);
$('#findPrev').onclick = () => search('again', true);
query.oninput = () => search();
bar.onsubmit = event => {
  event.preventDefault();
  search('again');
};
document.addEventListener('keydown', event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'f') {
    event.preventDefault();
    showFind(true);
  } else if (event.key === 'Escape' && !bar.hidden) {
    showFind(false);
  } else if (event.key === 'Escape' && !thumbs.hidden) {
    toggleThumbs();
  }
});

async function load() {
  const pdf = await pdfjs.getDocument({
    url: document.body.dataset.api + '/pdf?raw',
    cMapUrl: assets + 'cmaps/',
    cMapPacked: true,
    standardFontDataUrl: assets + 'standard_fonts/',
    wasmUrl: assets + 'wasm/',
    iccUrl: assets + 'iccs/',
  }).promise;
  links.setDocument(pdf);
  viewer.setDocument(pdf);
}
load().catch(() => showError('无法加载文档，请重新下载或点击右上角打开原始 PDF。'));
