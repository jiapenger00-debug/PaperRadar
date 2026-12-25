const $ = selector => document.querySelector(selector);
const target = document.body.dataset.api + '/highlights';
const save = $('#saveHighlight');
const paperText = $('#paperText');
const findNote = $('#findNote');
let notes = [];
let current;
let loaded = false;
let noticeTimer;
let pendingJump;

export function notify(text) {
  const notice = $('#notice');
  notice.textContent = text;
  notice.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { notice.hidden = true; }, 2300);
}

export function showPanel(showNotes) {
  $('#translator').hidden = false;
  $('#mode').hidden = $('#content').hidden = showNotes;
  $('#export').hidden = $('#notes').hidden = !showNotes;
  $('#notesTab').setAttribute('aria-pressed', String(showNotes));
  $('#translateTab').setAttribute('aria-pressed', String(!showNotes));
  $('#notesToggle').setAttribute('aria-pressed', String(showNotes));
}

// DOM text offsets survive zoom, rotation, and PDF.js replacing spans during search.
export function capture(range, startPage, endPage) {
  const anchors = [];
  for (let page = Number(startPage); page <= Number(endPage); page++) {
    const layer = textLayer(page);
    if (!layer) return [];
    const offset = (node, index) => {
      const before = document.createRange();
      before.selectNodeContents(layer);
      before.setEnd(node, index);
      return before.toString().length;
    };
    const start = layer.contains(range.startContainer) ? offset(range.startContainer, range.startOffset) : 0;
    const end = layer.contains(range.endContainer) ? offset(range.endContainer, range.endOffset) : undefined;
    const quote = layer.textContent.slice(start, end);
    if (quote.trim()) anchors.push({page, start, quote});
  }
  return anchors;
}

function textLayer(page) {
  return $('#viewer .page[data-page-number="' + page + '"] .textLayer');
}

function restore({page, start, quote}) {
  const layer = textLayer(page);
  if (!layer) return;
  const text = layer.textContent;
  if (!text.startsWith(quote, start)) {
    // A replacement PDF can shift the text. Relocate only an unambiguous match.
    start = text.indexOf(quote);
    if (start < 0 || start !== text.lastIndexOf(quote)) return;
  }
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  let offset = 0;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const end = offset + node.length;
    if (offset <= start && start < end) range.setStart(node, start - offset);
    if (end >= start + quote.length) {
      range.setEnd(node, start + quote.length - offset);
      return range;
    }
    offset = end;
  }
}

function paint() {
  const ranges = [];
  for (const note of notes) {
    for (const anchor of note.anchors) {
      const range = restore(anchor);
      if (range) ranges.push(range);
    }
  }
  if (CSS.highlights) CSS.highlights.set('passages', new Highlight(...ranges));
  if (!pendingJump) return;
  const rect = restore(pendingJump)?.getClientRects()[0];
  if (!rect) return;
  pendingJump = null;
  const view = $('#viewport');
  const bounds = view.getBoundingClientRect();
  const left = rect.left < bounds.left || rect.left > bounds.right ? rect.left - bounds.left - 24 : 0;
  view.scrollBy(left, rect.top - bounds.top - view.clientHeight * 0.23);
}

let frame;
function schedulePaint() {
  if (frame || !notes.length && !pendingJump) return;
  frame = requestAnimationFrame(() => { frame = null; paint(); });
}

function jump(note, viewer) {
  const anchor = note.anchors[0];
  if (anchor.page > viewer.pagesCount) return notify('当前 PDF 中找不到该页');
  if (matchMedia('(max-width: 850px)').matches) $('#close').click();
  viewer.currentPageNumber = anchor.page;
  pendingJump = anchor;
  schedulePaint();
  setTimeout(() => {
    if (pendingJump === anchor) {
      pendingJump = null;
      notify('已跳到原页，未能匹配原文位置');
    }
  }, 5000);
}

function matchingNote() {
  return notes.find(n => n.anchors.length === current.anchors.length &&
    n.anchors.every((a, i) => a.page === current.anchors[i].page &&
      a.start === current.anchors[i].start && a.quote === current.anchors[i].quote));
}

export function prepareHighlight(item) {
  current = item;
  save.hidden = !item?.anchors.length || [...item.text].length > 6000;
  if (save.hidden) return;
  const saved = matchingNote();
  save.classList.toggle('saved', !!saved);
  $('#saveHighlight span').textContent = saved
    ? (!saved.translation && item.translation ? '补存译文' : '已高亮 · 查看笔记')
    : (item.translation ? '保存双语高亮' : '高亮并保存');
}

function renderNote(note, viewer, change) {
  const card = $('#noteCard').content.firstElementChild.cloneNode(true);
  const get = selector => card.querySelector(selector);
  const first = note.anchors[0].page, last = note.anchors.at(-1).page;
  card.id = 'note-' + note.id;
  get('.jump span').textContent = '第 ' + (first === last ? first : first + '–' + last) + ' 页';
  get('.jump').onclick = () => jump(note, viewer);
  get('.original').textContent = note.source;
  if (note.source.length > 180 && note.translation) {
    get('.original').classList.add('collapsed');
    get('.more').hidden = false;
    get('.more').onclick = () => {
      const collapsed = get('.original').classList.toggle('collapsed');
      get('.more').textContent = collapsed ? '展开原文' : '收起原文';
      get('.more').setAttribute('aria-expanded', String(!collapsed));
    };
  }
  get('.translated').textContent = note.translation;
  get('.comment').textContent = note.comment;
  get('.edit span').textContent = note.comment ? '编辑批注' : '添加批注';
  const editor = get('form');
  function edit(open) {
    get('.noteActions').hidden = get('.comment').hidden = open;
    editor.hidden = !open;
    if (open) {
      get('textarea').defaultValue = get('textarea').value = note.comment;
      get('textarea').focus();
    }
  }
  get('.edit').onclick = () => edit(true);
  get('form button[type=button]').onclick = () => edit(false);
  editor.onsubmit = async event => {
    event.preventDefault();
    const input = get('textarea');
    if (input.readOnly) return;
    input.readOnly = true;
    try {
      await change('/' + note.id, {comment: input.value, previous_comment: note.comment}, '批注已保存');
    } finally {
      input.readOnly = false;
    }
  };
  get('.copyPassage').onclick = async () => {
    const title = $('h1').textContent + ' · ' + get('.jump span').textContent;
    try {
      await navigator.clipboard.writeText([title, note.source, note.translation, note.comment].filter(Boolean).join('\n\n'));
      notify('已复制到剪贴板');
    } catch {
      notify('请选中文字后按 Ctrl+C');
    }
  };
  get('.delete').onclick = () => {
    if (confirm('删除这处高亮、译文和批注？')) {
      change('/' + note.id, {delete: true, previous_comment: note.comment}, '已删除高亮');
    }
  };
  return card;
}

function noteState() {
  const dirty = paperText.value !== paperText.defaultValue;
  $('#paperNoteState').textContent = dirty ? '未保存' : paperText.value ? '已保存' : '';
  $('#savePaperNote').disabled = !dirty || paperText.readOnly;
}

async function savePaperNote() {
  if ($('#savePaperNote').disabled) return;
  paperText.readOnly = true;
  noteState();
  try {
    const value = paperText.value.trim() ? paperText.value : '';
    const response = await fetch(document.body.dataset.api, {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Radar': '1'},
      body: JSON.stringify({note: value, previous_note: paperText.defaultValue})
    });
    if (!response.ok) throw new Error((await response.json()).error);
    paperText.defaultValue = paperText.value = value;
    notify('已保存整篇笔记');
  } catch (error) {
    notify(error.message || '保存失败，请重试');
  } finally {
    paperText.readOnly = false;
    noteState();
  }
}

function filterNotes() {
  const terms = findNote.value.toLowerCase().trim().split(/\s+/);
  let visible = 0;
  for (const note of notes) {
    const card = $('#note-' + note.id);
    const text = [note.source, note.translation, note.comment].join(' ').toLowerCase();
    card.hidden = card.querySelector('form').hidden && !terms.every(t => text.includes(t));
    if (!card.hidden) visible++;
  }
  $('#noteMiss').hidden = !notes.length || visible > 0;
}

export function enableNotes(viewer, events) {
  noteState();
  findNote.oninput = filterNotes;
  paperText.oninput = noteState;
  $('#savePaperNote').onclick = savePaperNote;
  $('#notes').addEventListener('keydown', e => {
    if (e.target.matches('textarea') && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      if (e.target === paperText) savePaperNote();
      else e.target.form.requestSubmit();
    }
  });
  window.addEventListener('beforeunload', e => {
    const editors = document.querySelectorAll('#paperText, #noteList form:not([hidden]) textarea');
    if (Array.from(editors).some(editor => editor.value !== editor.defaultValue)) {
      e.preventDefault();
      e.returnValue = true;
    }
  });
  let busy = false;
  async function change(path, data, message) {
    if (busy) return notify('正在保存，请稍候');
    busy = save.disabled = true;
    try {
      const response = await fetch(target + (data ? path : '?include_note=1'), data ? {
        method: 'POST', headers: {'Content-Type': 'application/json', 'X-Radar': '1'},
        body: JSON.stringify(data)
      } : {});
      const results = await response.json();
      if (!response.ok) throw new Error(results.error);
      if (!data && paperText.value === paperText.defaultValue) {
        paperText.defaultValue = paperText.value = results.note;
        noteState();
      }
      notes = data ? results : results.highlights;
      loaded = true;
      $('#noteCount').textContent = notes.length;
      $('#noNotes').hidden = !!notes.length;
      $('#noNotes').textContent = '在 PDF 上选中一段文字，点击“高亮并保存”，即可在这里添加批注。';
      // Retain open drafts when editing a different highlight or adding a new one.
      const cards = notes.map(n => {
        const card = $('#note-' + n.id);
        if (card && !card.querySelector('form').hidden && path !== '/' + n.id) return card;
        return renderNote(n, viewer, change);
      });
      $('#noteList').replaceChildren(...cards);
      findNote.hidden = !notes.length;
      filterNotes();
      prepareHighlight(current);
      paint();
      if (message) notify(message);
    } catch (error) {
      notify(error.message || '笔记操作失败');
      if (!loaded) $('#noNotes').textContent = '载入笔记失败，请重新打开笔记面板。';
    } finally {
      busy = save.disabled = false;
    }
  }
  const initial = change('');
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !busy && !$('#noteList form:not([hidden])')) change('');
  });
  $('#notesToggle').onclick = $('#notesTab').onclick = () => {
    showPanel(true);
    if (!loaded && !busy) change('');
  };
  save.onclick = async () => {
    const saved = matchingNote();
    if (saved && (saved.translation || !current.translation)) {
      showPanel(true);
      findNote.value = '';
      filterNotes();
      $('#note-' + saved.id).scrollIntoView({block: 'nearest'});
      return;
    }
    const item = current;
    await change('', {source: item.text, translation: item.translation || '', anchors: item.anchors},
      item.translation ? '已保存原文和译文' : '已保存原文高亮');
    if (item === current && matchingNote()) document.getSelection().removeAllRanges();
  };
  events.on('pagesinit', async () => {
    await initial;
    const id = Number(new URLSearchParams(location.hash.slice(1)).get('note'));
    const note = notes.find(n => n.id === id);
    if (note) {
      showPanel(true);
      $('#note-' + id).scrollIntoView({block: 'nearest'});
      jump(note, viewer);
    }
  });
  events.on('textlayerrendered', schedulePaint);
  new MutationObserver(changes => {
    if (changes.some(c => c.target.parentElement?.closest('.textLayer') ||
        c.target.classList?.contains('textLayer'))) schedulePaint();
  }).observe($('#viewer'), {childList: true, characterData: true, subtree: true});
}
