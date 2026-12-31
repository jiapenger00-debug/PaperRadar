'use strict';
const params=new URLSearchParams(location.search);
const wizard=params.has('welcome');
const returning=params.has('return');
const groups={
  general:['SlidersHorizontal','基础设置','选择你关注的研究方向','根据偏好调整今日精选。检索、PDF 阅读、收藏和笔记可以直接使用。'],
  ai:['Sparkles','AI 服务与术语','配置翻译和论文精读','模型会收到待处理的原文与术语表。调用可能产生费用，暂时不需要时可以跳过。'],
  feishu:['Send','飞书云文档','连接飞书云文档','把审核过的笔记发到指定知识库或云空间。保留在本机的笔记无需配置飞书。'],
  done:['CircleCheck','完成','准备开始阅读','首次同步需要一些时间。你可以随时在文库左下角的设置中心继续配置。'],
  data:['HardDrive','数据与版本','备份你的文库','备份含数据库、PDF 和笔记图片，可能包含私密笔记、飞书链接等个人信息。请妥善保管。']
};
const order=wizard?['general','ai','feishu','done']:['general','ai','feishu','data'];
let section=order.includes(params.get('section'))?params.get('section'):order[0];
const icon=n=>`<svg aria-hidden="true"><use href="/static/icons.svg#${n}"/></svg>`;
const button=(id,label)=>`<button type="button" id="${id}">${label}</button>`;
const outside=(url,label)=>`<a target="_blank" rel="noopener noreferrer" href="${h(url)}">${h(label)} ↗</a>`;
const mark=value=>value?'checked':'';
let general,model,daily,changed=false,working=false;
let network='未检测', lastTest='',dest;
const keys={minimax:'https://platform.minimax.cn/console/keys',minimax_io:'https://platform.minimax.io/console/keys',
  deepseek:'https://platform.deepseek.com/api_keys',openai:'https://platform.openai.com/api-keys'};
const active=()=>model.providers[model.provider];
function chips(id,names,chosen) {
  return `<div class="chips" id="${id}">${names.map(n=>`<label><input value="${h(n)}" type="checkbox" ${mark(chosen.includes(n))}>${h(n)}</label>`).join('')}</div>`;
}
function selected(group) {
  return [...document.querySelectorAll('#'+group+' input:checked')].map(el=>el.value);
}
function report(id,text,ok) {
  const result=$('#'+id);
  if(!result)return;
  result.textContent=text;
  if(ok===undefined)delete result.dataset.ok;
  else result.dataset.ok=ok;
}
async function check(el,id,fn) {
  el.disabled=true;
  report(id,'正在检测…');
  try {report(id,await fn(),true);}
  catch(e){report(id,e.message,false);}
  finally {el.disabled=false;}
}
async function load() {
  [general,model,daily]=await Promise.all([api('preferences'),api('translation'),api('daily')]);
  paint();
}
function paint() {
  changed=false;
  const index=order.indexOf(section);
  const info=groups[section];
  $('#title').textContent=wizard?'欢迎使用 PaperRadar':'设置中心';
  $('#leave').textContent=wizard?'跳过向导，直接使用':returning?'返回原页面':'返回文库';
  $('#sections').innerHTML=order.map((key,i)=>`<button type="button" aria-current="${key===section}" data-group="${key}">
    ${wizard?`<i>${i+1}</i>`:icon(groups[key][0])}${groups[key][1]}</button>`).join('');
  $('#sections').querySelectorAll('button').forEach(b=>b.onclick=()=>go(b.dataset.group));
  $('#railFoot').innerHTML=wizard?'<p>无需注册即可使用本地文库。<br>AI 和飞书服务均为选配。</p>':
    `<a href="/daily">${icon('CalendarDays')}每日论文学习</a>
    <a href="/?view=today&panel=picks">${icon('Radar')}推荐偏好</a>
    <a href="/?panel=sync">${icon('RefreshCw')}同步与来源</a>
    <a href="/settings?welcome=1">${icon('CircleHelp')}重新打开向导</a>`;
  $('#stage').textContent=wizard?`STEP 0${index+1}  /  04`:'PAPERRADAR  /  '+info[1];
  $('#sectionTitle').textContent=info[2];
  $('#lead').textContent=info[3];
  $('#bottom').innerHTML=section==='data'?'':`${wizard&&index>0?button('back','上一步'):''}
    ${wizard&&['ai','feishu'].includes(section)?button('skip','暂时跳过'):''}
    <button id="saveSettings" class="primary" type="submit">${section==='done'?'进入文库':wizard?'保存并继续':returning?'保存并返回':'保存设置'}</button>`;
  if($('#back'))$('#back').onclick=()=>go(order[index-1]);
  if($('#skip'))$('#skip').onclick=()=>go(order[index+1]);
  $('#page').setAttribute('aria-busy','false');
  $('#page').scrollIntoView({block:'nearest'});
  ({general:basePanel,ai:aiPanel,feishu:cloudSettings,done:summary,data:dataPanel})[section]();
}
function go(key) {
  if(working||key===section)return;
  if(changed&&!confirm('离开会放弃本页尚未保存的设置，继续？'))return;
  section=key;
  params.set('section',section);
  history.replaceState(null,'','/settings?'+params);
  paint();
}
function basePanel() {
  $('#fields').innerHTML=`
    <div><strong>研究方向</strong>${chips('topics',general.topics,general.selected)}</div>
    <details><summary id="orgSummary"></summary><div class="row">${button('all','全选')}${button('none','清空')}</div>
      ${chips('orgs',general.orgs,general.focus)}</details>
    <div class="inline"><label>新下载的 PDF 存放在<input id="folderPath" value="${h(general.folder)}"></label>${button('resetFolder','恢复默认')}</div>
    <label class="check"><input id="autoSync" type="checkbox" ${mark(general.auto)}>每天 08:00 起自动同步新论文<small>已有 PDF 留在原目录。更改下载目录只影响新文件。</small></label>
    <div><div class="inline"><label>网络代理 · 可选<input type="text" id="proxy" value="${h(general.proxy)}" placeholder="留空使用系统网络" ${general.envProxy?'disabled':''}></label>
      ${button('checkNetwork','检测连接')}</div>
      <small>${general.envProxy?'已使用系统环境变量 RADAR_PROXY。':'例如 http://127.0.0.1:7982，供论文来源和模型请求使用。'}</small>
      <output id="network" aria-live="polite">${h(network)}</output></div>
    <div class="hint">点击右上角的外观图标，可切换浅色、深色或跟随系统。</div>`;
  function updateCount() {$('#orgSummary').textContent='优先关注的机构 · 已选 '+selected('orgs').length+' 家';}
  updateCount();
  $('#orgs').onchange=updateCount;
  for(const id of ['all','none'])$('#'+id).onclick=()=>{
    document.querySelectorAll('#orgs input').forEach(el=>el.checked=id==='all');changed=true;updateCount();
  };
  $('#resetFolder').onclick=()=>{$('#folderPath').value=general.defaultFolder;changed=true;};
  $('#proxy').oninput=()=>{network='未检测';report('network',network);};
  $('#checkNetwork').onclick=e=>check(e.currentTarget,'network',async()=>{
    const proxy=$('#proxy').value;
    network='连接未通过';
    await api('preferences/network',{proxy});
    if($('#proxy')?.value===proxy)network='arXiv 可连接';
    return network;
  });
  if(wizard && network==='未检测')$('#checkNetwork').click();
}
function aiPanel() {
  const suggested=wizard&&!Object.values(model.providers).some(v=>v.configured)?'minimax':model.provider;
  $('#fields').innerHTML=`
    <div class="two"><label>模型服务<select id="provider">${Object.entries(model.providers).map(([k,p])=>
      `<option value="${k}" ${suggested===k?'selected':''}>${h(p.label)}${p.configured?' · 已配置':''}</option>`).join('')}</select></label>
    <label>模型名称<input id="modelName" maxlength="120" required></label></div>
    <label id="customRow" hidden>服务地址<input type="url" id="endpoint" placeholder="https://example.com/v1"><small>仅限可信 HTTPS 地址。不同地址分别保存密钥。</small></label>
    <div><div class="splitrow"><label for="key">API Key</label><span id="keyLink"></span></div>
      <input type="password" autocomplete="new-password" id="key"><small id="keyStatus"></small></div>
    <div class="group">
      <label class="check" ${model.secure?'':'hidden'}><input type="checkbox" id="remember" ${mark(model.secure)}>使用 Windows 凭据管理器保存到本机</label>
      <label class="check" id="removeRow" hidden><input type="checkbox" id="removeKey">移除此服务在 PaperRadar 保存的密钥</label>
      <div class="row">${button('testAI','测试模型连接')}<output id="aiResult" aria-live="polite"></output></div>
      <small>测试只发送一条简短的 JSON 请求，可能产生少量费用。临时密钥退出服务后失效。</small>
    </div>
    <div id="fallbackGroup" class="group">
      <label class="check"><input type="checkbox" id="fallback" ${mark(model.fallback)}>MiniMax 请求失败时尝试 DeepSeek</label>
      <div id="backupRow"><div class="inline"><label>DeepSeek 备用密钥<input type="password" id="backupKey" autocomplete="new-password" placeholder="${model.providers.deepseek.configured?'已配置，留空继续使用':'输入 DeepSeek API Key'}"></label>${button('testBackup','测试备用模型')}</div>
      <small>启用后，同一段原文可能发给 DeepSeek。${outside(keys.deepseek,'获取备用密钥')}</small><output id="backupResult"></output></div>
    </div>
    <details><summary>翻译与专业术语</summary><div class="splitrow"><strong>每行一组英文 = 中文</strong>${button('defaults','恢复默认')}</div>
      <textarea rows="9" maxlength="20000" spellcheck="false" id="terms">${h(model.terms)}</textarea></details>`;
  function providerChanged() {
    const key=$('#provider').value, p=model.providers[key];
    $('#modelName').value=p.model;
    $('#key').value='';
    $('#key').placeholder=p.configured?'已配置，留空继续使用':'输入 API Key';
    $('#keyLink').innerHTML=keys[key]?outside(keys[key],'获取 API Key'):'';
    $('#keyStatus').textContent=p.temporary?'当前使用会话密钥':p.managed?'已保存到 Windows 凭据管理器':
      p.configured?'已从环境变量或 .env 读取密钥':p.env?'也可在 .env 设置 '+p.env:'请使用此服务专属的密钥';
    $('#removeRow').hidden=!(p.temporary||p.managed);
    $('#removeKey').checked=false;
    $('#customRow').hidden=key!=='custom';
    $('#endpoint').value=p.endpoint;
    $('#endpoint').required=key==='custom';
    $('#fallbackGroup').hidden=!['minimax','minimax_io'].includes(key);
    $('#backupRow').hidden=!$('#fallback').checked;
    $('#backupKey').value='';
    report('aiResult','');
    report('backupResult','');
  }
  $('#provider').onchange=providerChanged;
  $('#fallback').onchange=()=>$('#backupRow').hidden=!$('#fallback').checked;
  $('#defaults').onclick=()=>{changed=true;$('#terms').value=model.defaults;};
  for(const id of ['testAI','testBackup'])$('#'+id).onclick=e=>check(e.currentTarget,id==='testAI'?'aiResult':'backupResult',async()=>{
    const data=aiValues(id==='testBackup');
    await api('translation/test',data);
    lastTest=data.provider;
    return '连接成功 · '+data.model;
  });
  providerChanged();
}
function aiValues(backup=false) {
  const provider=backup?'deepseek':$('#provider').value;
  const remove=!backup&&$('#removeKey').checked;
  const data={provider,model:backup?model.providers.deepseek.model:$('#modelName').value.trim(),
    key:$(backup?'#backupKey':'#key').value.trim(),remember:$('#remember').checked,terms:$('#terms').value,
    endpoint:provider==='custom'?$('#endpoint').value.trim():'',fallback:$('#fallback').checked,
    forget:remove,removeSaved:remove&&model.providers[provider].managed,backupOnly:backup};
  if(remove&&data.key)throw Error('请在更新密钥和移除密钥之间选择一项');
  return data;
}
function cloudSettings() {
  dest=daily.config.target;
  $('#fields').innerHTML=`
    <div class="hint">${daily.ready?'已配置飞书应用，可以检查可访问的知识库。':'没有飞书应用也能使用本地阅读和笔记功能。'}</div>
    <details ${daily.ready?'':'open'}><summary>如何获取飞书应用凭据</summary>
      <ol><li>打开${outside('https://open.feishu.cn/app','飞书开发者后台')}，创建企业自建应用。</li>
      <li>在权限管理中申请知识库读取、节点创建、云文档读写与素材上传权限。使用云空间还需要文件夹访问权限。</li>
      <li>创建并发布版本，按组织要求完成审批。在目标知识库或文件夹为应用授予编辑权限。</li>
      <li>在「凭证与基础信息」中复制 App ID 与 App Secret，粘贴到下方。</li></ol>
    </details>
    <div class="group" ${daily.ready&&!daily.managed?'hidden':''}>
      <div class="two"><label>App ID<input id="appId" placeholder="cli_…" autocomplete="off"></label>
      <label>App Secret<input type="password" id="appSecret" autocomplete="new-password" placeholder="${daily.managed?'留空保持现有配置':'输入应用密钥'}"></label></div>
      <small>${model.secure?'保存到 Windows 凭据管理器。':'凭据将以明文保存在本机 .env，请勿分享。'}测试时只读取可见知识库，不会新建文档。</small>
    </div>
    ${daily.ready&&!daily.managed?'<small>当前凭据来自环境变量或本机配置文件，如需修改请更新原文件。</small>':''}
    <div class="row">${button('testCloud','测试飞书连接')}<output id="cloudResult" aria-live="polite"></output></div>
    <div class="group"><strong>每日论文学习的发布位置</strong><p class="muted" id="destination"></p>
    <div class="row">${button('chooseWiki','选择知识库')}${button('chooseFolder','选择云空间文件夹')}</div>
    <small>首次使用先保存凭据，再选择目录。定时计划默认关闭，可在「每日论文学习」中单独开启。</small></div>
    ${daily.managed?button('forgetFeishu','移除本机保存的飞书凭据'):''}`;
  $('#destination').textContent=dest?.label||'暂未选择';
  $('#testCloud').onclick=e=>check(e.currentTarget,'cloudResult',async()=>{
    const res=await api('feishu/test',pair());
    return '连接成功 · 可见 '+res.spaces+' 个知识库。写权限以发布时为准。';
  });
  for(const [id,name,type] of [['chooseWiki','知识库','wiki'],['chooseFolder','云空间','folder']]){
    $('#'+id).onclick=async()=>{
      if(await savePair())changed=false;
      if(!daily.ready)throw Error('请先填写 App ID 和 App Secret');
      await browse([{name,type}]);
    };
  }
  if($('#forgetFeishu'))$('#forgetFeishu').onclick=async()=>{
    if(daily.config.enabled&&daily.config.mode==='auto')throw Error('请先关闭每日自动发布');
    if(!confirm('移除本机凭据？飞书上的文档会保留。'))return;
    await api('feishu/config',{removeSaved:true});
    await load();
  };
}
function pair() {return {app:$('#appId').value.trim(),secret:$('#appSecret').value.trim(),remember:model.secure};}
async function savePair() {
  const data=pair();
  if(!data.app&&!data.secret)return false;
  if(!data.app||!data.secret)throw Error('请同时填写 App ID 和 App Secret');
  if(daily.config.enabled&&daily.config.mode==='auto')throw Error('请先关闭每日自动发布再更换凭据');
  if(!confirm('保存飞书应用凭据到'+(data.remember?' Windows 凭据管理器':'本机明文 .env 文件')+'？'))throw Error('已取消保存');
  await api('feishu/config',data);
  daily=await api('daily');
  $('#appId').value=$('#appSecret').value='';
  notice('飞书配置已保存');
  return true;
}
let directoryRequest=0;
async function browse(path) {
  const seq=++directoryRequest, node=path.at(-1),label=path.map(n=>n.name).join(' / ');
  show('选择飞书位置',`<p>${h(label)}</p>${path.length>1?'<div class="line">'+button('up','上一级')+button('useHere','使用此位置')+'</div>':''}<div id="tree">读取中…</div>`);
  if(path.length>1) {
    $('#up').onclick=()=>browse(path.slice(0,-1));
    $('#useHere').onclick=()=>{
      dest={label,type:node.type,token:node.token,space:node.space||''};
      $('#destination').textContent=label;
      changed=true;panel.close();
    };
  }
  const {items}=await api('feishu/targets',node);
  if(directoryRequest!==seq||!$('#tree'))return;
  $('#tree').innerHTML=items.map((it,i)=>`<button data-dir="${i}">${h(it.name)} ›</button>`).join('')||'没有可见子目录';
  $('#tree').querySelectorAll('button').forEach(b=>b.onclick=()=>browse([...path,items[+b.dataset.dir]]));
}
function summary() {
  const current=active();
  const rows=[['Library','本地文库','已就绪'],['Globe','网络检测',network],
    ['Sparkles','AI 服务',current.configured?current.label+(lastTest===model.provider?' · 测试通过':' · 已配置'):'未配置，可稍后开启'],
    ['Send','飞书',daily.ready?daily.config.target?.label||'已配置，未选目录':'未配置，可稍后开启'],
    ['CalendarDays','定时精读',daily.config.enabled?daily.config.time:'未开启']];
  $('#fields').innerHTML=rows.map(([name,label,text])=>`<div class="summaryRow">${icon(name)}<strong>${label}</strong><small>${h(text)}</small></div>`).join('');
}
function dataPanel() {
  $('#fields').innerHTML=`<div><strong>下载文库备份</strong><small>包含全部个人笔记及私密部分。不包含 .env 或 Windows 凭据。请仅恢复自己导出的备份。恢复时创建独立副本，保留原文库。备份中的定时精读已关闭。</small></div>
    <div>${button('backup','下载 ZIP 备份')} ${button('restore','恢复独立副本')}</div>
    <input id="restoreFile" type="file" accept=".zip" hidden><output id="restoreResult"></output>
    <div class="hint">PaperRadar v${h(general.version)}　${outside('https://github.com/jiapenger00-debug/PaperRadar/releases/latest','查看最新版')}</div>
    <small>升级时退出托盘中的程序，在原目录替换 EXE。请保留 data 文件夹和本机 .env。</small>`;
  $('#restore').onclick=()=>$('#restoreFile').click();
  $('#restoreFile').onchange=async e=>{
    const file=e.target.files[0];e.target.value='';
    if(!file||!confirm('只恢复自己生成的可信备份。将校验并新建独立副本，自动同步与推送将关闭。'))return;
    const body=new FormData();body.append('file',file);
    $('#restore').disabled=true;
    const output=$('#restoreResult');
    output.textContent='正在校验备份…';
    try{
      const r=await fetch('/api/preferences/restore',{method:'POST',headers:{'X-Radar':'1'},body});
      const d=await r.json();
      output.textContent=r.ok?'已恢复 '+d.count+' 份 PDF 到 '+d.folder+'。'+(d.desktop?'请退出当前托盘程序，再打开副本中的 PaperRadar.exe。':'请将 RADAR_DATA 指向副本的 data 目录后启动。'):d.error;
    }finally{$('#restore').disabled=false}
  };
  $('#backup').onclick=async e=>{
    const b=e.currentTarget;b.disabled=true;b.textContent='正在打包…';
    try {
      const res=await fetch('/api/preferences/backup',{method:'POST',body:'{}',headers:{'X-Radar':'1','Content-Type':'application/json'}});
      if(!res.ok)throw Error((await res.json()).error || '备份失败，请检查磁盘可用空间');
      const a=document.createElement('a');
      a.href=URL.createObjectURL(await res.blob());a.download='PaperRadar-'+daily.today+'.zip';a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),60000);
    } catch(err) {
      $('#restoreResult').textContent=err.message;
    } finally {b.disabled=false;b.textContent='下载 ZIP 备份';}
  };
}
async function leave() {
  if(general.welcome)await api('preferences',{finish:true});
  if(returning){
    if('BroadcastChannel' in window){
      const channel=new BroadcastChannel('paperRadar.preferences');
      channel.postMessage('updated');channel.close();
    }
    window.close();
    notice('已保存，可以回到原页面');
  }else location.replace('/');
}
$('#leave').onclick=e=>{
  e.preventDefault();
  if(working||!general)return;
  if(!changed||confirm('离开会放弃本页尚未保存的设置，继续？'))leave();
};
$('#settingsForm').oninput=()=>{
  changed=true;
  if(section==='ai'){lastTest='';report('aiResult','');report('backupResult','');}
};
$('#settingsForm').onsubmit=async e=>{
  e.preventDefault();
  if(working)return;
  working=true;
  const save=$('#saveSettings');
  save.disabled=true;
  try {
    if(section==='done')return await leave();
    if(section==='general'){
      general=await api('preferences',{topics:selected('topics'),focus:selected('orgs'),
        folder:$('#folderPath').value.trim(),proxy:$('#proxy').value.trim(),auto:$('#autoSync').checked});
    }else if(section==='ai'){
      const data=aiValues();
      if(data.fallback&&['minimax','minimax_io'].includes(data.provider)){
        const extra=aiValues(true);
        if(!extra.key&&!model.providers.deepseek.configured)throw Error('请填写备用密钥，或取消 DeepSeek 兜底');
        if(extra.key)await api('translation',extra);
      }
      model=await api('translation',data);
    }else if(section==='feishu'){
      await savePair();
      if(JSON.stringify(dest)!==JSON.stringify(daily.config.target)){
        if(daily.config.enabled&&daily.config.mode==='auto')throw Error('请先关闭每日自动发布再修改发布位置');
        const latest=await api('daily');
        if(JSON.stringify(latest.config)!==JSON.stringify(daily.config))throw Error('计划已更新，请刷新后重选');
        daily=await api('daily',{...latest.config,target:dest});
      }
    }
    changed=false;
    if(wizard)section=order[order.indexOf(section)+1];
    else if(returning)return await leave();
    else notice('设置已保存');
    paint();
  }finally{working=false;save.disabled=false;}
};
load();
