'use strict';
const labels = {queued:'等待中', reading:'精读中', draft:'待审核', publishing:'发布中',
  published:'已发布', partial:'需要核对', failed:'精读失败'};
const busy = job => ['queued','reading','publishing'].includes(job.status);
let state, target=null, dirty=false, poll, selected=[], choices=[], revision=0;
const current = () => state.jobs.filter(j=>j.day===state.today);

function planValue() {
  return {enabled:$('#enabled').checked, time:$('#time').value, count:+$('#count').value,
    mode:$('#mode').value, target};
}
function planControls() {
  $('#savePlan').disabled=!dirty;
  $('#savePlan').textContent=dirty?'保存计划':'计划已保存';
  $('#target').textContent=target?.label || (state.ready?'尚未选择，仍可在本机生成草稿':'尚未连接飞书，可以只生成本地草稿');
  $('#choose').textContent=!state.ready?'连接飞书':target?'更换位置':'选择位置';
  $('#naming').textContent=+$('#count').value===1?'文档名用当天日期，如 '+state.today:'多篇按日期编号，如 '+state.today+' · 01';
  $('#model').textContent=state.model;
  $('#modelHint').textContent=(state.fallback?'DeepSeek 兜底 · ':'')+'沿用主页翻译设置和术语表';
  $('#scheduleHint').textContent='需保持本机服务运行。错过时间后，当天打开服务会补跑一次。'+
    ($('#mode').value==='auto'?'证据不足或同名冲突会转为人工审核。':'');
  updateSelection();
}
function loadPlan() {
  const c=state.config;
  target=c.target;
  $('#enabled').checked=c.enabled;
  $('#time').value=c.time;
  $('#count').value=c.count;
  $('#mode').value=c.mode;
  dirty=false;
  planControls();
}
$('#plan').oninput=()=>{dirty=true;planControls();};

function updateSelection() {
  $('#chosen').textContent=dirty?'请先保存计划':'已选 '+selected.length+' / '+state.config.count+' 篇';
  $('#run').disabled=dirty||!selected.length||current().length>0;
  document.querySelectorAll('[data-pick]').forEach(b=>b.checked=selected.includes(+b.dataset.pick));
}

async function fetchChoices() {
  const id=++revision;
  $('#choices').textContent='正在按推荐分数筛选…';
  selected=[];
  updateSelection();
  const result=await api('daily/candidates');
  if(id!==revision)return;
  choices=result.items;
  selected=choices.slice(0,state.config.count).map(p=>p.id);
  $('#choices').innerHTML=choices.map(p=>`<div class="option">
    <input type="checkbox" aria-label="选择 ${h(p.title)}" data-pick="${p.id}">
    <div><strong>${h(p.title)}</strong>
      <small>${h([p.date,...p.orgs.slice(0,2)].join(' · '))} · <a target="_blank" rel="noopener" href="${h(p.url)}">原文 ↗</a></small>
      <small>${h(p.pick.reasons.slice(0,3).join('　'))}</small>
    </div><span class="score" title="推荐分">${h(p.pick.score??'—')}</span></div>`).join('') ||
    '<p class="muted">暂无符合条件的未读论文。可以先回到文库同步。</p>';
  updateSelection();
}
$('#choices').onclick=e=>{
  const b=e.target.closest('.option')?.querySelector('input');
  if(!b||e.target.closest('a'))return;
  const id=+b.dataset.pick, limit=state.config.count;
  if(selected.includes(id))selected=selected.filter(n=>n!==id);
  else if(limit===1)selected=[id];
  else if(selected.length<limit)selected.push(id);
  else notice('已达篇数上限，请先取消一篇');
  updateSelection();
};

function jobCard(j) {
  const id=j.paper;
  return `<article class="job"><div class="line"><small>${h(j.title)}</small>
    <span class="badge ${['failed','partial'].includes(j.status)?'bad':''}">${h(labels[j.status])}</span></div>
    <strong>${h(j.name)}</strong><small>${h(j.message)}</small>
    ${busy(j)?'<progress aria-label="正在处理"></progress>':''}
    <div class="links">
      ${j.status==='draft'?`<button class="primary" data-review="${id}">预览并发布</button>`:''}
      ${j.status==='failed'?`<button data-retry="${id}">重试生成</button>`:''}
      ${j.url?`<a href="${h(j.url)}" rel="noopener" target="_blank">打开飞书 ↗</a>`:''}
      ${!busy(j)?`<a href="/write/${id}" target="_blank" rel="noopener">编辑笔记</a>`:''}
      ${j.filename?`<a href="/reader/${id}" target="_blank" rel="noopener">阅读 PDF</a>`:''}
    </div></article>`;
}

function display() {
  const {config:c,today,jobs}=state;
  $('#day').textContent=today;
  $('#scheduleState').textContent=c.enabled?`每天 ${c.time} · ${c.count} 篇 · ${c.mode==='auto'?'自动发布':'人工审核'}`:'定时未开启';
  const previous=jobs.filter(j=>j.day!==today);
  $('#selection').hidden=!!current().length;
  $('#jobs').innerHTML=current().map(jobCard).join('');
  $('#past').hidden=!previous.length;
  $('#history').innerHTML=previous.map(jobCard).join('');
  $('#syncState').textContent=state.syncing?'文库同步中。定时任务会等同步结束再选文。':
    state.syncEnabled?'文库每天 08:00 起自动同步。定时精读使用本机文库，遇到同步会等待。':'自动同步已关闭。定时精读仅使用本机文库。';
  clearTimeout(poll);
  poll=setTimeout(()=>refresh(false),jobs.some(busy)?2500:30000);
}

let generation=0;
async function refresh(reload=true) {
  const token=++generation;
  try {
    const data=await api('daily');
    if(token!==generation)return;
    const changed=!state || state.today!==data.today || state.config.count!==data.config.count;
    state=data;
    display();
    if(!dirty)loadPlan();
    if(!current().length&&(reload||changed))await fetchChoices();
  } catch(e) {
    notice(e.message);
    clearTimeout(poll);
    poll=setTimeout(()=>refresh(true),10000);
  }
}
$('#refresh').onclick=()=>refresh();
async function action(button,fn) {
  button.disabled=true;
  try {await fn();}
  finally {button.disabled=false;}
}
$('#plan').onsubmit=async e=>{
  e.preventDefault();
  const data=planValue();
  if(data.enabled&&data.mode==='auto'&&!state.ready){promptSetup('feishu');return;}
  if(data.enabled && !confirm(`每天 ${data.time} 精读最多 ${data.count} 篇。会将全文文字和术语表发送给模型，产生 API 费用。已过时间可能立即补跑。`+
      (data.mode==='auto'?'将自动发布至 '+(data.target?.label||'未选择的目录')+'。':'仅生成本地草稿。')+'确认开启？'))return;
  await action($('#savePlan'),async()=>{
    await api('daily',data);
    dirty=false;
    await refresh();
    notice('精读计划已保存');
  });
  $('#savePlan').disabled=!dirty;
};
$('#run').onclick=e=>action(e.currentTarget,async()=>{
  if(!confirm(`确认将所选 ${selected.length} 篇论文的全文文字和术语表分批发送给 ${state.model}${state.fallback?'（DeepSeek 兜底）':''}？本次仅生成本地草稿，可能产生 API 费用。`))return;
  await api('daily/run',{ids:selected});
  await refresh(false);
});

let treeRequest=0;
async function browse(path) {
  const seq=++treeRequest;
  const dest=path.at(-1), label=path.map(t=>t.name).join(' / ');
  show('选择飞书位置',`<p>${h(label)}</p><div class="line">
    <button id="up">返回上一级</button>
    ${path.length>1?'<button class="primary" id="use">使用此位置</button>':''}</div>
    <div id="tree">正在加载…</div>`);
  $('#up').onclick=()=>path.length>1?browse(path.slice(0,-1)):picker();
  if($('#use'))$('#use').onclick=()=>{
    const {type,token,space=''}=dest;
    target={type,token,space,label};
    dirty=true;
    planControls();
    panel.close();
    notice('位置已选择，请保存计划');
  };
  const {items}=await api('feishu/targets',dest);
  if(seq!==treeRequest||!$('#tree'))return;
  $('#tree').innerHTML=items.map((t,i)=>`<button data-dir="${i}">${h(t.name)} ›</button>`).join('') || '<small>没有可见子目录</small>';
  $('#tree').querySelectorAll('[data-dir]').forEach(b=>b.onclick=()=>browse([...path,items[+b.dataset.dir]]));
}
function picker() {
  show('选择飞书位置','<button id="wiki">知识库</button><button id="folder">云空间文件夹</button>');
  $('#wiki').onclick=()=>browse([{type:'wiki',name:'知识库'}]);
  $('#folder').onclick=()=>browse([{type:'folder',name:'云空间'}]);
}
$('#choose').onclick=()=>state.ready?picker():promptSetup('feishu');
window.addEventListener('settings-updated',async()=>{
  await refresh(false);
  if(!target)target=state.config.target;
  planControls();
});

async function review(job) {
  if(dirty)return notice('请先保存精读计划');
  const location=state.config.target;
  const note=await api('papers/'+job.paper+'/cloud');
  if(note.url)return refresh(false);
  show('审核并发布',`<p class="muted">${h(location?.label || '请先在精读计划中选择并保存飞书位置')}${note.private?' · 已隐藏私密部分':''}</p>
    <label>文档名称<input id="reviewTitle" maxlength="240" value="${h(job.title)}"></label>
    <article class="md" id="reviewText"></article>
    <div class="line"><a href="/write/${job.paper}" target="_blank" rel="noopener">编辑后重新预览 ↗</a>
      <button class="primary" id="publish" ${location&&note.ready?'':'disabled'}>发布到飞书</button></div>`);
  render($('#reviewText'),note.content);
  $('#publish').onclick=e=>action(e.currentTarget,async()=>{
    const documentTitle=$('#reviewTitle').value.trim();
    if(!documentTitle)return notice('请填写文档名称');
    if(!confirm('将《'+documentTitle+'》发布到 '+location.label+'？'))return;
    try {
      await api('daily/'+job.paper+'/publish',{stamp:note.stamp,target:location,documentTitle});
      panel.close();
      notice('已发布到飞书云文档');
    } finally {await refresh(false);}
  });
}
$('.board').addEventListener('click',e=>{
  const button=e.target.closest('[data-review],[data-retry]');
  if(!button)return;
  action(button,async()=>{
    if(button.dataset.review)return review(state.jobs.find(j=>j.paper===+button.dataset.review));
    if(!confirm('重试会复用已完成章节，未完成的章节可能产生 API 费用。继续生成草稿？'))return;
    await api('daily/'+button.dataset.retry+'/retry',{});
    await refresh(false);
  });
});
refresh();
