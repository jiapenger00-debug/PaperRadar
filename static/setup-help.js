'use strict';
// Open configuration separately so the current paper, PDF position and draft survive.
function promptSetup(section) {
  if(document.querySelector('#setupHelp'))return;
  const ai=section==='ai';
  const box=document.createElement('dialog');
  box.id='setupHelp';
  box.innerHTML='<strong></strong><p></p><div><button type="button">暂时跳过</button><a target="_blank" rel="noopener">立即配置 ↗</a></div>';
  box.querySelector('strong').textContent=ai?'需要配置 AI 服务':'需要连接飞书';
  box.querySelector('p').textContent=(ai?'翻译和精读需要模型 API 密钥。':'发布需要飞书应用的 App ID 和 App Secret。')+
    '设置会在新标签页打开。保存后回到当前页面，再次点击即可继续。';
  box.querySelector('button').onclick=()=>box.close();
  box.querySelector('a').href='/settings?return=1&section='+(ai?'ai':'feishu');
  box.onclose=()=>box.remove();
  document.body.appendChild(box);
  box.showModal();
}
if('BroadcastChannel' in window){
  const channel=new BroadcastChannel('paperRadar.preferences');
  channel.onmessage=e=>{
    if(e.data!=='updated')return;
    document.querySelector('#setupHelp')?.close();
    window.dispatchEvent(new Event('settings-updated'));
  };
}
