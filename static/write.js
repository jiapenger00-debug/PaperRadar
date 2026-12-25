'use strict';
const editor = $('#editor'), statusLine = $('#status');
const pid = $('main').dataset.id, endpoint = 'papers/' + pid;
const prefix = 'paperRadar.draft.' + pid + '.', draft = prefix + crypto.randomUUID();
let saved = editor.value, pending, previewTimer;
function update() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(()=>render($('#preview'), editor.value), 100);
  statusLine.textContent = saved === editor.value ? '已保存' : '草稿已保存在此浏览器';
  if (saved === editor.value) radarStorage.remove(draft);
  else if (!radarStorage.set(draft, editor.value)) statusLine.textContent='浏览器无法暂存草稿，请立即保存';
}
editor.oninput = update;
function insert(text) {
  editor.setRangeText(text, editor.selectionStart, editor.selectionEnd, 'end');
  editor.focus();
  update();
}
async function save() {
  if (pending) await pending;
  if (editor.value === saved) return;
  const note = editor.value.trim() ? editor.value : '';
  $('#save').disabled = true;
  pending = api(endpoint,{note, previous_note:saved});
  try {
    await pending;
    saved = note;
    for (const k of radarStorage.keys()) {
      if (k.startsWith(prefix) && radarStorage.get(k) === saved) radarStorage.remove(k);
    }
    if (!editor.value.trim()) editor.value = '';
    update();
  } finally {
    pending = null;
    $('#save').disabled = false;
  }
}
$('#save').onclick = async () => {await save(); notice('笔记已保存');};
window.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase()==='s' && !panel.open) {
    e.preventDefault(); $('#save').click();
  }
});
window.addEventListener('beforeunload', e => {
  if (saved !== editor.value) {e.preventDefault(); e.returnValue = true;}
});
$('#export').onclick = async () => {
  await save();
  location.href = '/api/' + endpoint + '/highlights.md';
};
let layout = 0;
$('#bundle').onclick = async () => {
  await save();
  location.href = '/api/' + endpoint + '/highlights.md?zip=1';
};
async function attach(file) {
  if (!file) return;
  if (file.size > 8*1024*1024) throw Error('图片最大 8 MB');
  const reader = new FileReader();
  reader.onload = async () => {
    const {url} = await api(endpoint+'/images', {data:reader.result.split(',')[1]});
    insert(`\n\n![插图](${url})\n\n`);
  };
  reader.readAsDataURL(file);
}
$('#image').onclick = () => $('#picker').click();
$('#picker').onchange = e => { attach(e.target.files[0]); e.target.value = ''; };
editor.addEventListener('paste', e => {
  const file = Array.from(e.clipboardData.files).find(f=>f.type.startsWith('image/'));
  if (file) {e.preventDefault(); attach(file);}
});
document.addEventListener('visibilitychange', async ()=>{
  if(document.hidden || pending || panel.open)return;
  const before = saved;
  const latest = await api(endpoint+'/highlights?include_note=1');
  if(pending || panel.open || before!==saved || latest.note===saved)return;
  if(editor.value!==saved) return notice('其他窗口已编辑笔记，当前草稿已保留，请核对后再保存。');
  editor.value=saved=latest.note;
  update(); notice('已载入其他窗口保存的笔记');
});
$('#layout').onclick = () => {
  layout = (layout + 1) % 3;
  $('main').className = ['split','split single','split single render'][layout];
  $('#layout span').textContent = ['专注写作','只看预览','分栏显示'][layout];
};
$('#preset').onclick = async ()=>{
  const {template} = await api(endpoint+'/template');
  show('笔记模板',`<p class="muted">可用变量 {标题}、{来源}。保存后对所有论文生效，清空并保存可恢复默认。</p>
    <textarea id="tpl" aria-label="自定义模板" rows="12" maxlength="8000">${h(template)}</textarea>
    <div class="line"><button id="keep">保存模板</button><button class="primary" id="apply">插入光标处</button></div>`);
  $('#keep').onclick = async () => {
    const result = await api(endpoint+'/template',{template:$('#tpl').value});
    $('#tpl').value = result.template; notice('模板已保存');
  };
  $('#apply').onclick = () => {
    const text = $('#tpl').value.replaceAll('{标题}',()=>$('h1').textContent)
      .replaceAll('{来源}',()=>`[原文](<${$('main').dataset.source}>)`);
    panel.close(); insert(text + '\n\n');
  };
};
function choices(title, items, select) {
  show(title, items.map((it,i)=>`<button class="entry" data-index="${i}"><strong>${h(it.label)}</strong>\n${h(it.text.slice(0,180))}</button>`).join('') || '暂无记录');
  $('#panel section').onclick = e=>{
    const row = e.target.closest('[data-index]');
    if(!row)return;
    $('#panel section').onclick = null;
    panel.close(); select(items[+row.dataset.index]);
  };
}
$('#extract').onclick = async () => {
  const list = await api(endpoint+'/highlights');
  choices('插入双语高亮', list.map(n=>({
    label:'第 '+n.page+' 页',
    text:[n.source,n.translation,n.comment].filter(Boolean).map(t=>'> '+t.replaceAll('\n','\n> ')).join('\n\n'),
    link:`[第 ${n.page} 页](/reader/${pid}#page=${n.page}&note=${n.id})`
  })), item=>insert('\n\n'+item.link+'\n\n'+item.text+'\n\n'));
};
function drafts() {
  return radarStorage.keys().filter(k => k.startsWith(prefix) && k !== draft)
    .map(k=>({label:'本机未保存草稿',text:radarStorage.get(k)})).filter(d=>d.text!==saved);
}
$('#history').onclick = async () => {
  const list = await api(endpoint+'/history');
  choices('历史版本 · 选择后预览', [...drafts(),...list.map(n=>({label:n.archived,text:n.content}))], item=>{
    show(item.label, '<textarea id="restoreBody" rows="12" readonly></textarea><button class="primary" id="restore">恢复到编辑区</button>');
    $('#restoreBody').value = item.text;
    $('#restore').onclick = ()=>{
      if (editor.value!==saved && !confirm('替换当前未保存的草稿？')) return;
      panel.close(); editor.value = item.text; update();
    };
  });
};
update();
if(drafts().length) notice('发现本机草稿，可从历史版本恢复。');

function studyPanel(data) {
  show('AI 精读', `<p class="muted">生成时会把${data.pdf ? 'PDF 文字（抽样最多 4.8 万字符，全文按章节多次调用并在本地提图）' : '摘要或来源简介'}和术语表发给
    ${h(data.model)}${data.fallback?'，失败时尝试 DeepSeek':''}。个人笔记和高亮仅在本机拼入结果。</p>
    <div class="line"><button id="generate">${data.pdf?'抽样精读':'生成精读'}</button>
    ${data.pdf?'<button id="fullStudy">全文精读与提图</button>':''}
    ${data.content?'<button id="intoNote" class="primary">放在个人笔记前</button>':''}</div><article class="md" id="studyResult"></article>`);
  render($('#studyResult'),data.content);
  if(data.content) $('#intoNote').onclick=()=>{
    if(editor.value.includes('> AI 精读') && !confirm('已有精读，继续插入一份？')) return;
    panel.close();
    editor.setSelectionRange(0,0);
    insert(data.content);
  };
  for(const b of panel.querySelectorAll('#generate, #fullStudy')) b.onclick=async ()=>{
    const full=b.id==='fullStudy', label=b.textContent;
    if(full && !confirm('将分批发送 PDF 全部可提取文字，可能产生多次 API 费用。继续？'))return;
    const buttons=panel.querySelectorAll('#generate, #fullStudy');
    buttons.forEach(el=>el.disabled=true);
    b.textContent='正在提取、分析并匹配引文…';
    try {
      const next=await api(endpoint+'/study',{full});
      if(b.isConnected && panel.open) studyPanel(next);
      else notice('精读已完成，可重新打开查看');
    } finally { buttons.forEach(el=>el.disabled=false); b.textContent=label; }
  };
}
$('#study').onclick=async ()=>studyPanel(await api(endpoint+'/study'));
if(location.hash==='#study') $('#study').click();
