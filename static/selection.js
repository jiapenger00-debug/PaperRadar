import {capture, enableNotes, notify, prepareHighlight, showPanel} from './notes.js';

const $ = selector => document.querySelector(selector);
const narrow = matchMedia('(max-width: 850px)');
const panel = $('#translator');
const mode = $('#mode');
const toggle = $('#translateToggle');
const source = $('#source');
const translate = $('#translate');
const copyResult = $('[data-copy=result]');
let enabled = true;
let current;
let dragging = false;
let timer;

function cleanText(text) {
  return text.normalize('NFC')
    .replace(/[\u00ad\u200b]/g, '')
    .replace(/[ﬀﬁﬂﬃﬄ]/g, ligature => ligature.normalize('NFKC'))
    .replace(/π\s*(\d)(?!\d|\.\d)/g, (_, n) => 'π' + '₀₁₂₃₄₅₆₇₈₉'[n])
    .replace(/(\w)-[ \t]*\r?\n\s*(?=\w)/g, '$1-')
    .replace(/\s+/g, ' ').trim();
}

function selectedPassage() {
  const selection = document.getSelection();
  if (!selection.rangeCount || selection.isCollapsed) return;
  const range = selection.getRangeAt(0);
  const viewer = $('#viewer');
  if (!viewer.contains(range.commonAncestorContainer)) return;
  const first = range.startContainer.parentElement.closest('.page');
  const last = range.endContainer.parentElement.closest('.page');
  if (!first || !last) return;
  const text = cleanText(selection.toString());
  if (!text) return;
  const start = first.dataset.pageNumber;
  const end = last.dataset.pageNumber;
  return { text, page: first === last ? start : start + '–' + end, anchors: capture(range, start, end) };
}

function setStatus(message = '', busy = false) {
  $('#status').hidden = !message;
  $('#status').classList.toggle('busy', busy);
  $('#status span').textContent = message;
}

function displaySelection(item) {
  current = item;
  showPanel(false);
  $('#empty').hidden = true;
  $('#selection').hidden = false;
  $('#sourceTitle').textContent = '原文 · 第 ' + item.page + ' 页';
  source.textContent = item.text;
  prepareHighlight(item);
  source.classList.remove('full');
  $('#expand').hidden = source.scrollHeight <= source.clientHeight + 1;
  $('#expand').textContent = '展开原文';
  $('#expand').setAttribute('aria-expanded', 'false');
  $('#content').scrollTop = 0;
  $('#result').textContent = '';
  copyResult.hidden = $('#model').hidden = $('#terms').hidden = true;
  setStatus();
  translate.textContent = '翻译选中内容';
  translate.hidden = false;
  if ([...item.text].length > 6000) {
    translate.hidden = true;
    setStatus('每次最多翻译 6000 个字符，请缩小选区。');
  }
}

function displayResult(data) {
  setStatus();
  $('#result').textContent = data.summary;
  current.translation = data.summary;
  prepareHighlight(current);
  copyResult.hidden = false;
  $('#model').textContent = data.model + (data.fallback ? ' · 备用翻译' : '');
  $('#model').hidden = false;
  const terms = Object.entries(data.terms);
  $('#terms').hidden = !terms.length;
  $('#terms summary').textContent = '核对术语（' + terms.length + '）';
  const list = $('#terms dl');
  list.replaceChildren();
  for (const [en, zh] of terms) {
    const term = document.createElement('dt');
    const translation = document.createElement('dd');
    term.textContent = en;
    translation.textContent = zh;
    list.append(term, translation);
  }
}

async function requestTranslation() {
  if (!current || translate.hidden) return;
  const item = current;
  translate.hidden = true;
  setStatus('正在翻译并核对术语…', true);
  try {
    const response = await fetch(document.body.dataset.api + '/translation', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Radar': '1' },
      body: JSON.stringify({ passage: item.text })
    });
    const data = await response.json();
    if (item !== current) return;
    if (!response.ok) {
      if(data.setup)promptSetup(data.setup);
      throw new Error(data.error);
    }
    displayResult(data);
  } catch (error) {
    if (item !== current) return;
    setStatus(error instanceof TypeError || error instanceof SyntaxError
      ? '无法连接本地翻译服务，请检查 PaperRadar。' : error.message);
    translate.textContent = '重试';
    translate.hidden = false;
  }
}

function readSelection(copied = false) {
  clearTimeout(timer);
  if (!enabled) return;
  const item = selectedPassage();
  if (!item) return;
  if (item.text !== current?.text || item.page !== current.page ||
      item.anchors[0]?.start !== current.anchors[0]?.start) displaySelection(item);
  else showPanel(false);
  if (mode.value === 'manual' || translate.hidden) return;
  if (copied) requestTranslation();
  else if (mode.value === 'select') timer = setTimeout(requestTranslation, 400);
}

function setMode() {
  clearTimeout(timer);
  radarStorage.set('readerTranslationMode', mode.value);
  const guides = {
    select: ['选中 PDF 原文，即可翻译', '按 Ctrl+C 也可以复制原文并立即翻译。'],
    copy: ['复制 PDF 原文，即可翻译', '选中文字后按 Ctrl+C，或使用右键菜单复制。'],
    manual: ['选中要翻译的文字', '点击“翻译选中内容”查看中文。']
  };
  const [title, hint] = guides[mode.value];
  $('#guide').textContent = title;
  $('#hint').textContent = hint;
}

function setEnabled(value) {
  enabled = value;
  clearTimeout(timer);
  if (enabled) showPanel(false);
  else panel.hidden = true;
  toggle.setAttribute('aria-pressed', String(enabled));
  toggle.title = enabled ? '关闭划词翻译' : '开启划词翻译';
}

async function copyText(id) {
  try {
    await navigator.clipboard.writeText($('#' + id).textContent);
    notify(id === 'source' ? '已复制原文' : '已复制译文');
  } catch {
    notify('复制失败，请选中文字后按 Ctrl+C');
  }
}

export function enableTranslation(viewer, events) {
  enableNotes(viewer, events);
  const preference = radarStorage.get('readerTranslationMode');
  if (['select', 'copy', 'manual'].includes(preference)) mode.value = preference;
  setMode();
  setEnabled(true);
  if (narrow.matches) panel.hidden = true;
  mode.onchange = setMode;
  toggle.onclick = () => setEnabled(panel.hidden || !$('#notes').hidden);
  $('#translateTab').onclick = () => setEnabled(true);
  $('#close').onclick = () => {
    $('#notesToggle').setAttribute('aria-pressed', 'false');
    if (narrow.matches || !$('#notes').hidden) panel.hidden = true;
    else setEnabled(false);
  };
  narrow.onchange = () => { panel.hidden = !enabled || narrow.matches; };
  translate.onclick = requestTranslation;
  $('#expand').onclick = event => {
    const expand = source.classList.toggle('full');
    event.target.textContent = expand ? '收起原文' : '展开原文';
    event.target.setAttribute('aria-expanded', String(expand));
  };
  for (const button of document.querySelectorAll('[data-copy]')) {
    button.onclick = () => copyText(button.dataset.copy);
  }

  $('#viewer').addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    dragging = true;
    clearTimeout(timer);
  });
  document.addEventListener('pointerup', () => {
    if (!dragging) return;
    dragging = false;
    readSelection();
  });
  window.addEventListener('pointercancel', () => { dragging = false; });
  document.addEventListener('selectionchange', () => {
    if (!dragging && !document.getSelection().isCollapsed) readSelection();
  });
  // PDF.js handles the clipboard itself and stops the event at the text layer.
  document.addEventListener('copy', () => readSelection(true), true);
}
