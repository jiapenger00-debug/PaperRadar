'use strict';
const kinds={all:'全部',paper:'论文',code:'代码仓',page:'发布与项目页'};
const providers=[...document.querySelectorAll('[name=provider]')];
const names=Object.fromEntries(providers.map(n=>[n.value,n.nextSibling.textContent.trim()]));
const ideas=[['OpenVLA','从一篇论文找训练代码和项目主页'],['灵巧操作','具身智能 · 检索中英文术语'],['KV 缓存','推理优化 · 查看相关论文和实现']];
const saved=new Map();
let filter='all',items=[],limit=12,run=0,token='',pending=false;
function renderResults(){
  $('#kinds').innerHTML=Object.entries(kinds).map(([id,label])=>{
    const count=id==='all'?items.length:items.filter(p=>p.type===id).length;
    return `<button data-kind="${id}" aria-pressed="${id===filter}">${label} ${count}</button>`;
  }).join('');
  const results=items.filter(p=>filter==='all'||p.type===filter);
  $('#hits').innerHTML=results.slice(0,limit).map(p=>{
    const info=[p.date,p.venue,p.authors,p.stars!=null?'★ '+p.stars.toLocaleString():'',p.cites!=null?'引用 '+p.cites:''];
    const pid=saved.get(p.key)||p.pid;
    const links=p.links.slice(0,8).map(x=>`<a target="_blank" rel="noopener noreferrer" href="${h(x.url)}">${h(x.label)} ↗</a>`);
    let domain='';
    try{domain=new URL(p.links[0].url).hostname;}catch{}
    return `<article ${p.type==='paper'?`data-search-paper="${p.key}"`:''}><div class="meta"><b>${h(p.kind)}</b> ${h(p.via.map(k=>names[k]).join(' · '))} <span>${h(domain)}</span></div>
      <h2><a href="${h(p.links[0].url)}" target="_blank" rel="noopener noreferrer">${h(p.title)}</a></h2>
      <div class="meta">${h(info.filter(Boolean).join(' · '))}</div>
      ${p.summary?'<p>'+h(p.summary)+'</p>':''}
      <div class="out">${links.join('')}
      ${pid||p.local?`<a target="_blank" rel="noopener" href="/?paper=${pid||p.local}">文库详情 ↗</a>`:''}
      ${pid?'已收藏':`<button data-save="${p.key}">＋ 加入文库</button>`}</div></article>`;
  }).join('');
  $('#more').hidden=limit>=results.length;
  if(!pending&&!results.length)$('#hits').innerHTML='<p class="muted">此类暂无结果，可切换分类、调整关键词或检查来源状态。</p>';
}
function finish(){
  pending=false;
  $('#halt').hidden=true;
  providers.forEach(el=>el.disabled=false);
  $('#expand').disabled=false;
}
function stop(){
  run++;
  if(pending&&token)api('explore/'+token+'/stop',{}).catch(()=>{});
  finish();
}
async function lookup(){
  const q=$('#term').value.trim();
  const sources=providers.filter(el=>el.checked).map(el=>el.value);
  if(!q||!sources.length)return notice('请输入关键词并选择来源');
  stop();
  const id=run;
  token='';
  filter='all';limit=12;items=[];pending=true;saved.clear();
  $('#halt').hidden=false;
  $('#expand').disabled=true;
  $('#expansion').textContent='';
  for(const el of providers){
    el.disabled=true;
    const status=$('#src-'+el.value);
    status.textContent=el.checked?'检索中':'未选择';
    status.className='';
  }
  $('#message').textContent='正在检索…';
  renderResults();
  let version=-1;
  try{
    const start=await api('explore',{q,sources,expand:$('#expand').checked});
    if(id!==run)return;
    token=start.token;
    $('#expansion').textContent='检索词 · '+start.term;
    while(id===run){
      const data=await api(`explore/${token}?version=${version}`);
      if(id!==run)return;
      version=data.version;
      for(const [k,n] of Object.entries(data.status)){
        const status=$('#src-'+k);
        status.className=typeof n==='string'?'problem':'';
        status.textContent=n===null?'检索中':typeof n==='number'?n+' 条':n;
      }
      if(data.items)items=data.items;
      if(data.done)finish();
      const failed=Object.values(data.status).filter(n=>typeof n==='string').length;
      $('#message').textContent=(data.done?'检索完成':`已有 ${version} / ${sources.length} 个来源响应`)
        +' · 合并后 '+items.length+' 条'+(failed?' · '+failed+' 个来源暂不可用':'');
      if(data.items||data.done)renderResults();
      if(data.done)break;
      await new Promise(r=>setTimeout(r,650));
    }
  }catch(e){
    if(id!==run)return;
    finish();
    $('#message').textContent=e.message;
  }
}
$('#lookup').onsubmit=e=>{e.preventDefault();lookup();};
$('#halt').onclick=()=>{
  stop();
  for(const s of document.querySelectorAll('aside small'))if(s.textContent==='检索中')s.textContent='已停止';
  $('#message').textContent='已停止等待，保留 '+items.length+' 条结果';
  renderResults();
};
$('#kinds').onclick=e=>{
  const el=e.target.closest('[data-kind]');
  if(el){filter=el.dataset.kind;limit=12;renderResults();}
};
$('#hits').onclick=async e=>{
  const idea=e.target.closest('[data-idea]');
  if(idea){$('#term').value=idea.dataset.idea;return lookup();}
  const chosen=e.target.closest('a')?.closest('[data-search-paper]');
  if(chosen&&token)api('explore/'+token+'/select',{key:chosen.dataset.searchPaper}).catch(()=>{});
  const button=e.target.closest('[data-save]');
  if(!button)return;
  const key=button.dataset.save, id=run;
  button.disabled=true;
  try{
    const result=await api('explore/'+token+'/save',{key});
    if(run!==id)return;
    saved.set(key,result.pid);
    renderResults();
    notice('已加入「我的文库」并收藏');
  }finally{button.disabled=false;}
};
$('#more').onclick=()=>{limit+=12;renderResults();};
renderResults();
$('#hits').innerHTML=ideas.map(([q,hint])=>`<button class="idea" data-idea="${q}"><span><strong>${q}</strong>
  <small>${hint}</small></span><svg aria-hidden="true"><use href="/static/icons.svg#ArrowUpRight"/></svg></button>`).join('');
if(location.hash){
  $('#term').value=decodeURIComponent(location.hash.slice(1)).slice(0,300);
  history.replaceState(null,'',location.pathname);
  try {
    const model=sessionStorage.getItem('researchLookup');
    sessionStorage.removeItem('researchLookup');
    if(model && model===$('#term').value)lookup();
  } catch {}
}
$('#term').focus();
