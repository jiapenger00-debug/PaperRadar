'use strict';
const storage = 'paperRadar.compare';
const ids = new URLSearchParams(location.search).get('ids') ?? radarStorage.get(storage) ?? '';
let chosen = [...new Set(ids.split(',').map(Number).filter(n=>Number.isInteger(n)&&n>0))].slice(0,5);
let compareData, revision=0;
async function compare() {
  if($('#answer').dataset.ids!==chosen.join(',')) $('#answer').replaceChildren();
  const token=++revision;
  const root=$('#comparison');
  $('#count').textContent=`${chosen.length} / 5 篇 · 精读结果会自动出现在对比表中`;
  $('#download').disabled=chosen.length===0;
  radarStorage.set(storage,chosen.join(','));
  history.replaceState(null,'','/lab?ids='+chosen.join(','));
  if(!chosen.length) {
    root.innerHTML='<p class="muted">添加两篇以上论文，横向查看方法、训练策略和实验结果。留空搜索可从我的文库选择。</p>';
    return;
  }
  const data=await api('compare',{ids:chosen});
  if (token!==revision)return;
  compareData=data;
  root.innerHTML=`<table><thead><tr><th>对比项</th>${data.items.map(p=>`<th>
    <div class="line"><a href="/write/${p.id}#study" target="_blank" rel="noopener">${p.model?h(p.model):'AI 精读 ↗'}</a>
    <button data-remove="${p.id}" aria-label="移除论文">✕</button></div>
    <a class="paperTitle" href="${p.pdf?'/reader/'+p.id:h(p.url)}" target="_blank" rel="noopener">${h(p.title)}</a></th>`).join('')}</tr></thead>
    <tbody>${data.labels.map(k=>`<tr><th>${h(k)}</th>${data.items.map(p=>
        `<td>${data.sections.includes(k)?'':h(p.fields[k]||'—')}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
  root.querySelectorAll('tbody tr').forEach((tr,i)=>{
    const k=data.labels[i];
    if(data.sections.includes(k)) tr.querySelectorAll('td').forEach((td,j)=>render(td,data.items[j].fields[k]));
  });
}
$('#comparison').onclick=e=>{
  const btn=e.target.closest('[data-remove]');
  if(btn) { chosen=chosen.filter(i=>i!==+btn.dataset.remove); compare(); }
};
$('#find').onsubmit=async e=>{
  e.preventDefault();
  if(chosen.length>=5) return notice('最多选择 5 篇，请先移除一篇');
  const q=$('#term').value.trim();
  const result=await api('papers?view='+(q?'discover':'library')+'&q='+encodeURIComponent(q));
  show('从文库选择',result.items.filter(p=>!chosen.includes(p.id)).map(p=>
    `<button class="entry" data-add="${p.id}">${h(p.title)}\n<small>${h(p.date)} · ${h(p.orgs.join('、'))} ${p.filename?' · PDF':''}</small></button>`
  ).join('') || '没有更多匹配项，请换个关键词');
  $('#panel section').onclick=e=>{
    const btn=e.target.closest('[data-add]');
    if(!btn)return;
    panel.close(); chosen.push(+btn.dataset.add);
    $('#term').value=''; compare();
  };
};
$('#download').onclick=()=>{
  const {items,labels}=compareData;
  const cell=s=>s.replaceAll('|','\\|').replaceAll('\n',' ').replaceAll('](/reader/',']('+location.origin+'/reader/');
  const rows=[['对比项',...items.map(p=>p.title)],['---',...items.map(()=>'---')],
    ...labels.map(k=>[k,...items.map(p=>p.fields[k]||'—')])];
  const text=rows.map(row=>'| '+row.map(cell).join(' | ')+' |').join('\n');
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([text],{type:'text/markdown'}));
  link.download='PaperRadar-compare.md';link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),5000);
};
document.addEventListener('visibilitychange',()=>{if(!document.hidden)compare();});
compare();

let requestId=0;
$('#askForm').oninput=()=>{requestId++; $('#answer').replaceChildren();};
$('#askForm').onsubmit=e=>{e.preventDefault(); searchPassages();};
function citation(hit) {
  const page=hit.page.replace('note-','');
  const label=hit.page==='abstract'?'摘要':hit.page==='note'?'笔记':
    (hit.page.startsWith('note-')?'高亮与批注 · ':'')+'第 '+page+' 页';
  const url=/^\d+$/.test(page)?'/reader/'+hit.id+'#page='+page:'/write/'+hit.id;
  return `<a href="${url}" target="_blank" rel="noopener">${h(hit.title)} · ${label} ↗</a>`;
}
async function searchPassages(confirm) {
  if(!chosen.length) return notice('请先添加论文');
  const box=$('#answer'), token=++requestId, ids=chosen.join(',');
  box.dataset.ids=ids;
  box.innerHTML=confirm?'正在核验模型引用…':'正在本机检索文字…';
  try {
    const {hits,warnings,stamp,answer}=await api('ask',{ids:chosen,question:$('#question').value,personal:$('#personal').checked,confirm});
    if(token!==requestId || ids!==chosen.join(','))return;
    const rows=Object.entries(hits);
    let html=warnings.map(w=>`<p class="muted">${h(w)}</p>`).join('');
    if(answer) {
      html+=`<h2>${h(answer.model)} · AI 回答</h2>` + Object.entries(answer.result).map(([key,item])=>
        `<p><strong>${h(key)}</strong>　${h(item.text)}</p>
        <blockquote>${h(item.quote)}<br>${citation(hits[item.source])}</blockquote>`).join('');
    }
    if(rows.length) {
      html+=rows.map(([id,hit])=>`<details><summary>${id} · ${h(hit.title)} · ${h(hit.page)}</summary>
        <p>${h(hit.text)}</p>${citation(hit)}</details>`).join('');
      if(!answer) html+=`<p class="muted">仅把问题、术语表及上列标题和片段发送到翻译设置中的模型（含已启用的兜底）。</p>
        <button id="sendQuestion">用这 ${rows.length} 段证据生成回答</button>`;
    } else html+='<p>没有匹配段落。请尝试原文关键词，或勾选包含笔记。</p>';
    box.innerHTML=html;
    if($('#sendQuestion'))$('#sendQuestion').onclick=()=>searchPassages(stamp);
  } catch(error) { if(token===requestId)box.textContent=error.message; }
}
