'use strict';
const cloudPath = endpoint+'/cloud';
async function guarded(button, action) {
  const nodes=[...button.childNodes];
  button.disabled=true;
  button.textContent='处理中…';
  try {return await action();}
  finally {button.disabled=false;button.replaceChildren(...nodes);}
}
function cloudPanel(data) {
  show('飞书云文档', `<p class="muted">仅手动发布。单独一行写入 &lt;!-- private --&gt;，此标记及之后的内容只留在本机。
    已保存的笔记会按下方预览上传，另附原文链接。</p>
    ${data.ready?'':'<p>首次使用请在设置中心连接飞书应用。保存后可回到这里继续发布。</p><button id="setApp">连接飞书并查看教程</button>'}
    ${data.url?`<div class="line"><a href="${h(data.url)}" rel="noopener" target="_blank">打开已绑定的文档 ↗</a>
      <small>${!data.complete?'上次发布未完成':data.changed?'本地有修改':'本地无新修改'}</small></div>`:''}
    <details open><summary>发布预览${data.private?' · 已隐藏私密部分':''}</summary>
    <article class="md" id="cloudPreview"></article></details>
    <div id="cloudActions"></div>`);
  render($('#cloudPreview'),data.content);
  if(!data.ready) {
    $('#setApp').onclick=()=>promptSetup('feishu');
    return;
  }
  $('#cloudActions').insertAdjacentHTML('beforebegin',`<details><summary>从其他飞书文档导入</summary>
    <div class="line"><input type="url" id="docUrl" placeholder="粘贴 /docx/ 或 /wiki/ 链接">
      <button id="importDoc">预览导入</button></div></details>`);
  $('#importDoc').onclick=e=>guarded(e.currentTarget,async ()=>{
    const {text}=await api(endpoint+'/import',{url:$('#docUrl').value});
    show('导入为 Markdown 草稿', '<textarea rows="14" id="incoming"></textarea><button id="adopt">追加到笔记末尾</button>');
    $('#incoming').value=text;
    $('#adopt').onclick=()=>{
      panel.close(); editor.setSelectionRange(editor.value.length,editor.value.length);
      insert('\n\n'+$('#incoming').value);
    };
  });
  if(data.url) return linkedActions(data);
  const actions=$('#cloudActions');
  actions.innerHTML=`<label>文档名称<div class="line"><input id="documentTitle" maxlength="240" placeholder="${h(data.title)}">
    <button id="dateTitle">用今天日期</button></div></label>
    <div class="line"><button id="chooseWiki">选择知识库</button>
    <button id="chooseFolder">选择云空间文件夹</button></div><div id="tree"></div>`;
  $('#dateTitle').onclick=()=>$('#documentTitle').value=data.today;
  $('#chooseWiki').onclick=e=>guarded(e.currentTarget,()=>browse([{name:'知识库',type:'wiki'}]));
  $('#chooseFolder').onclick=e=>guarded(e.currentTarget,()=>browse([{name:'云空间',type:'folder'}]));
  let generation=0;
  async function browse(path) {
    const target=path.at(-1), token=++generation;
    const tree=$('#tree');
    tree.textContent='加载中…';
    const {items}=await api('feishu/targets',target);
    if(token!==generation || !tree.isConnected)return;
    tree.innerHTML=`<p>${path.map(t=>h(t.name)).join(' / ')}</p>
      <div class="line">${path.length>1?'<button id="up">上一级</button><button class="primary" id="publish">发布到这里</button>':''}</div>
      ${items.map((v,i)=>`<button data-dir="${i}">${h(v.name)} ›</button>`).join('')||'<small>没有可见子目录</small>'}`;
    tree.querySelectorAll('[data-dir]').forEach(b=>b.onclick=()=>browse([...path,items[+b.dataset.dir]]));
    if(path.length===1)return;
    $('#up').onclick=()=>browse(path.slice(0,-1));
    $('#publish').onclick=e=>guarded(e.currentTarget,async ()=>{
      if(!confirm('确认把预览内容发布到 '+path.map(t=>t.name).join(' / ')+'？'))return;
      cloudPanel(await api(endpoint+'/publish',{...target,stamp:data.stamp,documentTitle:$('#documentTitle').value.trim()}));
    });
  }
}
function linkedActions(data) {
  $('#cloudActions').innerHTML=`<div class="line"><button id="unlink">取消关联</button>
    ${data.complete?'<button id="bitable">多维表格索引</button>':''}
    <button class="primary" id="review">比较并同步</button></div>`;
  if(data.complete) $('#bitable').onclick=e=>guarded(e.currentTarget,indexPanel);
  $('#unlink').onclick=e=>guarded(e.currentTarget,async ()=>{
    if(confirm('仅解除本地关联？云文档会保留。'))
      cloudPanel(await api(endpoint+'/reconcile',{action:'unlink',url:data.url}));
  });
  $('#review').onclick=e=>guarded(e.currentTarget,async ()=>{
    const diff=await api(endpoint+'/reconcile',{action:'review'});
    const conflict=diff.remoteChanged && diff.localChanged;
    show(conflict?'本地与飞书均已修改':'比较同步区域',`
      <p class="muted">同步区域之外的内容保持原样。请核对转换后的格式。${conflict?'请在下方手动合并，避免覆盖任一侧的修改。':''}</p>
      <label>本地公开部分 · ${diff.localChanged?'有修改':'无修改'}<textarea id="localVersion" rows="5" readonly></textarea></label>
      <label>飞书同步区域 · ${diff.remoteChanged?'有修改':'无修改'}<textarea id="remoteVersion" rows="5" readonly></textarea></label>
      ${diff.remoteChanged?`<label>合并结果（可编辑，保存时自动保留私密部分）<textarea id="combined" rows="7"></textarea></label>
      <button id="mergeCloud" class="primary">保存到本地，暂不上传</button>`:
        diff.localChanged?'<button id="updateCloud" class="primary">增量更新飞书</button>':'两端均无新修改'}`);
    $('#localVersion').value=diff.local;
    $('#remoteVersion').value=diff.remote;
    if(diff.remoteChanged){
      $('#combined').value=conflict?diff.local+'\n\n'+diff.remote:diff.remote;
      $('#mergeCloud').onclick=evt=>guarded(evt.currentTarget,async ()=>{
        if(!confirm('使用合并结果更新笔记？原文会保存在历史版本中。'))return;
        await api(endpoint+'/reconcile',{action:'merge',stamp:diff.stamp,content:$('#combined').value});
        const fresh=await api(endpoint+'/highlights?include_note=1');
        if(editor.value===saved) { editor.value=saved=fresh.note; update(); }
        panel.close(); notice('已合并到本地。需要回传时请再次比较并同步。');
      });
    } else if(diff.localChanged) {
      $('#updateCloud').onclick=evt=>guarded(evt.currentTarget,async ()=>{
        const result=await api(endpoint+'/reconcile',{action:'push',stamp:diff.stamp});
        cloudPanel(result); notice('飞书同步区域已更新');
      });
    }
  });
}
$('#cloud').onclick=e=>guarded(e.currentTarget,async ()=>{
  await save();
  cloudPanel(await api(cloudPath));
});

window.addEventListener('settings-updated',async()=>{
  if(panel.open && $('#setApp'))cloudPanel(await api(cloudPath));
});

async function indexPanel() {
  const data=await api(endpoint+'/index');
  show('多维表格索引', `<p class="muted">粘贴多维表格链接。首次可在其中新建 PaperRadar 数据表。使用现有数据表时，请提供下列同名文本列。按笔记链接新增或更新一行。</p>
    <input id="tableUrl" type="url" placeholder="https://…feishu.cn/base/…?table=…" value="${h(data.url)}">
    <label><input type="checkbox" id="createTable">在此多维表格中新建数据表</label>
    <div class="md">${Object.entries(data.fields).map(([k,v])=>`<p><strong>${h(k)}</strong>　${h(v)}</p>`).join('')}</div>
    <button class="primary" id="sendRow">写入索引</button>`);
  $('#sendRow').onclick=e=>guarded(e.currentTarget,async ()=>{
    const result=await api(endpoint+'/index',{url:$('#tableUrl').value,create:$('#createTable').checked,stamp:data.stamp});
    show(result.updated?'索引已更新':'已新增索引',`<a href="${h(result.url)}" target="_blank" rel="noopener">打开多维表格 ↗</a>`);
  });
}
