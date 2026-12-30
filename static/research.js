'use strict';

const researchPaths = {board:'评测榜单',reviews:'前沿综述',references:'综述引用',lists:'GitHub 清单'};
const relations = {model:'本方案',family:'同系列',title:'标题匹配',team:'团队其他工作'};
let boardExpanded = false;
const tracingReviews = new Set();

function matchSummary(row) {
  const parts = Object.keys(relations).filter(k=>row.matches[k])
    .map(k=>relations[k]+' '+row.matches[k]+' 篇');
  if (!row.matches.model) parts.unshift('尚未核实本方案的原文');
  return parts.join(' · ');
}

function externalResearchLink(url,label) {
  if (!url || !/^https:\/\//i.test(url)) return '';
  return `<a href="${h(url)}" target="_blank" rel="noopener noreferrer">${h(label)}${icons('ArrowUpRight')}</a>`;
}

function researchHeading() {
  const {boards,track,reviews,path} = state.research;
  const {model,relation,seed,catalog} = state.filters;
  const board = boards[track];
  const tabs = Object.entries(researchPaths).map(([key,name]) =>
    button('researchPath','',name,`data-path="${key}" aria-pressed="${path===key}"`)).join('');
  const errors=state.info.sources.filter(s=>s.error && researchSource(s.name));
  let panel = `<div class="research-nav"><div role="group" aria-label="线索来源">${tabs}</div>
      ${button('syncResearch','RefreshCw','更新线索',`class="outline" ${state.info.progress.running?'disabled':''}`)}</div>`;
  if (errors.length) {
    panel += `<button class="research-error" data-action="settings">${icons('CircleAlert')}${errors.length} 个来源更新异常，查看同步详情</button>`;
  }
  if (path==='board' && board) {
    const expanded = boardExpanded;
    const rows = expanded ? board.rows : board.rows.slice(0,3);
    const trackOptions = Object.entries(boards).map(([k,b]) =>
      `<option value="${h(k)}" ${track===k?'selected':''}>${h(b.title)}</option>`).join('');
    const selected = board.rows.find(r=>r.model===model);
    panel+=`<section class="research-board" aria-label="模型排行">
      <div class="research-toolbar">
        <select data-field="track" aria-label="榜单赛道">${trackOptions}</select>
        <span>${h(board.metric)} · ${h(board.date)}${board.stale?' · 快照已过期，暂停加分':''}</span>
        ${externalResearchLink(board.url,'原榜单')}</div>
      <div class="board-labels" aria-hidden="true"><span>排名</span><span>方案 / 团队</span><span>${track==='twin'?'平均成功率':'得分'}</span>
        <span>关联文献</span><span>资料</span></div>
      ${rows.map(row=>`<div class="board-row" data-selected="${row.model===model}">
        <b class="board-rank">${row.rank}</b>
        <button class="board-model" data-action="chooseModel" data-model="${h(row.model)}" aria-pressed="${model===row.model}">
          <strong>${h(row.model)}</strong><span>${h(row.team||(row.maker?row.maker+' · 评测方提交':'评测方提交'))}${row.reported?' · 自报成绩':''}</span>
        </button>
        <div class="board-score" aria-label="${h(board.metric)} ${row.score}">
          <div><i style="width:${Number(row.score)}%"></i></div>
          <b>${row.score.toFixed(2)}${track==='twin'?'%':''}</b>
          ${row.sr==null?'':`<small>成功率 ${row.sr.toFixed(2)}%</small>`}
        </div>
        <button class="board-count" data-action="chooseModel" data-model="${h(row.model)}" title="${h(matchSummary(row))}" aria-label="筛选 ${h(row.model)} 关联文献">
          ${row.count?row.count+' 篇':'待核对'}${icons('ChevronRight')}</button>
        <div class="board-out">${externalResearchLink(row.url,'资料')}
        ${button('searchModel','Search','',`data-model="${h(row.model)}" aria-label="多源搜索 ${h(row.model)}" title="多源搜索 ${h(row.model)}"`)}</div>
      </div>`).join('')}
      ${board.rows.length>3?button('expandBoard','ChevronDown', expanded?'收起榜单':'查看前 '+board.rows.length+' 名',
          `aria-expanded="${expanded}" class="board-more"`):''}</section>
      <div class="research-toolbar board-filter">
        ${selected?button('chooseModel','X',selected.model,'data-model="" class="outline chosen"'):'<strong>关联文献</strong>'}
        <select data-field="relation" aria-label="关联类型">
          <option value="">全部关联</option>
          ${Object.entries(relations).map(([key,name])=>
            `<option value="${key}" ${relation===key?'selected':''}>${name}</option>`).join('')}
        </select>
        <span>${selected?h(matchSummary(selected)):'点击方案筛选 · 团队作品不代表该方案的评测结果'}</span>
        ${externalResearchLink(selected?.adapter,'评测代码')}
      </div>`;
  } else if (path==='references' && reviews.length) {
    const chosen = reviews.find(s=>s.arxiv===seed);
    panel += `<div class="research-toolbar research-source">
      <select data-field="seed" aria-label="来源综述"><option value="">全部综述 · 共同引用优先</option>
        ${reviews.map(r=>`<option value="${h(r.arxiv)}" ${seed===r.arxiv?'selected':''}>${r.manual?'手动追溯 · ':''}${h(r.title)}</option>`).join('')}
      </select>
      ${chosen?`<span>${chosen.count} 篇已关联 / ${chosen.identified} 个可核对编号</span>
        ${chosen.manual?button('traceReview','RefreshCw','继续追溯',`data-pid="${chosen.pid}" class="outline" title="补齐下一批书目，超过 7 天会重新检查引用"`)+
          button('removeTrace','X','移除追溯',`data-pid="${chosen.pid}" title="仅移除手动追溯，文章和笔记会保留"`):''}
        ${externalResearchLink('https://arxiv.org/abs/'+chosen.arxiv,'读原综述')}`:
        '<span>按引用该工作的不同综述数量排序，只列出已收录且方向相关的文献。</span>'}
    </div>`;
  } else if (path==='lists') {
    const catalogs = state.info.catalogs;
    panel += `<div class="research-toolbar research-source"><select aria-label="论文清单" data-field="catalog">
      <option value="">全部 GitHub 清单</option>${Object.entries(catalogs).map(([k,label]) =>
        `<option value="${h(k)}" ${catalog===k?'selected':''}>${h(label)}</option>`).join('')}</select>
      ${button('manageLists','Plus','订阅管理','class="outline"')}
      ${catalogs[catalog]?externalResearchLink('https://github.com/'+catalog,'查看清单'):''}
      ${button('syncClassics','RefreshCw','更新全部清单',`class="outline" ${state.info.progress.running?'disabled':''}`)}</div>
      <p class="research-copy list-hint">优先显示被多份清单收录的论文。${state.info.counts.pending?
        `还有 ${state.info.counts.pending} 篇书目信息待补全，可点「更新全部清单」或等待每日同步。`:''}</p>`;
  } else if (path==='reviews' && reviews.length) {
    panel += '<p class="research-copy">自动选取近一年时效、热度与研究方向匹配的综述。手动追溯的文章另行保留，点「查看引用」核对原始工作。</p>';
  }
  return panel;
}

function researchSource(name) {
  return /^(RoboDojo|RoboTwin|XPolicyLab|榜单团队 · |OpenAlex · 榜单机构|综述 · |arXiv · (前沿综述|新上榜模型|榜单关联论文|综述引用论文|经典论文)|GitHub · (Agentic|Embodied|自选))/.test(name);
}

function manageLists() {
  const subscriptions=Object.entries(state.info.subscriptions);
  dialog('订阅 GitHub 论文清单',`
    <p class="research-copy">填写公开 GitHub 仓库地址。PaperRadar 从默认分支的 README.md 提取 arXiv 论文链接，优先保留综述栏目和较新的论文，每份最多收录 500 篇。</p>
    <form id="addResearchList">
      <input id="repoName" type="text" required maxlength="180" autocomplete="off" aria-label="GitHub 仓库"
             placeholder="https://github.com/owner/repo">
      <button class="primary" type="submit">订阅清单</button>
    </form>
    <h3>我的订阅 · ${subscriptions.length}</h3>
    ${subscriptions.map(([repo,s])=>`<div class="custom-list">
      <div>${button('openList','',repo,`data-repo="${h(repo)}"`)}<small>${s.count} 篇 · 更新于 ${h(s.updated)}</small></div>
      ${button('removeList','','取消订阅',`data-repo="${h(repo)}"`)}</div>`).join('')}
    <p class="research-copy list-hint">订阅仅保存在本机，随研究线索同步。取消订阅后，已收录的论文、收藏和笔记会保留。</p>`,'lists');
  $('#repoName').focus();
}

async function editList(repo,action) {
  const form=$('#addResearchList');
  if (!form || form.hasAttribute('aria-busy')) return;
  form.setAttribute('aria-busy','true');
  const controls=modal.querySelectorAll('form button, .custom-list button');
  controls.forEach(b=>b.disabled=true);
  if (action==='add') form.querySelector('button').textContent='正在读取…';
  try {
    const result=await api('research/lists',{repo,action});
    if (action==='remove' && state.filters.catalog===result.repo) {
      state.filters.catalog='';
      state.page=0;
    }
    await refresh();
    if(form.isConnected && modal.open)manageLists();
    toast(action==='add'?`已订阅，收录 ${result.count} 篇论文`:'已取消订阅，论文和笔记已保留');
  } catch(err) {
    toast(err.message);
  } finally {
    controls.forEach(b=>b.disabled=false);
    form.removeAttribute('aria-busy');
    form.querySelector('button').textContent='订阅清单';
  }
}

function evidenceLinks(p) {
  const events=p.evidence||[];
  const match=p.reviewMatch;
  return `<div class="evidence-links">${events.map(e=>{
    let label=e.label;
    if(e.kind==='review') label='查看综述原文';
    if(e.kind==='reference') label=(match?.seeds?.includes(e.seed)?'相关综述 · ':'')+e.via+' · '+label;
    if(e.kind==='list' && match?.repos?.includes(e.repo)) label='主题清单 · '+label;
    if(e.kind==='team') label+=` · ${e.model} · ${e.via||'作者单位'}`;
    return `<div>${externalResearchLink(e.url,label)}
      ${externalResearchLink(e.adapter,'评测代码')}
      ${e.board && e.url!==e.board?externalResearchLink(e.board,'榜单'):''}</div>`;
  }).join('')}</div>`;
}

function researchLine(p) {
  const events=p.evidence||[];
  const match=p.reviewMatch;
  const field={title:'标题命中',abstract:'摘要提及',metadata:'文献信息匹配',list:'仅清单匹配'}[match?.field];
  if (!events.length && !field && !p.canTrace) return '';
  const details=state.view==='research';
  const refs=events.filter(e=>e.kind==='reference');
  const groups=events.filter(e=>e.kind==='list');
  const board=events.find(e=>e.track && (!details || state.research.path!=='board' ||
    (e.track===state.research.track && (!state.filters.model || e.model===state.filters.model)
      && (!state.filters.relation || e.kind===state.filters.relation))));
  const review=details && state.research.reviews.find(r=>r.arxiv===p.arxiv);
  const seed=events.find(e=>e.kind==='review');
  const labels=[];
  if (board) labels.push(board.label + (board.kind==='model'?' · 本方案':''));
  if (match?.seeds) {
    labels.push(`${match.seeds.length} 篇相关综述引用`);
    if (refs.length>match.seeds.length) labels.push(`另有 ${refs.length-match.seeds.length} 篇综述引用`);
  } else if (refs.length) labels.push(`${refs.length} 篇综述引用`);
  if (groups.length && (details || groups.length>1)) labels.push(`${groups.length} 份清单收录`);
  if (review) labels.unshift((review.manual?'手动追溯 · ':'')+(review.curated?'订阅清单 · ':'')+(review.overview?'方法梳理 · ':'')+
    `${review.source} · 识别到 ${review.identified} 个文献编号`+
    (review.citations==null?'':` · OpenAlex 被引 ${review.citations} 次`));
  if (seed && !details)labels.unshift(seed.label);
  if (!details && p.pick)labels.length=0;
  if (field) labels.unshift(field);
  else if (match?.seeds && !labels.length) labels.push(`${match.seeds.length} 篇相关综述引用`);
  if (!labels.length && !seed && !p.canTrace)return '';
  return `<div class="research-line">
    ${!events.length?h(field||''):labels.length?`<details><summary>${icons('Link2')}${h(labels.join(' · '))}</summary>${evidenceLinks(p)}</details>`:''}
    ${seed?button('seeReferences','ArrowRight',review?`查看引用 · ${review.count} 篇`:'查看引用',`data-seed="${h(seed.seed)}"`):''}
    ${p.canTrace?button('traceReview','ArrowRight','追溯引用',`data-pid="${p.id}" title="查询公开参考文献，保留在本机研究线索中"`):''}
  </div>`;
}

async function traceReview(el,remove) {
  const pid=Number(el.dataset.pid);
  if(!pid || tracingReviews.has(pid)) return;
  const original=el.innerHTML, token=seq, query=$('#query').value;
  tracingReviews.add(pid);
  el.disabled=true;
  el.textContent=remove?'正在移除…':'正在追溯…';
  try {
    const data=await api('papers/'+pid+'/references',{action:remove?'remove':'trace'});
    if (token===seq && query===$('#query').value && !modal.open) {
      await changeResearch('references',remove?'':data.seed,true);
    }
    toast(remove?'已移除手动追溯，文献与笔记已保留':data.partial?
      '已保留可核对的引用，书目暂未补齐，可稍后继续追溯':
      `已追溯 ${data.identified} 个文献编号，可在「研究线索 → 综述引用」查看`);
  } finally {
    tracingReviews.delete(pid);
    if(el.isConnected){el.disabled=false;el.innerHTML=original;}
  }
}

function researchEmpty() {
  const {path, boards, track, reviews}=state.research;
  const model=boards[track]?.rows.find(r=>r.model===state.filters.model);
  if ((path==='board' && !boards[track]) || (['reviews','references'].includes(path) && !reviews.length)) {
    return '<div class="empty research-empty">'+icons('Layers')+
      '<strong>'+(state.info.progress.running?'正在更新研究线索':'尚未收录这类研究线索')+
      '</strong><p>点击上方「更新线索」，也可以等待每日同步。</p></div>';
  }
  if(model && !model.count) return `<div class="empty research-empty">
    <strong>文库里还没有可核对的关联文献</strong>
    ${externalResearchLink(model.url,'查看方案资料')}
    ${button('searchModel','Globe','多源搜索 '+model.model,`data-model="${h(model.model)}"`)}</div>`;
  if(path==='references' && reviews.some(r=>r.arxiv===state.filters.seed && !r.count)) {
    return '<div class="empty research-empty"><strong>已找到编号，暂无方向相符的本地论文</strong>'+
      '<p>先补全书目，再核对与综述主题相关的条目。也可以点「读原综述」查看全部参考文献。</p></div>';
  }
  return '';
}

async function changeResearch(path,seed='',withState=false) {
  const track=state.research?.track||'';
  clearTimeout(searchTimer);
  clearTimeout(learnTimer);
  resetFilters();
  state.folder=null;
  state.view='research';
  state.scope='local';
  state.filters.path=path;
  state.filters.track=track;
  if (seed) state.filters.seed=seed;
  state.sort='rank';
  state.page=0;
  await refresh(withState);
  if(seed) window.scrollTo(0,0);
}
