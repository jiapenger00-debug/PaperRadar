'use strict';
const params=new URLSearchParams(location.search);
const tab=params.get('tab')||'desk';
const chosen=new Set();
let start=0, rows=[], lastRequest=0, stop=false, busy=false, watching=false;
const options=()=>({mode:$('#mode').value,q:$('#keyword').value.trim(),folder:$('#folder').value});
const selected=()=>{
  if(!chosen.size)throw Error('请先勾选文献');
  return [...chosen];
};
async function upload(url,file,fields={}){
  const body=new FormData();
  body.append('file',file);
  for(const [k,v] of Object.entries(fields))body.append(k,v);
  const res=await fetch('/api/'+url,{method:'POST',headers:{'X-Radar':'1'},body});
  const data=await res.json();
  if(!res.ok)throw Error(data.error||'文件导入失败');
  return data;
}
function counts(){
  $('#all').checked=!!rows.length&&rows.every(p=>chosen.has(p.id));
  $('#enqueue').textContent=`下载所选${chosen.size?' · '+chosen.size:''}`;
}
async function loadDesk(reset=false){
  if(reset){start=0;chosen.clear()}
  const seq=++lastRequest, filters=options();
  if(seq===1 && /^\d+$/.test(params.get('folder')))filters.folder=params.get('folder');
  const data=await api('desk?'+new URLSearchParams({...filters,start}));
  if(seq!==lastRequest)return;
  rows=data.items;
  $('#folder').innerHTML='<option value="">全部分类</option>'+data.folders.map(f=>`<option value="${f.id}">${h(f.name)}</option>`).join('');
  $('#folder').value=filters.folder;
  $('#count').textContent=`共 ${data.total} 篇`;
  $('#list').innerHTML=rows.map(p=>`<article data-id="${p.id}">
    <input type="checkbox" aria-label="选择 ${h(p.title)}" ${chosen.has(p.id)?'checked':''}>
    <div><strong>${h(p.title)}</strong>
    <small>${h([p.date,p.authors,...p.topics,...data.folders.filter(f=>p.folders.includes(f.id)).map(f=>f.name)].filter(Boolean).join(' · '))}</small>
    ${p.file_path?`<small>${p.offline?'离线 · ':''}${h(p.file_path)}</small>`:''}
    <div class="bar">
    ${p.filename?`<a href="/reader/${p.id}" target="_blank">阅读 PDF</a><button data-act="reveal">定位文件</button>
      ${p.update_pdf?`<button data-act="upgrade">${p.pdf_version?'v'+p.pdf_version:'版本未知'} → v${h(p.version)}</button>`:''}
`:
      p.offline?'<button data-act="link">重新关联</button><button data-act="detach">解除离线关联</button>':p.arxiv||p.pdf?'<button data-act="download">下载 PDF</button>':''}
      <a href="/write/${p.id}" target="_blank">笔记</a>
      <button data-act="star">${p.saved?'★ 已收藏':'☆ 收藏'}</button>
      <button data-act="track">${data.follow.includes(p.id)?'已关注':'关注更新'}</button>
      <details class="rowMore"><summary>更多操作</summary><div class="bar">
        <button data-act="enrich">联网补全书目</button><button data-act="summary">AI 一句话</button>
        ${p.filename?'<button data-act="trash">移入回收站</button>':''}
      </div></details>
    </div><p></p></div></article>`).join('')||'<div class="box">没有匹配的论文。试试「全部检索结果」，或导入本机 PDF。</div>';
  $('#more').innerHTML=`<button id="prev" ${!start?'disabled':''}>上一页</button>第 ${1+start/50} 页<button id="next" ${start+50>=data.total?'disabled':''}>下一页</button>`;
  $('#prev').onclick=()=>{start-=50;loadDesk()};
  $('#next').onclick=()=>{start+=50;loadDesk()};
  counts();
}
async function batch(ids,fn){
  if(busy)throw Error('请等待当前队列结束');
  busy=true;stop=false;
  const box=$('#queue');
  box.hidden=false;
  box.innerHTML='<button id="halt">停止后续任务</button> <b></b><pre></pre>';
  $('#halt').onclick=()=>stop=true;
  const failed=[];
  let done=0;
  try{
    for(const id of ids){
      if(stop){failed.push(id);continue}
      $('#queue b').textContent=`正在处理 ${done+1} / ${ids.length}`;
      try{
        const r=await fn(id);
        if(r?.status)$('#queue pre').textContent+=`${id.name||id} · ${r.status}\n`;
      }catch(e){
        failed.push(id);$('#queue pre').textContent+=`${id.name||id} · ${e.message}\n`;
      }
      done++;
    }
  }finally{
    busy=false;
    $('#queue b').textContent=`成功 ${ids.length-failed.length} · 未完成 ${failed.length}`;
    $('#halt').textContent=failed.length?'重试未完成':'关闭';
    $('#halt').onclick=()=>failed.length?batch(failed,fn):box.hidden=true;
    await loadDesk();
  }
}
function bring(link=0){
  show(link?'重新关联原文':'本地导入',`<div id="drop">将 PDF 拖到这里，或选择文件。原件不移动，每份最多 128 MB。<input type="file" id="pdf" accept=".pdf" ${link?'':'multiple'}></div>
  ${link?'':`<label>选择整个文件夹<input type="file" id="directory" webkitdirectory multiple></label>
    <button id="watch">${watching?'停止监听':'选择收件箱并监听'}</button><small>仅本页打开时，每分钟读取所选目录顶层新增的 PDF。批量按识别结果入库，单份先核对。</small>`}
  <div id="inspect"></div>`);
  const process=async files=>{
    files=[...files].filter(f=>/\.pdf$/i.test(f.name));
    if(!files.length||link&&files.length!==1)throw Error('请选择合适数量的 PDF');
    if(files.length>1){
      if(!confirm(`按识别结果导入 ${files.length} 份 PDF？`))return;
      panel.close();return batch(files,f=>upload('desk/import',f));
    }
    const f=files[0], info=await upload('desk/import',f,{stage:'preview'});
    $('#inspect').innerHTML=Object.entries({title:'标题',authors:'作者',arxiv:'arXiv 编号（不含版本）',doi:'DOI'}).map(([k,label])=>`<label>${label}<input id="${k}" value="${h(info[k])}"></label>`).join('')+
      '<button id="accept" class="primary">确认并复制到文库</button>';
    $('#accept').onclick=async()=>{
      const data=await upload('desk/import',f,{link,title:$('#title').value,authors:$('#authors').value,arxiv:$('#arxiv').value,doi:$('#doi').value});
      panel.close();notice(data.status);$('#mode').value='download';$('#folder').value=$('#keyword').value='';await loadDesk(true);
    };
  };
  $('#pdf').onchange=e=>process(e.target.files);
  $('#drop').ondragover=e=>e.preventDefault();
  $('#drop').ondrop=e=>{e.preventDefault();process(e.dataTransfer.files)};
  if(link)return;
  $('#directory').onchange=e=>process(e.target.files);
  $('#watch').onclick=async()=>{
    if(watching){clearInterval(watching);watching=false;panel.close();return}
    if(!window.showDirectoryPicker)throw Error('请使用 Edge 或 Chrome 选择收件箱');
    const dir=await window.showDirectoryPicker();
    const seen=new Set();
    async function scan(initial){
      if(busy)return;
      const files=[];
      for await(const e of dir.values()){
        if(e.kind!=='file'||!e.name.toLowerCase().endsWith('.pdf'))continue;
        const f=await e.getFile(),key=f.name+':'+f.lastModified;
        if(!seen.has(key)&&!initial)files.push(f);
        seen.add(key);
      }
      if(files.length)await batch(files,f=>upload('desk/import',f));
    }
    await scan(true);watching=setInterval(()=>scan(false),60000);
    panel.close();notice('正在监听新增文件 · '+dir.name);
  };
}
$('#bring').onclick=()=>bring();
$('#config').onclick=async()=>{
  const c=await api('desk/filing');
  show('新文件归档规则',`<label>命名模板<input id="pattern" maxlength="90" value="${h(c.name)}"></label>
    <small>{year} 年份 · {org} 机构 · {author} 首位作者 · {title} 短标题 · {topic} 主题 · {id} 唯一编号（自动补上）</small>
    <select id="tree"><option value="">直接存入下载目录</option><option value="year">年份</option><option value="topic">主题</option><option value="topic/year">主题 / 年份</option><option value="year/topic">年份 / 主题</option><option value="org/year">机构 / 年份</option></select>
    <button id="saveConfig" class="primary">保存规则</button>`);
  $('#tree').value=c.tree;
  $('#saveConfig').onclick=async()=>{
    await api('desk/filing',{tree:$('#tree').value,name:$('#pattern').value});
    panel.close();notice('已保存，已有文件保持原位');
  };
};
$('#bin').onclick=async()=>{
  const files=await api('desk/history');
  show('回收站与历史版本','<small>文件保留在原目录。切换后当前版本转入历史，高亮页码可能变化。</small>'+(files.map(f=>`<div>${f.trash?'回收站':'历史'} · ${h(f.filename)} <button data-restore="${f.id}">${f.offline?"解除离线关联":"恢复"}</button></div>`).join('')||'暂无记录'));
  panel.querySelectorAll('[data-restore]').forEach(b=>b.onclick=async()=>{
    const file=files.find(f=>f.id===Number(b.dataset.restore));
    if(file.offline){
      if(!confirm('将忘记这条离线历史记录，磁盘原件保持不变。继续？'))return;
      await api('desk/detach/'+file.paper,{history:file.id});
    }else await api('desk/history/'+file.id,{});
    panel.close();await loadDesk();
  });
};
$('#list').onchange=e=>{
  const id=Number(e.target.closest('article').dataset.id);
  e.target.checked?chosen.add(id):chosen.delete(id);counts();
};
$('#list').addEventListener('click',e=>{
  const el=e.target.closest('a[href^="/reader/"],[data-act="star"],[data-act="download"]');
  if(el && $('#keyword').value.trim() && el.textContent!=='★ 已收藏')
    api('interests',{action:'search_paper',pid:Number(el.closest('article').dataset.id)}).catch(()=>{});
});
$('#list').onclick=async e=>{
  const b=e.target.closest('button');
  if(!b)return;
  const article=b.closest('article'),id=Number(article.dataset.id),p=rows.find(x=>x.id===id);
  const url='papers/'+id;
  b.disabled=true;
  try{
    switch(b.dataset.act){
      case 'link':return bring(id);
      case 'detach':
        if(!confirm('仅忘记离线路径，笔记和原文件不变。磁盘恢复后需手动导入，是否继续？'))return;
        await api('desk/detach/'+id,{});break;
      case 'download':case 'upgrade':await api(url+'/download',{upgrade:b.dataset.act==='upgrade'});break;
      case 'reveal':return await api('desk/reveal/'+id,{});
      case 'trash':if(!confirm('移入文库回收站？文件保留在磁盘。'))return;await api(url+'/remove-file',{});break;
      case 'star':await api(url,{saved:!p.saved});break;
      case 'summary':{
        const r=await api('paper-summaries',{ids:[id]});
        article.querySelector('p').textContent=r.items[id]||(r.configured?'请先补全摘要或稍后重试':'请先配置模型');return;
      }
      case 'track':
        if(b.textContent==='已关注'){location.href='/desk?tab=tracking';return}
        await api('desk/tracking',{id});b.textContent='已关注';notice('已关注，可在「关注更新」查看');return;
      case 'enrich':if(!confirm('使用文献编号或标题查询 arXiv / OpenAlex，仅补全唯一匹配结果？'))return;await api('desk/enrich/'+id,{});break;
    }
    await loadDesk();
  }finally{b.disabled=false}
};
$('#all').onchange=e=>{for(const input of document.querySelectorAll('#list input'))if(input.checked!==e.target.checked)input.click()};
$('#enqueue').onclick=async()=>batch(selected(),id=>api('papers/'+id+'/download',{}));
$('#assign').onclick=async()=>{
  const ids=selected(),name=prompt('已有或新分类，使用 / 划分层级');
  if(!name)return;
  await api('desk/assign',{ids,name});await loadDesk();notice('已加入 '+name);
};
$('#searchDesk').onsubmit=e=>{e.preventDefault();loadDesk(true)};
$('#mode').onchange=$('#folder').onchange=()=>loadDesk(true);
async function rules(){
  const saved=await api('desk/rules');
  $('#savedRules').innerHTML=saved.map((r,i)=>`<button data-select="${i}">${h(r.name)}</button><button aria-label="移除智能文件夹" data-remove="${i}">×</button>`).join('');
  $('#savedRules').onclick=async e=>{
    const b=e.target;
    if(b.dataset.remove!=null){
      await api('desk/rules',{remove:saved[b.dataset.remove].name});return rules();
    }
    const r=saved[b.dataset.select];if(!r)return;
    $('#keyword').value=r.q;$('#mode').value=r.mode;$('#folder').value=r.folder;
    await loadDesk(true);
  };
}

$('#saveRule').onclick=async()=>{
  const name=prompt('为当前搜索和筛选命名，同名会更新规则');
  if(name){await api('desk/rules',{name,...options()});await rules()}
};
for(const a of document.querySelectorAll('#routes a'))if((new URL(a.href).searchParams.get('tab')||'desk')===tab)a.setAttribute('aria-current','page');
$('#desk').hidden=tab!=='desk';
if(tab==='desk'){
  $('#keyword').value=params.get('q')||'';
  if($('#keyword').value)$('#mode').value='all';
  else if([...$('#mode').options].some(o=>o.value===params.get('mode')))$('#mode').value=params.get('mode');
  loadDesk();rules();
}


$('#evidence').addEventListener('click',e=>{
  const hit=e.target.closest('a[href^="/reader/"]');
  if(hit)api('interests',{action:'search_paper',pid:Number(hit.pathname.split('/')[2])}).catch(()=>{});
});
function cite(s){
  return typeof s.page==='number'?`<a href="/reader/${s.id}#page=${s.page}" target="_blank">第 ${s.page} 页 ↗</a>`:`<a href="/write/${s.id}" target="_blank">笔记 ↗</a>`;
}
let questionSequence=0;
async function askLibrary(confirm){
  const seq=++questionSequence;
  const q=$('#ask').value,box=$('#evidence');
  box.textContent=confirm?'正在根据证据回答…':'正在更新索引并检索…';
  try{
    const {hits,answer,stamp,warnings,total}=await api('desk/knowledge',{q,confirm,notes:$('#personal').checked,saved:$('#starred').checked});
    if(seq!==questionSequence)return;
    const count=Object.keys(hits).length;
    box.innerHTML=`<p>索引 ${total} 份 PDF · ${count?'相关片段 '+count+' 条':'无匹配，试试原文关键词'}</p>`+
      warnings.map(w=>`<small>${h(w)}</small>`).join('<br>')+
      (answer?`<div class="box"><h2>${h(answer.model)} · 回答</h2>`+Object.entries(answer.result).map(([key,v])=>
        `<h3>${h(key)}</h3><p>${h(v.text)}</p><blockquote>${h(v.quote)}<br>${h(v.source)} · ${h(hits[v.source].title)} ${cite(hits[v.source])}</blockquote>`).join('')+'</div>':
        count?`<div class="box"><button id="send" class="primary">用以下证据回答</button> 仅在点击后向已配置的模型发送问题、术语表、以下标题和片段（含勾选的笔记）。</div>`:'')+
      Object.entries(hits).map(([key,s])=>`<article><div><strong>${key} · ${h(s.title)}</strong> ${cite(s)}<p>${h(s.text)}</p>
        <button data-translate="${key}">发送此段给模型翻译</button><p></p></div></article>`).join('');
    if($('#send'))$('#send').onclick=()=>askLibrary(stamp);
    box.querySelectorAll('[data-translate]').forEach(b=>b.onclick=async()=>{
      const s=hits[b.dataset.translate];
      b.disabled=true;
      try{b.nextElementSibling.textContent=(await api('papers/'+s.id+'/translation',{passage:s.text})).summary}
      finally{b.disabled=false}
    });
  }catch(e){if(seq===questionSequence)box.textContent=e.message}
}
if(tab==='fulltext'){
  $('#fulltext').hidden=false;
  $('#ask').value=params.get('q')||'';
  $('#question').onsubmit=e=>{e.preventDefault();askLibrary()};
  if($('#ask').value)askLibrary();
  $('#ask').focus();
}

function saveBlob(name,blob){
  const a=document.createElement('a');
  a.href=URL.createObjectURL(blob);a.download=name;a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),60000);
}
async function showTopics(data){
  $('#topicList').innerHTML=data.items.map((t,i)=>`<button data-idx="${i}">${h(t.name)}</button>`).join('');
  $('#topicList').onclick=e=>{
    const t=data.items[e.target.dataset.idx];
    if(t)brief(t);
  };
}
async function brief(t){
  $('#topicName').value=t.name;$('#aliases').value=t.q;
  const box=$('#report');
  box.textContent='正在整理文库…';
  const r=await api('desk/brief',{name:t.name});
  if($('#topicName').value!==t.name)return;
  box.innerHTML=`<div class="bar"><button id="saveMD">导出 Markdown</button>
    <button id="publish" ${r.target?'':'disabled'}>发布到飞书</button>
    <small>${h(r.target?.label||'请先在每日论文学习设置发布位置')}</small>
    <button id="removeTopic">移除专题</button></div><div class="md box"></div>`;
  render($('#report .md'),r.text);
  $('#saveMD').onclick=()=>saveBlob(t.name+'.md',new Blob([r.text],{type:'text/markdown'}));
  $('#removeTopic').onclick=async()=>{
    if(confirm('仅移除专题，保留论文和笔记？')){
      await showTopics(await api('desk/topics',{name:t.name,remove:true}));box.replaceChildren();
    }
  };
  $('#publish').onclick=async e=>{
    if(!confirm(`将完整预览（含笔记公开摘录）新建为飞书文档？\n${r.target.label}`))return;
    const b=e.currentTarget;
    b.disabled=true;
    try{
      const result=await api('desk/publish',{name:t.name,stamp:r.stamp});
      b.outerHTML=`<a href="${h(result.url)}" target="_blank">查看云文档 ↗</a>`;
    }finally{b.disabled=false}
  };
  box.dispatchEvent(new CustomEvent('briefready',{detail:r.ids}));
}
if(tab==='topics'){
  $('#topics').hidden=false;
  api('desk/topics').then(showTopics);
  $('#createTopic').onsubmit=async e=>{
    e.preventDefault();
    const t={name:$('#topicName').value.trim(),q:$('#aliases').value.trim()};
    await showTopics(await api('desk/topics',t));await brief(t);
  };
}
async function feed(){
  const rows=await api('desk/tracking');
  $('#changes').innerHTML=Object.entries(rows).map(([id,r])=>`<article><div>
    <strong>${h(r.title)}</strong><small>${h(r.state.venue)} ${r.state.version?'v'+h(r.state.version):''}</small>
    ${Object.entries(r.state.resources).map(([u,label])=>`<a href="${h(u)}" target="_blank">${h(label)} ↗ </a>`).join(' ')}
    <div class="bar"><button data-check="${id}">联网检查</button><button data-unfollow="${id}">取消关注</button></div>
    ${r.events.map(x=>`<p>${h(x.time)} · ${h(x.text)}</p>`).join('')||'暂无新变化'}</div></article>`).join('')||'<div class="box">还没有关注的论文。</div>';
}
if(tab==='tracking'){
  $('#tracking').hidden=false;
  feed();
  $('#changes').onclick=async e=>{
    const b=e.target.closest('button');if(!b)return;
    if(b.dataset.check){
      if(!confirm('使用文献编号或标题检查 arXiv、Hugging Face 和 OpenAlex？'))return;
      b.disabled=true;
      try{
        const r=await api('desk/check/'+b.dataset.check,{});
        notice(r.errors.length?'以下来源不可用或未收录 · '+r.errors.join('、'):'检查完成');
      }finally{b.disabled=false}
    }else if(confirm('取消关注并清除此条动态？'))await api('desk/tracking',{id:Number(b.dataset.unfollow),remove:true});
    await feed();
  };
}

async function exportPapers(ids,kind){
  if(kind==='zip'){
    if(!confirm('导出已有 PDF、书目及完整笔记（包含私密部分和高亮），仅供个人使用。继续？'))return;
    const r=await fetch('/api/desk/export',{method:'POST',headers:{'X-Radar':'1','Content-Type':'application/json'},body:JSON.stringify({ids,kind})});
    if(!r.ok)throw Error((await r.json()).error);
    saveBlob('PaperRadar.zip',await r.blob());
  }else{
    const {text}=await api('desk/export',{ids,kind});
    if(kind==='txt'){
      try{await navigator.clipboard.writeText(text);notice('引用已复制')}
      catch{show('复制引用',`<textarea rows="10" readonly>${h(text)}</textarea>`)}
    }else saveBlob('PaperRadar.'+kind,new Blob([text],{type:'text/plain;charset=utf-8'}));
  }
}
$('#exchange').onclick=()=>{
  show('书目互通',`<label>导入 UTF-8 的 BibTeX / RIS（最多 2000 篇）<input type="file" accept=".ris,.bib" id="citations"></label>
    <button id="zotero">从本机 Zotero 读取书目</button>
    <small>在 Zotero 高级设置中允许本机应用通信。读取前 2000 条顶层记录，只导入书目信息。反向导入可使用下方文件。</small>
    <strong>已选 ${chosen.size} 篇</strong>
    <div class="bar"><button data-format="txt">复制引用</button><button data-format="bib">BibTeX</button><button data-format="ris">RIS</button><button data-format="zip">打包原文与笔记</button></div>`);
  async function finish(data){
    panel.close();notice('已归入「导入书目」 · '+data.count+' 篇');
    $('#mode').value='library';$('#folder').value=$('#keyword').value='';
    await loadDesk(true);
    $('#folder').value=[...$('#folder').options].find(o=>o.text==='导入书目')?.value||'';
    await loadDesk(true);
  }
  $('#citations').onchange=async e=>finish(await upload('desk/bibliography',e.target.files[0]));
  $('#zotero').onclick=async()=>finish(await api('desk/zotero',{}));
  panel.querySelectorAll('[data-format]').forEach(b=>b.onclick=async()=>exportPapers(selected(),b.dataset.format));
};
$('#report').addEventListener('briefready',e=>{
  const b=document.createElement('button');
  b.textContent='打包专题文献';b.disabled=!e.detail.length;
  b.onclick=()=>exportPapers(e.detail,'zip');
  $('#report .bar').append(b);
});
