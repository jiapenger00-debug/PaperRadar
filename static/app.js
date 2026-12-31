'use strict';

const $ = selector => document.querySelector(selector);
const icons = name => `<svg class="icon-svg" aria-hidden="true"><use href="/static/icons.svg#${name}"/></svg>`;
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, s => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[s]));
const h = escapeHTML;
const modal = $('#modal');
const popup = $('#popup');
const views = {
  today: ['Sparkles', '今日精选'],
  personal: ['ScanSearch', '为你推荐'],
  research: ['Layers', '研究线索'],
  focus: ['Radar', '重点发布'], notes: ['NotebookPen', '我的笔记'],
  classics: ['BookMarked', '经典论文'],
  discover: ['Compass', '论文发现'], orgs: ['Building2', '机构追踪'], reports: ['Newspaper', '研究简报'],
  library: ['Library', '我的文库'], saved: ['Bookmark', '我的收藏'], downloads: ['Download', '已下载'],
  read: ['BookOpenCheck', '已读论文'], online: ['Globe', 'arXiv 检索']
};
const sorts = {rank: '综合排序', latest: '最新发表', oldest: '最早发表', added: '最近收录'};
function sortOptions() {
  if (state.view === 'research') return {rank:'线索优先',latest:'最新发表',citations:'引用次数',similar:'与收藏相似'};
  if (state.view === 'personal') return {rank:'兴趣匹配',latest:'最新发表',citations:'引用次数'};
  if (state.view === 'today') return {rank: '智能推荐', latest: '最新发表', votes: 'HF 点赞', citations: '引用次数'};
  if (state.view === 'notes') return {rank: '最近编辑', latest: '最新发表', oldest: '最早发表'};
  if (['discover', 'focus', 'classics', 'orgs', 'online'].includes(state.view)) {
    return {...sorts, smart: '智能推荐', similar: '与收藏相似', votes: 'HF 点赞', stars: 'GitHub 星数', citations: '引用次数'};
  }
  return sorts;
}
const defaultFilters = () => ({org: '', kind: '', start: '', end: '', unread: ''});
const state = {
  view: 'discover', topic: '', folder: null, filters: defaultFilters(), page: 0,
  sort: 'rank', week: false, scope: 'local', ids: [], grid: radarStorage.get('layout') === 'grid',
  q: '', results: [], orgs: [], info: null
};
let seq = 0;
let searchTimer, toastTimer, syncTimer;
let active = null;
let remoteRequest = 0;
const downloading = new Set();

async function api(route, data) {
  const options = data === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Radar': '1'},
    body: JSON.stringify(data)
  };
  const response = await fetch('/api/' + route, options);
  if (!response.headers.get('content-type')?.includes('application/json')) {
    throw new Error('服务暂时不可用，请检查本地服务');
  }
  const result = await response.json();
  if (!response.ok) {
    if(result.setup)promptSetup(result.setup);
    throw new Error(result.error);
  }
  return result;
}

function toast(message) {
  const target = modal.open ? modal : document.body;
  const notice = $('#toast');
  target.append(notice);
  notice.textContent = message;
  notice.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => notice.hidden = true, 3800);
}

window.addEventListener('unhandledrejection', event => {
  toast(event.reason.message || '操作失败');
});

function button(action, icon, text, extra = '') {
  return `<button data-action="${action}" ${extra}>${icon ? icons(icon) : ''}${h(text)}</button>`;
}
function iconButton(action, icon, title, cls = '') {
  return button(action, icon, '', `class="icon ${cls}" title="${title}" aria-label="${title}"`);
}

function renderNav() {
  const {counts, folders} = state.info;
  const nav = name => {
    const [icon, label] = views[name];
    return `<button data-view="${name}" class="${name === state.view ? 'current' : ''}">
      ${icons(icon)}${label}${counts[name] ? `<small>${counts[name]}</small>` : ''}</button>`;
  };
  $('#navigation').innerHTML = `
    ${nav('discover')}
    <button data-action="explore">${icons('Globe')}多源搜索</button>
    ${nav('today')}
    ${nav('personal')}
    ${nav('research')}
    <button data-action="daily">${icons('CalendarDays')}每日论文学习</button>
    ${['focus', 'classics', 'orgs', 'reports'].map(nav).join('')}
    <div class="rule"></div>
    ${['library', 'notes', 'saved', 'downloads', 'read'].map(nav).join('')}
    <button data-action="lab">${icons('ScanSearch')}论文对比与问答</button>
    <div class="rule"></div>
    <div class="subhead">自定义分类${iconButton('create', 'Plus', '新建分类')}</div>
    ${folders.map(f => `<div class="navfolder">
      <button data-folder="${f.id}" class="${state.folder === f.id ? 'current' : ''}">${icons('Folder')}
      <span>${h(f.name)}</span><small>${f.count}</small></button>
      ${iconButton('editFolder', 'Ellipsis', '管理分类')}</div>`).join('')}
    ${!folders.length ? button('create', 'FolderPlus', '新建分类', 'class="dim"') : ''}`;
}

function renderStatus(progress) {
  const running = progress.running;
  const last = state.info.last;
  const errors = state.info.sources.filter(s => s.error).length;
  const current = progress.active?.[0] || '生成简报';
  const stage = progress.fallback && current.startsWith('arXiv · ') ? 'arXiv 最新公告' : current;
  const label = `${progress.done} / ${progress.total} · ${stage} · ${progress.elapsed} 秒`;
  $('#sync-state').innerHTML = running ? h(label) :
    errors || progress.error ? icons('CircleAlert') + (errors ? `${errors} 个来源异常` : '同步中断') :
      progress.fallback ? '已通过 arXiv 公告同步' :
      last ? `<i class="dot"></i>上次同步 ${last.slice(5, 16).replace('T', ' ')}` : '尚未同步';
  $('#sync-state').title = running ? (progress.active || []).join('、') : progress.fallback || '同步设置';
  $('#sync').disabled = running;
  for (const button of document.querySelectorAll('[data-action=syncClassics],[data-action=syncResearch]')) {
    button.disabled = running;
  }
  $('#sync').dataset.count = progress.done + '/' + progress.total;
  $('#sync').innerHTML = icons('RefreshCw') + `<span>${running ? '同步中' : '立即同步'}</span>`;
  $('#sync').title = running ? label : '立即同步';
  if ($('#live-progress')) $('#live-progress').textContent = running ? label : '';
  clearTimeout(syncTimer);
  if (running) syncTimer = setTimeout(pollSync, 2200);
}

async function pollSync() {
  let status;
  try {
    status = await api('status');
  } catch {
    $('#sync-state').textContent = '正在重新连接本地服务…';
    syncTimer = setTimeout(pollSync, 3500);
    return;
  }
  state.info.progress = status;
  if (status.running) return renderStatus(status);
  await refresh();
  if (modal.open && modal.dataset.mode === 'settings') settings();
  const failed = state.info.sources.filter(s => s.error && (status.research_only ? researchSource(s.name) : !status.classics_only ||
    s.name.startsWith('GitHub · ') || s.name === 'arXiv · 经典论文')).length;
  toast(status.error || (failed ? `同步结束，${failed} 个来源异常，请查看同步设置` :
    status.fallback || `同步完成，用时 ${status.elapsed} 秒`));
}

function renderHeading() {
  const folder = state.info.folders.find(f => f.id === state.folder);
  const title = folder?.name || views[state.view][1];
  $('#title').textContent = title;
  document.title = title + ' · PaperRadar';
  $('#extra').innerHTML = folder ? iconButton('editFolder', 'Ellipsis', '管理分类') : '';
  if (['library','downloads','saved','folder'].includes(state.view)) {
    $('#extra').insertAdjacentHTML('beforeend','<a class="outline" href="/desk?mode='+({downloads:"download",saved:"saved"}[state.view]||"library")+'&folder='+(state.folder||"")+'" target="_blank" rel="noopener">文库工具</a>');
  }
  $('#scope').innerHTML = (state.scope === 'online' ? 'arXiv' : '本地') + icons('ChevronDown');
  $('#query').placeholder = state.scope === 'online' ? '输入英文关键词或 arXiv ID，回车联网检索' : '搜索标题、作者、关键词或 arXiv ID';
  if (state.view === 'notes' && state.scope === 'local') $('#query').placeholder = '搜索论文标题、笔记、原文、译文或批注';
  if (state.view === 'research' && state.scope === 'local') $('#query').placeholder = '在当前线索中搜索模型、团队或论文';
  $('#sort').innerHTML = icons('ArrowUpDown') + sortOptions()[state.sort] + icons('ChevronDown');
  $('.switch').hidden = state.view === 'notes';
  $('#filter').classList.toggle('chosen', Object.keys(defaultFilters()).some(k=>state.filters[k]) || !$('#filters').hidden);
  for (const mode of ['grid', 'list']) {
    $('[data-action=' + mode + ']').classList.toggle('selected', state.grid === (mode === 'grid'));
  }
  $('#tabs').innerHTML = ['', ...state.info.topics].map(t =>
    `<button data-tab="${t}" class="${t === state.topic ? 'active' : ''}">${t || '全部主题'}</button>`
  ).join('');
  let special = '';
  if (state.view === 'today') {
    special = `<div class="strip"><span>优先近 7 天未读新作，不足时补充近 30 天 · 保留至多 2 篇近 14 天的重点机构官方报告</span></div>`;
  }
  if (state.view === 'research' && state.research) {
    special = researchHeading();
  } else if (state.view === 'focus') {
    const {org, days, start, end} = state.filters;
    const ranges = [['7', '近 7 天'], ['30', '近 30 天'], ['90', '近 90 天'], ['0', '全部日期']];
    special = `<div class="strip">
      ${button('chooseFocus', 'Settings2', '选择机构', 'class="outline"')}
      <select aria-label="重点机构" data-field="org">${options(state.orgs, org, '全部重点机构')}</select>
      <select aria-label="发布类型" data-field="kind">${options(['论文', '技术报告', '模型', '研究动态', '版本发布'], state.filters.kind, '全部类型')}</select>
      <select aria-label="发布时间" data-field="days">
        ${start || end ? '<option disabled selected>自定义日期</option>' : ''}
        ${ranges.map(([value, label]) => `<option value="${value}" ${!start && !end && value === (days || '30') ? 'selected' : ''}>${label}</option>`).join('')}
      </select>
      <span>已选 ${state.orgs.length} 家机构与项目</span>
    </div>`;
  } else if (state.view === 'notes') {
    const sections = [['', '全部笔记'], ['paper', '整篇笔记'], ['highlight', '原文高亮'], ['comment', '有批注']];
    special = `<div class="strip noteSections">${sections.map(([value, label]) => {
      const chosen = (state.filters.section || '') === value;
      return button('section', '', label, `data-section="${value}" aria-pressed="${chosen}" class="${chosen ? 'chosen' : ''}"`);
    }).join('')}</div>`;
  } else if (state.view === 'orgs') {
    special = `<div class="strip">${button('orgManager', 'Settings2', '管理追踪', 'class="outline"')}
      <select aria-label="机构" id="pickOrg">${orgOptions()}</select>
      <span>追踪 ${state.info.orgs.filter(o => o.enabled).length} 家机构与项目</span></div>`;
  } else if (state.view === 'classics') {
    const {catalogs, counts, progress} = state.info;
    const chosen = state.filters.catalog;
    special = `<div class="strip">
      <select data-field="catalog" aria-label="论文清单">
        <option value="">全部 GitHub 清单</option>
        ${Object.entries(catalogs).map(([repo, name]) =>
          `<option value="${h(repo)}" ${chosen === repo ? 'selected' : ''}>${h(name)}</option>`).join('')}
      </select>
      ${button('syncClassics', 'RefreshCw', '更新清单', progress.running ? 'disabled' : 'class="outline"')}
      <span>${counts.pending ? counts.pending + ' 篇书目信息待补全' : '按 arXiv 编号去重 · 随每日同步更新'}</span>
      ${catalogs[chosen] ? `<a href="https://github.com/${h(chosen)}" target="_blank" rel="noopener">查看清单${icons('ExternalLink')}</a>` : ''}
    </div>`;
  } else if (state.view === 'reports') {
    special = `<div class="strip">
      ${button('day', 'CalendarDays', '今日简报', state.week ? '' : 'class="chosen"')}
      ${button('week', 'Newspaper', '近七天', state.week ? 'class="chosen"' : '')}
      <a href="/api/reports?week=${+state.week}">${icons('FileDown')}导出 Markdown</a></div>`;
  }
  if (state.sort === 'similar') {
    const saved = state.info.counts.saved;
    const message = saved ? `基于 ${saved} 篇收藏的标题和摘要，已收藏条目排在最后` :
      '先点书签收藏感兴趣的论文，即可按相似度排序。当前按综合排序显示。';
    special += `<div class="similarInfo">${icons('Bookmark')}${h(message)}</div>`;
  }
  if (state.view === 'personal') {
    special = `<div class="strip"><span>从整个文库推荐未读论文，结合兴趣画像与收藏的内容排序。</span></div>`;
  }
  if (['today','personal'].includes(state.view) || state.sort === 'smart') {
    special += `<div class="strip">${button('profile','Sparkles','兴趣画像','class="outline"')}
      ${button('pickSettings', 'Settings2', '推荐偏好', 'class="outline"')}
      ${button('chooseFocus', 'Radar', '重点机构', 'class="outline"')}<span>点开推荐分查看依据</span></div>`;
  }
  if (['stars', 'votes', 'citations'].includes(state.sort)) {
    special += '<div class="similarInfo">按已同步的数据排序，缺少数据的文章排在最后。</div>';
  }
  $('#special').innerHTML = special;
  renderSummaryControls();
}

const weightNames = {topic:'研究方向', org:'重点机构', saved:'收藏相似', community:'社区热度', influence:'发表与引用', artifacts:'代码或模型', evidence:'研究线索'};
function feedback(p){
  const voted=p.pick?.feedback;
  return [1,-1].map(n=>button('feedback','',voted===n?'撤销'+(n===1?'感兴趣':'少推荐'):(n===1?'感兴趣':'少推荐'),
    `data-pid="${p.id}" data-vote="${voted===n?0:n}" aria-pressed="${voted===n}"`)).join('');
}

let profileLimit=20;
async function showProfile(){
  const data=await api('interests?limit='+profileLimit);
  dialog('研究兴趣画像',`
    <div class="learning"><div><strong>${data.enabled?'正在本机学习':'已暂停学习与个性化排序'}</strong>
    <p class="secondary">${Object.entries(data.summary).map(([name,n])=>h(name)+' '+n).join(' · ')||'还没有学习记录'}</p></div>
    ${button('adjust','',data.enabled?'暂停学习':'恢复学习',`class="outline" data-opt="pause" data-paused="${data.enabled}"`)}</div>
    <p class="secondary">根据搜索词、前台阅读时间、已读标记、高亮行为和主动反馈学习。最近的行为影响更大。画像只保存在本机，不读取笔记和高亮正文。</p>
    <h3>主动关注</h3>
    <form id="pinInterest" class="learning">
      <input id="interestKeyword" aria-label="研究关键词" placeholder="输入研究关键词" minlength="2" maxlength="100" required>
      <button class="outline" type="submit">添加关注</button>
    </form>
    ${data.keywords.map(word=>`<div class="profileRow">
      ${h(data.keywordLabels[word]||word)}
      <div class="interestActions">
        ${button('profileTerm','','搜索',`data-term="${h(word)}"`)}
        ${button('unpinInterest','','移除',`data-term="${h(word)}"`)}
      </div></div>`).join('')}
    <h3>关注的研究内容</h3>
    ${data.topics.length?`<div class="tags profileShare" title="研究方向在可识别信号中的相对权重">${data.topics.map(t=>`<span class="tag tag${state.info.topics.indexOf(t.name)}">${h(t.name)} · ${t.share}%</span>`).join('')}</div>`:''}
    ${data.terms.length?`<p class="secondary">条形长度表示相对关注度，右侧是主要依据。点击关键词可前往多源搜索。</p>
    <div class="profileTerms">${data.terms.map(t=>`<button data-action="profileTerm" data-term="${h(t.term)}"><b>${h(t.term)}</b>
      <span><i style="width:${t.share}%"></i></span><small>${h(t.source)}</small></button>`).join('')}</div>`:
    '<p class="secondary">试试搜索感兴趣的方向，阅读 PDF 或在论文上点「感兴趣」。没有信号时沿用原来的推荐偏好。</p>'}
    <label class="weight">推荐分权重上限<input type="range" id="strength" min="0" max="75" value="${data.strength}">
      <output>${data.strength}%</output></label>
    <label class="line surveyOption"><input type="checkbox" id="preferSurveys" ${data.preferSurveys?'checked':''}> 优先显示与兴趣相关的综述</label>
    <p class="secondary">信号较少时实际权重较低。少推荐的论文会从精选和为你推荐中隐藏。暂停后沿用原推荐偏好，保留已学记录。</p>
    <div class="learning"><h3>学习记录 · ${data.total}</h3>${data.total?button('adjust','','清空学习记录','class="danger" data-opt="clear"'):''}</div>
    ${data.recent.map(row=>`<div class="profileRow"><div><small>${h(row.label)} · ${h(row.date)}
      ${row.kind==='dwell'?' · '+row.amount+' 秒':row.kind==='search'?' · '+row.amount+' 次':''}${row.muted?' · 已忽略':''}</small>
      <div>${h(row.title)}</div></div>${button('adjust','','移除',`data-opt="remove" data-record="${row.id}"`)}</div>`).join('')}
    ${data.total>data.recent.length?button('profileMore','','查看更多记录','class="outline"'):''}
    <p class="secondary">学习记录最多保留 180 天、1000 条。主动关注持续有效，可随时移除。文库 ZIP 备份含画像。</p>`,'profile');
  const slider=$('#strength');
  slider.oninput=()=>slider.nextElementSibling.value=slider.value+'%';
  slider.onchange=async ()=>{
    await api('interests',{action:'strength',value:+slider.value});
    await refresh(false);
    toast('已更新画像权重');
  };
  const surveys=$('#preferSurveys');
  surveys.onchange=async ()=>{
    surveys.disabled=true;
    try {
      await api('interests',{action:'prefer_surveys',value:surveys.checked});
      await refresh(false);
    } catch (error) {
      surveys.checked=!surveys.checked;
      throw error;
    } finally {
      surveys.disabled=false;
    }
  };
}
async function pickSettings() {
  const prefs = await api('picks');
  dialog('推荐偏好', `<h3>优先方向</h3><div class="pickTopics">${state.info.topics.map(t =>
    `<label><input type="checkbox" value="${h(t)}" ${prefs.topics.includes(t)?'checked':''}>${h(t)}</label>`).join('')}</div>
    <h3>相对权重</h3>
    <p class="secondary">0 表示关闭。缺少机构、收藏、热度或引用数据时，按其余有效权重计算满分 100 分。</p>
    ${Object.entries(weightNames).map(([key,label])=>`${key==='evidence'?'<h3>线索加分上限</h3><p class="secondary">按榜单、机构作品、GitHub 清单与综述引用综合加分，仅限优先方向。总分最高 100，设为 0 可关闭加分。搜索后选阅的关联论文仍优先。</p>':''}<label class="weight">${label}
    <input type="range" min="0" max="100" data-weight="${key}" value="${prefs.weights[key]}">
    <output>${prefs.weights[key]}</output></label>`).join('')}
    <label class="weight">每日上限<input type="range" id="pickLimit" min="10" max="20" value="${prefs.limit}"><output>${prefs.limit}</output></label>
    <div class="dialogfoot">${button('close','','取消')}${button('savePicks','Check','保存偏好','class="primary"')}</div>`, 'picks');
  modal.querySelectorAll('.weight input').forEach(el => el.oninput = () => el.nextElementSibling.value = el.value);
}

function options(values, current, empty) {
  return [`<option value="">${empty}</option>`, ...values.map(v =>
    `<option ${v === current ? 'selected' : ''} value="${h(v)}">${h(v)}</option>`)].join('');
}
function orgOptions() {
  const names = [...new Set([...state.info.orgs.map(o => o.name), ...state.orgs])];
  return options(names, state.filters.org, '全部机构');
}
function renderFilters() {
  const f = state.filters;
  $('#filters').innerHTML = `
    ${['orgs', 'focus'].includes(state.view) ? '' : `<label>机构<select data-field="org">${orgOptions()}</select></label>`}
    ${state.view === 'focus' ? '' : `<label>类型<select data-field="kind">${options(['论文', '技术报告', '研究动态', '模型', '代码', '版本发布'], f.kind, '全部类型')}</select></label>`}
    <label>发布日期<input data-field="start" aria-label="开始日期" type="date" value="${f.start}"></label>
    <label>至<input data-field="end" aria-label="结束日期" type="date" value="${f.end}"></label>
    <label class="check"><input type="checkbox" data-field="unread" ${f.unread ? 'checked' : ''}>仅未读</label>
    ${button('reset', 'RotateCw', '重置')}`;
}

function modelNames(text) {
  return text.replace(/\$(?:\\pi|π)(\^\{?\*\}?)?_\{?(\d+(?:\.\d+)?)\}?\$/g, (_, star, n) =>
    'π' + (star?'*':'') + n.replace(/\d/g, d => '₀₁₂₃₄₅₆₇₈₉'[d]));
}

function tags(p) {
  const topics = p.topics.map(t => `<span class="tag tag${state.info.topics.indexOf(t)}">${h(t)}</span>`);
  if (p.kind !== '论文') topics.unshift(`<span class="tag">${h(p.kind)}</span>`);
  if (p.catalog_only) topics.push('<span class="tag">书目信息待补全</span>');
  if (state.view === 'classics' && p.shortnames?.length) topics.unshift(`<span class="tag">${h(modelNames(p.shortnames[0]))}</span>`);
  const folders = state.info.folders.filter(f => p.folders.includes(f.id));
  for (const f of folders) topics.push(`<span class="tag">${icons('Folder')}${h(f.name)}</span>`);
  if (p.read) topics.push(`<span class="tag">${icons('Check')}已读</span>`);
  if(p.offline) topics.push('<span class="tag">PDF 离线</span>');
  if(p.update_pdf && p.filename) topics.push('<span class="tag">检查新版 PDF</span>');
  if (p.filename && p.last_page) topics.push(`<span class="tag">${icons('BookOpen')}第 ${p.last_page} / ${p.page_count} 页</span>`);
  if (p.highlights) topics.push(`<span class="tag">${icons('NotebookPen')}${p.highlights} 条高亮</span>`);
  return topics.join('');
}

function actions(p) {
  const isBusy = downloading.has(p.id);
  const saved = p.saved ? '取消收藏' : '收藏';
  const file = p.filename ? '打开本地 PDF' : '下载 PDF';
  return `<div class="actions">
    <button type="button" class="icon favorite-star" data-action="save" aria-label="收藏"
      aria-pressed="${Boolean(p.saved)}" title="${saved}"><span aria-hidden="true">${p.saved ? '★' : '☆'}</span></button>
    ${p.arxiv || p.pdf || p.filename ? iconButton(isBusy ? 'wait' : p.filename ? 'open' : 'download',
      isBusy ? 'LoaderCircle' : p.filename ? 'BookOpen' : 'Download', isBusy ? '正在下载' : file,
      isBusy ? 'busy' : p.filename ? 'hasfile' : '') : ''}
    ${iconButton('more', 'Ellipsis', '更多操作')}</div>`;
}

function noteText(text) {
  if (!state.q) return h(text);
  const terms = state.q.split(/\s+/).filter(Boolean).map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  if (!terms.length) return h(text);
  return text.split(new RegExp('(' + terms.join('|') + ')', 'gi'))
    .map((part, i) => i % 2 ? `<mark>${h(part)}</mark>` : h(part)).join('');
}

function passageBlock(p, note) {
  const pages = note.page === note.last_page ? note.page : note.page + '–' + note.last_page;
  const label = `第 ${pages} 页`;
  const jump = p.filename
    ? `<a href="/reader/${p.id}#page=${note.page}&note=${note.id}" target="_blank" rel="noopener" title="定位原文">${label}${icons('ArrowUpRight')}</a>`
    : `<span>${label}</span>`;
  return `<section class="passageBlock" data-highlight="${note.id}">
    <div class="noteTools">
      ${jump}<div class="spacer"></div>
      ${button('editEntry', 'PenLine', note.comment ? '编辑批注' : '添加批注')}
      ${iconButton('copyEntry', 'Copy', '复制原文、译文与批注')}
      ${iconButton('deleteEntry', 'Trash2', '删除高亮和批注')}
    </div>
    <div class="quotePair">
      <p class="quoteSource">${noteText(note.source)}</p>
      ${note.translation ? `<p>${noteText(note.translation)}</p>` : ''}
    </div>
    ${note.comment ? `<p class="personal">${icons('PenLine')}<span>${noteText(note.comment)}</span></p>` : ''}
  </section>`;
}

function notebookCard(p) {
  const edited = p.note_edited ? `编辑于 ${h(p.note_edited.slice(0, 16).replace('T', ' '))}` : '';
  const more = p.excerpts.slice(2);
  const read = p.filename ? `<a href="/reader/${p.id}" target="_blank" rel="noopener">${icons('BookOpen')}阅读 PDF</a>` :
    (p.arxiv || p.pdf) ? button('download', 'Download', downloading.has(p.id) ? '下载中' : '下载 PDF') : '';
  return `<article data-id="${p.id}" class="notePaper">
    <div class="noteMeta">${icons('NotebookPen')}${[edited, p.highlights ? p.highlights + ' 处高亮' : '',
      ...state.info.folders.filter(f => p.folders.includes(f.id)).map(f => h(f.name))].filter(Boolean).join(' · ') || '整篇笔记'}</div>
    <h2><button data-action="detail">${noteText(modelNames(p.title))}</button></h2>
    <div class="noteTools">
      <a href="/write/${p.id}" target="_blank" rel="noopener">${icons('NotebookPen')}Markdown 笔记</a>
      ${button('editEntry', 'SquarePen', p.note ? '编辑整篇笔记' : '写整篇笔记')}
      ${read}
      <a href="/api/papers/${p.id}/highlights.md" download>${icons('FileDown')}导出 Markdown</a>
    </div>
    ${p.show_note ? `<p class="generalNote">${noteText(p.note)}</p>` : ''}
    ${p.excerpts.slice(0, 2).map(n => passageBlock(p, n)).join('')}
    ${more.length ? `<details class="moreNotes"><summary>另外 ${more.length} 处高亮</summary>
      ${more.map(n => passageBlock(p, n)).join('')}</details>` : ''}
  </article>`;
}

function editEntry(p, note) {
  active = p;
  const title = note ? '第 ' + note.page + ' 页 · 批注' : '整篇笔记';
  dialog(title, `<h2>${h(modelNames(p.title))}</h2>
    ${note ? `<p class="editContext">${h(note.translation || note.source)}</p>` : ''}
    <textarea id="entryText" rows="8" aria-label="${h(title)}" maxlength="${note ? 6000 : 100000}"
      placeholder="记录观察、问题或下一步实验…"></textarea>
    <div class="dialogfoot">
      <span class="secondary">Ctrl + Enter 保存</span><div class="spacer"></div>
      ${button('close', '', '取消')}
      ${button('saveEntry', 'Check', '保存', 'class="primary"')}
    </div>`, 'editNote');
  const input = $('#entryText');
  input.defaultValue = note ? note.comment : p.note;
  if (note) input.dataset.highlight = note.id;
  input.focus();
}

function metrics(p) {
  const list = [p.venue, ...Object.entries({votes: 'HF 点赞', stars: 'GitHub ★', citations: 'OpenAlex 引用'})
    .filter(([key]) => Number.isInteger(p[key])).map(([key,label]) => label + ' ' + p[key])].filter(Boolean);
  return list.length ? `<div class="shared">${h(list.join(' · '))}</div>` : '';
}

function card(p) {
  if (state.view === 'notes') return notebookCard(p);
  const names = p.authors.split(', ');
  const authors = p.authors ? names.slice(0, 3).join(', ') + (names.length > 3 ? ' et al.' : '') : p.orgs.join(' · ');
  const stamp = p.announcement ? '公告于 ' + p.date : p.date || '收录于 ' + p.added.slice(0, 10);
  const source = p.publication?.channel || (p.arxiv ? 'arXiv:' + p.arxiv : '查看原文');
  const link = p.publication?.url || (p.arxiv ? 'https://arxiv.org/abs/' + p.arxiv :
    p.local_import && p.filename ? '/reader/'+p.id : Object.keys(p.links)[0]);
  const topic = state.info.topics.indexOf(p.topics[0]);
  const kindIcon = {'模型': 'Boxes', '研究动态': 'Newspaper', '版本发布': 'Tag', '代码': 'FileText', '技术报告': 'FileText'};
  return `<article data-id="${p.id}" class="${p.arxiv ? '' : 'release'}">
    <button data-action="detail" class="preview tint${topic}" aria-label="查看详情">
      <span>${icons(p.arxiv ? 'FileText' : kindIcon[p.kind] || 'Building2')}${h(p.arxiv)}</span>
      ${p.arxiv ? `<img data-src="/api/papers/${p.id}/preview" alt="">` : ''}
    </button>
    <div class="body">
      <div class="row"><h2><button data-action="detail">${h(modelNames(p.title))}</button></h2>${actions(p)}</div>
      ${p.publication ? `<div class="publisher"><strong>${h(p.publishers.join(' · '))}</strong>
        <a href="${h(link)}" target="_blank" rel="noopener">${h(source)}${icons('ArrowUpRight')}</a><time>${h(stamp)}</time></div>`
        : `<div class="byline"><span>${h(authors)}</span><time>${h(stamp)}</time></div>`}
      ${metrics(p)}
      ${researchLine(p)}
      ${p.pick ? `<details class="why"><summary>${p.pick.score === null ? '数据不足' : '推荐 ' + p.pick.score + ' 分'} · ${h(p.pick.reasons.slice(0,2).join(' · ') || '暂无匹配信号')}</summary>
        ${h(p.pick.reasons.join(' · '))}<br>参与计分 · ${h(p.pick.available.map(k=>k==='interest'?'兴趣画像':weightNames[k]).join('、') || '无')}
        ${p.pick.evidenceBonus!=null?' · 线索加分 +'+p.pick.evidenceBonus:''}
        ${p.pick.base!=null?' · 基础分 '+p.pick.base+' → 推荐分 '+p.pick.score:''}
        ${p.evidence?.length ? evidenceLinks(p) : ''}</details>
        <div class="feedback">${feedback(p)}</div>` : ''}
      ${p.summary ? summaryExcerpt(p) : ''}
      ${p.shared_terms?.length ? `<div class="shared">${icons('Sparkles')}共同关键词 · ${h(p.shared_terms.join(' / '))}</div>` : ''}
      <div class="foot"><div class="tags">${tags(p)}</div>
      ${p.publication ? '' : `<a class="source" href="${h(link)}" target="_blank" rel="noopener">${h(source)}${icons('ArrowUpRight')}</a>`}</div>
    </div></article>`;
}

// Keep connections available for search and downloads on a cold preview cache.
const waiting = new Set();
let loading = 0;
function loadPreviews() {
  for (const image of waiting) {
    if (loading >= 2) return;
    waiting.delete(image);
    if (!image.isConnected) continue;
    loading++;
    image.onload = image.onerror = () => {
      if (image.naturalWidth) image.classList.add('ready');
      loading--;
      loadPreviews();
    };
    image.src = image.dataset.src;
  }
}
const visibility = new IntersectionObserver(entries => {
  for (const entry of entries) {
    const image = entry.target;
    if (entry.isIntersecting && !image.hasAttribute('src')) waiting.add(image);
    else waiting.delete(image);
  }
  loadPreviews();
}, {rootMargin: '180px'});

let autoSummary = radarStorage.get('autoChineseSummary') !== 'off';
let summaryProblem = '';
let summaryTimer;
let summaryWorking = false;
const visibleSummaries = new Map();
const chineseSummaries = new Map();
const failedSummaries = new Set();

function canSummarize(p) {
  return Boolean(p.summary && (p.arxiv || ['论文','技术报告'].includes(p.kind)));
}

function cachedSentence(p) {
  const cached = chineseSummaries.get(p.id);
  return cached?.source === p.summary && cached.title === p.title ? cached.sentence : '';
}

function summaryText(sentence) {
  return `<span class="summary-label">一句话摘要</span>${h(sentence)}`;
}

function summaryExcerpt(p) {
  const sentence = cachedSentence(p);
  if (sentence) return `<p class="excerpt chinese-summary">${summaryText(sentence)}</p>`;
  return `<p class="excerpt" ${canSummarize(p) ? `data-summary-paper="${p.id}"` : ''}>${h(p.summary)}</p>`;
}

function renderSummaryControls() {
  $('#summaryControls')?.remove();
  if (state.view === 'notes' || !state.results.some(canSummarize)) return;
  const retry = summaryProblem === 'key'
    ? `<a href="/settings?section=ai">配置模型</a>`
    : summaryProblem ? button('retrySummaries','','重试摘要') : '';
  $('#special').insertAdjacentHTML('beforeend',`<div id="summaryControls" class="summary-controls">
    <button type="button" data-action="toggleSummaries" aria-pressed="${autoSummary}" class="outline"
      title="浏览到论文时使用当前模型生成中文摘要">自动中文摘要 · ${autoSummary?'开':'关'}</button>
    ${autoSummary && retry ? `<span>${summaryProblem==='key'?'配置模型后可生成':'部分摘要未生成'}</span>`+retry : ''}
  </div>`);
}

const summaryVisibility = new IntersectionObserver(entries => {
  for (const {target,isIntersecting} of entries) {
    const pid = Number(target.dataset.summaryPaper);
    if (isIntersecting && target.isConnected) visibleSummaries.set(pid,target);
    else if (visibleSummaries.get(pid) === target) visibleSummaries.delete(pid);
  }
  scheduleSummaries();
});

function scheduleSummaries() {
  clearTimeout(summaryTimer);
  if (autoSummary && !document.hidden && !summaryWorking && summaryProblem!=='key') {
    summaryTimer = setTimeout(fetchSummaries,200);
  }
}

async function fetchSummaries() {
  if (!autoSummary || document.hidden || summaryWorking) return;
  const batch = state.results.filter(p => visibleSummaries.get(p.id)?.isConnected &&
    !cachedSentence(p) && !failedSummaries.has(p.id)).slice(0,4);
  if (!batch.length) return;
  summaryWorking = true;
  try {
    const result = await api('paper-summaries',{ids:batch.map(p=>p.id)});
    if (!result.configured) summaryProblem = 'key';
    for (const p of batch) {
      const sentence = result.items[p.id];
      if (!sentence) {
        failedSummaries.add(p.id);
        if (result.configured) summaryProblem = 'error';
        continue;
      }
      if (chineseSummaries.size>=240) chineseSummaries.delete(chineseSummaries.keys().next().value);
      chineseSummaries.set(p.id,{title:p.title,source:p.summary,sentence});
      const node = visibleSummaries.get(p.id);
      if (node?.isConnected && node.textContent === p.summary) {
        node.classList.add('chinese-summary');
        node.innerHTML = summaryText(sentence);
      }
    }
  } catch {
    summaryProblem = 'error';
    for (const p of batch) failedSummaries.add(p.id);
  } finally {
    summaryWorking = false;
    renderSummaryControls();
    scheduleSummaries();
  }
}

window.addEventListener('focus', () => {
  if (summaryProblem==='key') {
    summaryProblem = '';
    failedSummaries.clear();
    scheduleSummaries();
  }
});
document.addEventListener('visibilitychange',scheduleSummaries);

function renderCards() {
  visibility.disconnect();
  summaryVisibility.disconnect();
  waiting.clear();
  visibleSummaries.clear();
  const results = $('#results');
  results.className = state.view === 'notes' ? 'notebook' : state.grid ? 'grid' : '';
  results.innerHTML = state.results.map(card).join('') || `<div class="empty">
    ${icons('Inbox')}<strong>${state.info.progress.running ? '正在同步，请稍候' : '暂无匹配的内容'}</strong>
    ${state.q || state.topic || Object.values(state.filters).some(Boolean)
      ? button('clear', 'RotateCw', '清除筛选与搜索')
      : state.view === 'discover' ? button('sync', 'RefreshCw', '同步论文') : button('discover', 'Compass', '去发现论文')}</div>`;
  if (!state.results.length && state.view === 'research') {
    results.innerHTML = researchEmpty() || results.innerHTML;
  } else if (!state.results.length && state.view === 'focus' && !state.orgs.length) {
    results.innerHTML = `<div class="empty">${icons('Radar')}<strong>选择想优先查看的机构</strong>
      ${button('chooseFocus', 'Settings2', '选择机构')}${button('orgManager', 'Building2', '管理追踪')}</div>`;
  } else if (state.view === 'notes' && !state.info.counts.notes) {
    results.innerHTML = `<div class="empty">${icons('NotebookPen')}<strong>还没有笔记</strong>
      <p>在文献详情中写下想法，或在阅读器里高亮一段原文。</p>${button('discover', 'Compass', '去发现论文')}</div>`;
  }
  const pages = Math.ceil(state.total / 15);
  results.querySelectorAll('.preview img').forEach(image => visibility.observe(image));
  results.querySelectorAll('[data-summary-paper]').forEach(node => summaryVisibility.observe(node));
  $('#pages').innerHTML = pages > 1 ?
    button('prev', 'ChevronLeft', '上一页', state.page === 0 ? 'disabled' : '') +
    `<span>${state.page + 1} / ${pages}</span>` +
    button('next', 'ChevronRight', '下一页', state.page + 1 === pages ? 'disabled' : '') : '';
}

async function refresh(withState = true) {
  const token = ++seq;
  const params = new URLSearchParams({
    view: state.view, topic: state.topic, q: state.q, folder: state.folder || '',
    offset: state.page * 15, week: +state.week, sort: state.sort, ids: state.ids.join(','), ...state.filters
  });
  const results = $('#results');
  results.setAttribute('aria-busy', 'true');
  let info, data;
  try {
    [info, data] = await Promise.all([withState || !state.info ? api('state') : state.info, api('papers?' + params)]);
  } finally {
    if (token === seq) results.removeAttribute('aria-busy');
  }
  if (token !== seq) return;
  state.info = info;
  state.research = data.research;
  state.orgs = data.orgs;
  state.total = data.total;
  state.results = data.items;
  if (state.page && !data.items.length) {
    state.page = 0;
    return refresh(false);
  }
  renderNav();
  renderHeading();
  if (withState) renderStatus(info.progress);
  $('#count').textContent = data.total.toLocaleString() + (['discover', 'online', 'classics', 'notes','research'].includes(state.view) ? ' 篇' : ' 条');
  if (!$('#filters').hidden) renderFilters();
  $('#suggest').innerHTML = state.q && state.scope === 'local' && state.view !== 'notes'
    ? button('exploreQuery','Globe','多源搜索 “'+state.q+'”') + button('remote', 'Search', '仅查 arXiv')
    : state.view === 'online' ? button('discover', 'ArrowLeft', '返回本地论文库') : '';
  renderCards();
}

function resetFilters() {
  remoteRequest++;
  boardExpanded = false;
  state.filters = defaultFilters();
  state.topic = '';
  state.page = 0;
  state.q = '';
  $('#query').value = '';
  $('#filters').hidden = true;
}
async function navigate(view, folder = null) {
  clearTimeout(searchTimer);
  document.body.classList.remove('menu-open');
  resetFilters();
  state.view = view;
  state.scope = 'local';
  state.folder = folder;
  state.sort = 'rank';
  window.scrollTo(0, 0);
  await refresh();
}

async function searchRemote() {
  const q = $('#query').value.trim();
  if (!q) return;
  clearTimeout(searchTimer);
  $('#suggest').innerHTML = `<div>${icons('LoaderCircle')} 正在查询 arXiv…</div>`;
  const start = ++remoteRequest;
  try {
    const data = await api('search', {q});
    if (start !== remoteRequest || $('#query').value.trim() !== q) return;
    resetFilters();
    $('#query').value = q;
    Object.assign(state, {view: 'online', scope: 'online', ids: data.ids, folder: null, sort: 'rank'});
    await refresh();
  } catch (e) {
    if (start !== remoteRequest) return;
    toast(e.message);
    await refresh();
  } finally {
    if (start === remoteRequest) $('#suggest div')?.remove();
  }
}

function dialog(title, body, mode) {
  popup.hidden = true;
  document.body.append($('#toast'));
  modal.dataset.mode = mode;
  modal.innerHTML = `<div class="dialoghead"><strong>${h(title)}</strong>${iconButton('close', 'X', '关闭')}</div>
    <div class="inside">${body}</div>`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}


function showTranslation(panel, result) {
  if (!panel.isConnected || !result) return;
  const pairs = Object.entries(result.terms);
  const glossary = pairs.map(([en, zh]) =>
    `<div><dt>${h(en)}</dt><dd>${h(zh)}</dd></div>`).join('');
  panel.innerHTML = `<div class="translated">
      <div class="translation-meta">${icons('Languages')}${h(result.provider)} · ${h(result.model)}
        ${result.fallback ? ' · 备用翻译' : ''}${result.cached ? ' · 本地缓存' : ''}</div>
      ${result.title ? `<h3>${h(result.title)}</h3>` : ''}
      <p class="abstract">${h(result.summary)}</p>
      ${pairs.length ? `<details><summary>核对术语（${pairs.length}）</summary><dl>${glossary}</dl></details>` : ''}
    </div>`;
  if (panel.id === 'translationResult') {
    const control = panel.closest('.translator').querySelector('[data-action=translate]');
    control.hidden = !result.fallback;
    if (result.fallback) control.innerHTML = icons('Languages') + '用 MiniMax 重新翻译';
  }
}

async function translateNow(p, isPassage = false) {
  const panel = isPassage ? $('#passageResult') : $('#translationResult');
  const control = isPassage ? $('[data-action=translatePassage]') : $('[data-action=translate]');
  const data = {};
  if (isPassage) {
    data.passage = $('#passage').value.trim();
    if (!data.passage) return toast('请粘贴需要翻译的论文段落');
  }
  control.disabled = true;
  panel.innerHTML = `<p class="secondary">正在翻译并核对术语…</p>`;
  try {
    const result = await api('papers/' + p.id + '/translation', data);
    if (!isPassage || panel.closest('.passage')?.querySelector('textarea').value.trim() === data.passage) {
      showTranslation(panel, result);
    }
  } catch (e) {
    panel.innerHTML = `<p class="danger">${h(e.message)}</p>`;
  } finally {
    control.disabled = false;
  }
}

function updateDetailControls(p) {
  if (!modal.open || modal.dataset.mode !== 'detail' || active.id !== p.id) return;
  modal.querySelector('.tags').innerHTML = tags(p);
  $('.detailbuttons').innerHTML = `
      ${p.filename ? `<a href="/reader/${p.id}" target="_blank" rel="noopener" class="primary">${icons('BookOpen')}${p.last_page > 1 ? '继续阅读 · 第 ' + p.last_page + ' 页' : '阅读 PDF'}</a>
        <a href="/api/papers/${p.id}/pdf?save" download>${icons('FileDown')}另存为</a>` : p.arxiv || p.pdf
        ? button('download', 'Download', downloading.has(p.id) ? '下载中' : '下载 PDF', 'class="primary"') : ''}
      ${button('save', 'Bookmark', p.saved ? '取消收藏' : '收藏')}
      ${button('read', 'BookOpenCheck', p.read ? '标为未读' : '标为已读')}
      ${button('assign', 'FolderPlus', '分类')}`;
  $('#detailPath').hidden = !p.file_path;
  $('#exportNotes').hidden = !p.highlights && !p.note;
  $('#detailPath').textContent = (p.offline ? '暂时离线 · ' : '') + (p.file_path || '');
  if(p.filename && p.update_pdf){
    const upgrade=document.createElement('button');
    upgrade.textContent=(p.pdf_version?'本地 v'+p.pdf_version:'本地版本未知')+' · 下载 v'+p.version+' 并保留旧版';
    upgrade.onclick=()=>download(p,true).catch(e=>toast(e.message));
    $('#detailPath').append(' ',upgrade);
  }
}

function paperLinks(p) {
  const links = new Map();
  for (const [url, label] of Object.entries(p.links)) {
    // GitHub owners and repository names are case-insensitive, file paths aren't.
    const key = url.replace(/\/$/, '').replace(/^https:\/\/github\.com\/[^/]+\/[^/]+/i, s => s.toLowerCase());
    if (!links.has(key)) links.set(key, {url, label});
  }
  return Array.from(links.values(), ({url, label}) => {
    const repo = /^https:\/\/github\.com\/([^/]+\/[^/]+)/i.exec(url);
    const name = label === '代码' && repo ? label + ' · ' + repo[1] : label;
    return `<a href="${h(url)}" target="_blank" rel="noopener">${h(name)}${icons('ExternalLink')}</a>`;
  }).join('');
}

function detail(p) {
  active = p;
  const links = paperLinks(p);
  dialog('文献详情', `<div data-id="${p.id}">
    <div class="tags"></div>
    <h2>${h(modelNames(p.title))}</h2>
    <p class="secondary">${h(p.authors)}</p>
    <p class="secondary">${h([p.date, ...p.orgs, ...p.categories].filter(Boolean).join(' · '))}</p>
    <div class="detailbuttons"></div>
    <div class="links">${links}<a id="exportNotes" href="/api/papers/${p.id}/highlights.md" download>${icons('FileDown')}导出笔记 Markdown</a></div>
    ${p.evidence?.length ? '<h3>研究线索</h3>'+evidenceLinks(p) : p.classics ? `<div class="links">收录于 ${p.classics.filter(repo => state.info.catalogs[repo]).map(repo =>
      `<a href="https://github.com/${h(repo)}" target="_blank" rel="noopener">${h(state.info.catalogs[repo])}${icons('ExternalLink')}</a>`).join('')}</div>` : ''}
    <div class="translator">
      ${button('translate', 'Languages', p.summary ? '翻译标题与摘要' : '翻译标题', 'class="outline"')}
      <div id="translationResult"></div>
    </div>
    ${p.summary ? `<h3>${p.kind === '论文' ? '摘要' : '来源简介'}</h3><p class="abstract">${h(p.summary)}</p>` : ''}
    <details class="passage"><summary>翻译论文段落</summary>
      <textarea id="passage" rows="4" maxlength="6000" placeholder="粘贴论文段落，最多 6000 个字符。段落译文仅在此处显示。"></textarea>
      ${button('translatePassage', 'Languages', '翻译段落', 'class="outline"')}
      <div id="passageResult"></div>
    </details>
    <p class="secondary" id="detailPath" hidden></p>
    <div class="links"><strong>阅读笔记</strong><a href="/write/${p.id}" target="_blank" rel="noopener">${icons('NotebookPen')}Markdown 编辑器</a>
      <a href="/write/${p.id}#study" target="_blank" rel="noopener">${icons('Sparkles')}AI 精读</a>
      <a href="/lab?ids=${p.id}" target="_blank" rel="noopener">${icons('ScanSearch')}论文对比</a></div>
    <textarea id="note" rows="4" maxlength="100000" placeholder="记录思路、实验结果或待跟进的问题…">${h(p.note)}</textarea>
    <div class="dialogfoot">${button('note', 'Check', '保存笔记', 'class="primary"')}</div>
  </div>`, 'detail');
  updateDetailControls(p);
  $('#passage').addEventListener('input', () => $('#passageResult').replaceChildren());
  const panel = $('#translationResult');
  api('papers/' + p.id + '/translation').then(result => {
    if (!panel.childElementCount) showTranslation(panel, result);
  });
}

function folders(p) {
  active = p;
  dialog('添加到分类', `<div id="choices">
    ${state.info.folders.map(f => `<label class="line"><input type="checkbox" value="${f.id}"
      ${p.folders.includes(f.id) ? 'checked' : ''}>${icons('Folder')}${h(f.name)}</label>`).join('')}
    </div><div class="line"><input id="folderName" maxlength="48" placeholder="新分类名称">
    ${button('addChoice', 'Plus', '新建')}</div>
    <div class="dialogfoot">${button('apply', 'Check', '保存分类', 'class="primary"')}</div>`, 'assign');
}

function folderEditor(f) {
  dialog(f ? '管理分类' : '新建分类', `<form id="folderForm" data-folder-id="${f?.id || ''}">
    <label>分类名称<input id="folderName" required maxlength="48" placeholder="输入分类名称" value="${h(f?.name)}"></label>
    <div class="dialogfoot">${f ? button('remove', 'Trash2', '删除分类', 'class="danger" type="button"') : ''}
      <button type="submit" class="primary">${f ? '保存' : '创建'}</button></div></form>`, 'folder');
  $('#folderName').focus();
}

async function chooseFocus() {
  const {chosen, affiliations} = await api('focus-options');
  const orgs = state.info.orgs.filter(o => o.enabled);
  const choice = (name, count) => `<label><input type="checkbox" value="${h(name)}"
    ${chosen.includes(name) ? 'checked' : ''}>${h(name)}${count ? `<small>${count} 篇</small>` : ''}</label>`;
  dialog('选择重点机构', `<div class="links"><strong>已追踪的机构与项目</strong>
    ${button('allFocus', '', '全选追踪项')}${button('clearFocus', '', '清空选择')}</div>
    <div id="focusList">${orgs.map(o => choice(o.name)).join('')}</div>
    ${affiliations.length ? `<h3>论文署名机构</h3>
      <input id="findAffiliation" type="search" placeholder="按署名查找，如 Stanford 或 Tsinghua" aria-label="搜索署名机构">
      <div id="affiliations">${affiliations.map(([name, count]) => choice(name, count)).join('')}</div>
      <p id="noAffiliation" class="secondary" hidden>文库中暂时没有匹配的署名机构</p>` : ''}
    <div class="dialogfoot">${button('close', '', '取消')}${button('saveFocus', 'Check', '保存选择', 'class="primary"')}</div>`, 'focus');
  if (affiliations.length) {
    $('#findAffiliation').oninput = event => {
      const query = event.target.value.trim().toLowerCase();
      for (const label of modal.querySelectorAll('#affiliations label')) {
        label.hidden = !label.querySelector('input').value.toLowerCase().includes(query);
      }
      $('#noAffiliation').hidden = !!$('#affiliations label:not([hidden])');
    };
  }
}

function orgManager() {
  dialog('管理追踪', `<p class="secondary">关闭追踪后，已收录的记录仍可检索。</p>` +
    state.info.orgs.map(o => `<div class="line">
      <div><a href="${h(o.home)}" target="_blank" rel="noopener">${h(o.name)}${icons('ArrowUpRight')}</a>
        <div class="secondary">${h(o.channels.join(' · '))}</div></div>
      <input class="toggle" type="checkbox" aria-label="追踪 ${h(o.name)}" data-org="${h(o.name)}" ${o.enabled ? 'checked' : ''}>
    </div>`).join(''), 'orgManager');
}

function settings() {
  const info = state.info;
  const issues = info.sources.filter(s => s.error);
  dialog('同步设置', `<label class="line">应用运行时每天 08:00 自动同步
      <input id="auto" class="toggle" type="checkbox" ${info.auto ? 'checked' : ''}></label>
    <div class="line"><div>本地 PDF 目录<p class="secondary">${h(info.path)}</p></div></div>
    <div class="line"><div>近 30 天论文回补<p class="secondary">每 5 天每个主题最多取最新 100 篇</p></div>
      ${button('backfill', 'RefreshCw', '开始回补', info.progress.running ? 'disabled' : '')}</div>
    <h3>来源状态 · ${issues.length} 个异常</h3>
    <div id="live-progress">${info.progress.running ? h($('#sync-state').textContent) : ''}</div>
    ${info.progress.fallback ? `<p>${h(info.progress.fallback)}</p>` : ''}
    <p class="secondary">${info.last ? '上次同步 ' + info.last.replace('T', ' ') : '首次同步完成后可查看各来源状态'}</p>
    ${info.sources.sort((a, b) => Number(!!b.error) - Number(!!a.error)).map(s =>
      `<div class="line"><div>${h(s.name)}${s.error ? `<p class="danger">${h(s.error)}</p>` : ''}</div>
      <span class="secondary">${s.error && !s.count ? '失败' : s.count + ' 条'}</span></div>`).join('')}`, 'settings');
}

function pop(el, body) {
  const rect = el.getBoundingClientRect();
  popup.innerHTML = body;
  popup.hidden = false;
  popup.style.left = Math.max(8, rect.right - popup.offsetWidth) + 'px';
  popup.style.top = (rect.bottom + popup.offsetHeight + 8 > innerHeight ?
    rect.top - popup.offsetHeight - 6 : rect.bottom + 6) + 'px';
}

function menu(el, p) {
  active = p;
  pop(el, button('detail', 'NotebookPen', '详情与笔记') +
    button('followPaper','Bookmark','关注更新') + feedback(p) + button('profile','Sparkles','兴趣画像') +
    button('assign', 'FolderPlus', '添加到分类') +
    button('read', 'BookOpenCheck', p.read ? '标为未读' : '标为已读') +
    (p.filename ? `<a href="/api/papers/${p.id}/pdf?save" download>${icons('FileDown')}另存为 PDF</a>` +
      button('reveal', 'FolderPlus', '打开所在文件夹') + button('removePdf', 'Trash2', '移除本地 PDF') : '') +
    button('link', 'ExternalLink', '查看原文'));
}

async function patchPaper(p, changes) {
  const payload = 'note' in changes ? {...changes, previous_note: p.note} : changes;
  await api('papers/' + p.id, payload);
  Object.assign(p, changes);
  await refresh();
  updateDetailControls(p);
}

async function saveDetailNote(p) {
  const editor = $('#note');
  const control = modal.querySelector('[data-action=note]');
  if (editor.readOnly) return;
  control.disabled = editor.readOnly = true;
  try {
    await patchPaper(p, {note: editor.value.trim() ? editor.value : ''});
    editor.value = p.note;
    toast('笔记已保存');
  } finally {
    control.disabled = editor.readOnly = false;
  }
}

async function download(p,upgrade=false) {
  if (downloading.has(p.id)) return;
  downloading.add(p.id);
  renderCards();
  toast('正在下载 PDF…');
  try {
    const data = await api('papers/' + p.id + '/download', {upgrade});
    Object.assign(p,data);
    toast('已下载到本地文库 · ' + p.filename);
    updateDetailControls(p);
  } finally {
    downloading.delete(p.id);
    await refresh();
  }
}

async function addChoice() {
  const name = $('#folderName').value.trim();
  if (!name) return;
  const data = await api('folders', {name});
  $('#choices').insertAdjacentHTML('beforeend',
    `<label class="line"><input type="checkbox" value="${data.id}" checked>${icons('Folder')}${h(name)}</label>`);
  $('#folderName').value = '';
  await refresh();
}

async function act(action, el, p) {
  if (p && (p.arxiv || ['论文','技术报告'].includes(p.kind)) &&
      (state.view==='online' || (state.q && state.view!=='notes')) &&
      (['detail','open','download','link','seeReferences'].includes(action) ||
        (action==='traceReview' && el.closest('article')) || (action==='save'&&!p.saved))) {
    api('interests',{action:'search_paper',pid:p.id}).catch(()=>{});
  }
  const entry = el.closest('[data-highlight]') || $('#entryText');
  const note = entry && p?.excerpts?.find(n => n.id === Number(entry.dataset.highlight));
  switch (action) {
    case 'toggleSummaries':
      autoSummary = !autoSummary;
      radarStorage.set('autoChineseSummary',autoSummary?'on':'off');
      if (autoSummary) {
        failedSummaries.clear();
        summaryProblem = '';
      }
      renderSummaryControls();
      scheduleSummaries();
      break;
    case 'retrySummaries':
      failedSummaries.clear();
      summaryProblem = '';
      renderSummaryControls();
      scheduleSummaries();
      break;
    case 'menu': document.body.classList.add('menu-open'); break;
    case 'lab': window.open('/lab','_blank','noopener'); break;
    case 'daily': window.location.assign('/daily'); break;
    case 'explore': window.location.assign('/explore'); break;
    case 'exploreQuery': window.location.assign('/explore#'+encodeURIComponent($('#query').value.trim())); break;
    case 'pickSettings': await pickSettings(); break;
    case 'profile': profileLimit=20; await showProfile(); break;
    case 'profileMore': profileLimit+=30; await showProfile(); break;
    case 'profileTerm': window.location.assign('/explore#'+encodeURIComponent(el.dataset.term)); break;
    case 'unpinInterest':
      await api('interests',{action:'unpin',q:el.dataset.term});
      await Promise.all([showProfile(),refresh(false)]);
      break;
    case 'feedback': {
      const value=+el.dataset.vote;
      await api('interests',{action:'vote',pid:+el.dataset.pid,value});
      await refresh(false);
      toast(value<0?'将减少同类推荐，可在兴趣画像中撤销':value?'已记录兴趣':'已撤销反馈');
      break;
    }
    case 'adjust': {
      const option=el.dataset.opt;
      if(option==='clear'&&!confirm('清空搜索、阅读和反馈记录？收藏、已读状态和笔记都会保留。'))break;
      const scroll=modal.scrollTop;
      await api('interests',{action:option,paused:el.dataset.paused==='true',id:+el.dataset.record});
      await Promise.all([showProfile(),refresh(false)]);
      modal.scrollTop=scroll;
      break;
    }
    case 'savePicks': {
      const topics = [...modal.querySelectorAll('.pickTopics :checked')].map(el=>el.value);
      const weights = Object.fromEntries([...modal.querySelectorAll('[data-weight]')].map(el=>[el.dataset.weight, +el.value]));
      await api('picks', {topics, weights, limit:+$('#pickLimit').value});
      modal.close();
      state.page = 0;
      await refresh();
      break;
    }
    case 'close': if (canCloseNote()) modal.close(); break;
    case 'editEntry': editEntry(p, note); break;
    case 'copyEntry':
      await navigator.clipboard.writeText([p.title + ' · 第 ' + note.page + ' 页',
        note.source, note.translation, note.comment].filter(Boolean).join('\n\n'));
      toast('已复制到剪贴板');
      break;
    case 'deleteEntry':
      if (!confirm('确认删除这处高亮、译文和批注？')) break;
      await api(`papers/${p.id}/highlights/${note.id}`, {delete: true, previous_comment: note.comment});
      await refresh();
      toast('已删除高亮');
      break;
    case 'saveEntry': {
      const editor = $('#entryText');
      const value = editor.value;
      if (el.disabled) break;
      el.disabled = editor.readOnly = true;
      try {
        if (note) {
          await api(`papers/${p.id}/highlights/${note.id}`, {comment: value, previous_comment: note.comment});
        } else {
          await api('papers/' + p.id, {note: value, previous_note: p.note});
        }
        if (editor.isConnected) modal.close();
        await refresh();
        toast('已保存');
      } finally {
        el.disabled = editor.readOnly = false;
      }
      break;
    }
    case 'settings': settings(); break;
    case 'translationSettings': location.assign('/settings?section=ai'); break;
    case 'preferences': location.assign('/settings'); break;
    case 'translate': await translateNow(p); break;
    case 'translatePassage': await translateNow(p, true); break;
    case 'orgManager': orgManager(); break;
    case 'chooseFocus': await chooseFocus(); break;
    case 'allFocus':
      for (const input of modal.querySelectorAll('#focusList input')) input.checked = true;
      break;
    case 'clearFocus':
      for (const input of modal.querySelectorAll('input[type=checkbox]')) input.checked = false;
      break;
    case 'saveFocus': {
      const focus = Array.from(modal.querySelectorAll('input:checked'), input => input.value);
      await api('settings', {focus});
      if (!focus.includes(state.filters.org)) state.filters.org = '';
      state.page = 0;
      modal.close();
      await refresh();
      break;
    }
    case 'section':
      state.filters.section = el.dataset.section;
      await firstPage();
      break;
    case 'researchPath': await changeResearch(el.dataset.path); break;
    case 'manageLists': manageLists(); break;
    case 'removeList': await editList(el.dataset.repo,'remove'); break;
    case 'openList':
      modal.close();
      resetFilters();
      state.filters.path='lists';
      state.filters.catalog=el.dataset.repo;
      state.sort='rank';
      await firstPage();
      break;
    case 'seeReferences': await changeResearch('references', el.dataset.seed); break;
    case 'traceReview': await traceReview(el,false); break;
    case 'removeTrace': await traceReview(el,true); break;
    case 'chooseModel':
      state.filters.model = state.filters.model === el.dataset.model ? '' : el.dataset.model;
      state.filters.relation = '';
      await firstPage();
      break;
    case 'expandBoard':
      boardExpanded = el.getAttribute('aria-expanded') !== 'true';
      renderHeading();
      break;
    case 'searchModel':
      try { sessionStorage.setItem('researchLookup',el.dataset.model); } catch {}
      location.assign('/explore#'+encodeURIComponent(el.dataset.model));
      break;
    case 'syncResearch':
    case 'syncClassics':
    case 'backfill':
    case 'sync': {
      const data = await api('sync', {backfill: action === 'backfill', classicsOnly: action === 'syncClassics',
        researchOnly:action === 'syncResearch'});
      modal.close();
      toast(data.started ? '已开始同步，可继续浏览' : '同步正在进行');
      await pollSync();
      break;
    }
    case 'scope':
      pop(el, button('local', 'Search', '本地检索') + button('exploreQuery','Globe','多源搜索') + button('online', 'Globe', 'arXiv 联网') + button('fulltext','Search','全文检索与问答') + button('desk','FolderPlus','批量整理与专题'));
      break;
    case 'fulltext':
    case 'desk': window.open('/desk?tab='+action+'&q='+encodeURIComponent($('#query').value),'_blank','noopener');break;
    case 'online':
    case 'local':
      state.scope = action;
      renderHeading();
      $('#query').focus();
      if (action === 'local') localSearch();
      break;
    case 'remote': await searchRemote(); break;
    case 'sort':
      pop(el, Object.entries(sortOptions()).map(([k, v]) => button('order', k === state.sort ? 'Check' : '', v, `data-sort="${k}"`)).join(''));
      break;
    case 'order': state.sort = el.dataset.sort; await firstPage(); break;
    case 'filter':
      $('#filters').hidden = !$('#filters').hidden;
      renderFilters();
      renderHeading();
      break;
    case 'list':
    case 'grid':
      state.grid = action === 'grid';
      radarStorage.set('layout', action);
      renderHeading();
      renderCards();
      break;
    case 'day':
    case 'week':
      state.week = action === 'week';
      renderHeading();
      await firstPage();
      break;
    case 'detail': detail(p); break;
    case 'more': menu(el, p); break;
    case 'download': await download(p); break;
    case 'followPaper':await api('desk/tracking',{id:p.id});toast('已关注 · 我的文库 → 文库工具 → 关注更新');break;
    case 'reveal': await api('desk/reveal/'+p.id,{});break;
    case 'removePdf':
      active = p;
      dialog('移除本地 PDF', `<p>移入文库回收站 ${h(p.filename)}？阅读笔记、收藏和分类仍会保留。</p>
        <div class="dialogfoot">${button('close', '', '取消')}${button('confirmPdf', 'Trash2', '确认移除', 'class="danger"')}</div>`, 'removePdf');
      break;
    case 'confirmPdf':
      await api('papers/' + p.id + '/remove-file', {});
      modal.close();
      await refresh();
      toast('已移入文库工具 → 回收站，磁盘原件保留');
      break;
    case 'open': window.open('/reader/' + p.id, '_blank', 'noopener'); break;
    case 'link': window.open(Object.keys(p.links)[0], '_blank', 'noopener'); break;
    case 'read': await patchPaper(p, {read: !p.read}); break;
    case 'save':
      await patchPaper(p, {saved: !p.saved});
      toast(p.saved ? '已添加到收藏' : '已取消收藏');
      break;
    case 'note': await saveDetailNote(p); break;
    case 'assign':
      if (modal.open && modal.dataset.mode === 'detail' && $('#note').value !== p.note) {
        if ($('#note').readOnly) return;
        await saveDetailNote(p);
        if (!modal.open || modal.dataset.mode !== 'detail' || p !== active) return;
      }
      folders(p);
      break;
    case 'addChoice': await addChoice(); break;
    case 'apply': {
      await addChoice();
      const ids = [...document.querySelectorAll('#choices input:checked')].map(c => +c.value);
      await patchPaper(p, {folders: ids});
      modal.close();
      toast('已更新分类');
      break;
    }
    case 'create': folderEditor(); break;
    case 'editFolder': {
      const id = Number(el.parentElement.querySelector('[data-folder]')?.dataset.folder || state.folder);
      folderEditor(state.info.folders.find(f => f.id === id));
      break;
    }
    case 'remove': {
      const id = Number($('#folderForm').dataset.folderId);
      dialog('删除分类', `<p>确认删除此分类？文献和本地 PDF 会保留。</p>
        <div class="dialogfoot">${button('close', '', '取消')}${button('confirmDelete', 'Trash2', '确认删除', `data-delete="${id}" class="danger"`)}</div>`, 'remove');
      break;
    }
    case 'confirmDelete':
      await api('folders', {id: +el.dataset.delete, remove: true});
      modal.close();
      if (state.folder === +el.dataset.delete) await navigate('library');
      else await refresh();
      break;
    case 'discover': await navigate('discover'); break;
    case 'reset':
      if (state.view === 'research') Object.assign(state.filters,defaultFilters());
      else state.filters = defaultFilters();
      await firstPage();
      break;
    case 'clear':
      if (state.view === 'research') await changeResearch(state.research.path);
      else { resetFilters(); await refresh(false); }
      break;
    case 'prev':
    case 'next':
      state.page += action === 'prev' ? -1 : 1;
      await refresh(false);
      window.scrollTo(0, 0);
      break;
  }
}

async function firstPage() {
  state.page = 0;
  await refresh(false);
}

function localSearch() {
  remoteRequest++;
  clearTimeout(searchTimer);
  if (state.view === 'online') {
    state.view = 'discover';
    state.ids = [];
  }
  state.q = $('#query').value.trim();
  return firstPage();
}

document.addEventListener('click', async event => {
  const el = event.target.closest('button');
  popup.hidden = true;
  if (event.target === $('#shade')) document.body.classList.remove('menu-open');
  if (!el) return;
  if ('tab' in el.dataset) {
    state.topic = el.dataset.tab;
    return firstPage();
  }
  if (el.dataset.view) return navigate(el.dataset.view);
  if (el.dataset.folder) return navigate('folder', +el.dataset.folder);
  const id = Number(el.closest('[data-id]')?.dataset.id);
  const paper = el.closest('dialog') ? active : state.results.find(p => p.id === id) || active;
  try {
    await act(el.dataset.action, el, paper);
  } catch (error) {
    toast(error.message || '操作失败，请重试');
  }
});

document.addEventListener('submit', async e => {
  e.preventDefault();
  if (e.target.id === 'addResearchList') return editList($('#repoName').value,'add');
  if (e.target.id === 'folderForm') {
    await api('folders', {name: $('#folderName').value, id: +e.target.dataset.folderId});
    modal.close();
    await refresh();
  } else if (e.target.id === 'pinInterest') {
    const submit = e.submitter;
    if (submit) submit.disabled = true;
    try {
      await api('interests',{action:'pin',q:$('#interestKeyword').value});
      await Promise.all([showProfile(),refresh(false)]);
      $('#interestKeyword').focus();
    } finally {
      if (submit) submit.disabled = false;
    }
  } else if (e.target.id === 'search') {
    if (state.scope === 'online') await searchRemote();
    else {await localSearch();learnQuery();}
  }
});

document.addEventListener('change', async e => {
  const el = e.target;
  if (el.dataset.field || el.id === 'pickOrg') {
    if (el.dataset.field === 'days') state.filters.start = state.filters.end = '';
    if (el.dataset.field === 'track') {
      state.filters.model = state.filters.relation = '';
      boardExpanded = false;
    }
    state.filters[el.dataset.field || 'org'] = el.type === 'checkbox' ? (el.checked ? '1' : '') : el.value;
    await firstPage();
  } else if (el.id === 'auto' || el.dataset.org) {
    try {
      await api('settings', el.id === 'auto' ? {auto: el.checked} : {org: el.dataset.org, enabled: el.checked});
      await refresh();
    } catch (err) {
      el.checked = !el.checked;
      throw err;
    }
  }
});

let learnTimer;
function learnQuery(){
  clearTimeout(learnTimer);
  if(state.scope!=='local'||!state.q||!['discover','today','personal','focus','classics','orgs','research'].includes(state.view))return;
  return api('interests',{action:'search',q:state.q}).catch(()=>{});
}
$('#query').addEventListener('input', () => {
  clearTimeout(learnTimer);
  if(state.scope==='local')learnTimer=setTimeout(learnQuery,2000);
  clearTimeout(searchTimer);
  if (state.scope === 'local' || !$('#query').value.trim()) searchTimer = setTimeout(localSearch, 180);
});
document.addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target.matches('#note,#entryText')) {
    e.preventDefault();
    modal.querySelector('[data-action=note],[data-action=saveEntry]').click();
  }
  if (e.key === 'Escape') {
    popup.hidden = true;
    document.body.classList.remove('menu-open');
  }
  if (e.key === 'Enter' && e.target.id === 'folderName' && modal.dataset.mode === 'assign') addChoice();
  if (e.key === '/' && !modal.open && !e.target.matches('input,textarea')) {
    e.preventDefault();
    $('#query').focus();
  }
});
function unsavedNote() {
  const editor = $('#entryText');
  if (editor) return editor.value !== editor.defaultValue;
  return $('#note') && $('#note').value !== active.note;
}
function canCloseNote() {
  return !unsavedNote() || confirm('有未保存的修改，确认放弃？');
}
modal.addEventListener('cancel', e => {
  if (!canCloseNote()) e.preventDefault();
});
window.addEventListener('beforeunload', e => {
  if (modal.open && unsavedNote()) {
    e.preventDefault();
    e.returnValue = true;
  }
});
window.addEventListener('scroll', () => popup.hidden = true, {passive: true});
document.addEventListener('visibilitychange', async () => {
  if (document.hidden || !modal.open && !state.results.some(p => p.filename) && state.view !== 'notes') return;
  await refresh();
  if (modal.open && modal.dataset.mode === 'detail') {
    const updated = state.results.find(p => p.id === active.id);
    if (updated) {
      const dirty = $('#note').value !== active.note;
      const note = dirty ? active.note : updated.note;
      if (!dirty) $('#note').value = note;
      updateDetailControls(Object.assign(active, updated, {note}));
    }
  }
});
modal.addEventListener('close', () => {
  document.body.append($('#toast'));
  modal.replaceChildren();
});
document.querySelectorAll('[data-icon]').forEach(el => el.insertAdjacentHTML('afterbegin', icons(el.dataset.icon)));
const initialParams = new URLSearchParams(location.search);
if (['today', 'personal', 'focus', 'notes', 'discover', 'classics','research'].includes(initialParams.get('view'))) state.view = initialParams.get('view');
if (initialParams.get('sort') === 'similar' && state.view !== 'notes') state.sort = 'similar';
state.q = initialParams.get('q')?.slice(0, 300) || '';
$('#query').value = state.q;
if (document.body.dataset.welcome && !location.search) location.replace('/settings?welcome=1');
else {
  refresh().then(()=>{
    if(initialParams.get('panel')==='sync')settings();
    if(initialParams.get('panel')==='picks')pickSettings();
    const pid=initialParams.get('paper');
    if(/^\d+$/.test(pid))api('papers/'+pid).then(detail);
  });
}
