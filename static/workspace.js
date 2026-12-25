'use strict';
const $ = s => document.querySelector(s);
const panel = $('#panel');
const h = v => String(v ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
let timer;
function notice(message) {
  const bar = $('#notice');
  (panel.open ? panel : document.body).append(bar);
  bar.textContent = message;
  bar.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => bar.hidden = true, 5000);
}
function show(title, html) {
  $('#panel h2').textContent = title;
  $('#panel section').innerHTML = html;
  if (!panel.open) panel.showModal();
  panel.scrollTop = 0;
}
$('#dismiss').onclick = () => panel.close();
window.addEventListener('unhandledrejection', e => {
  if(e.reason?.setup){e.preventDefault();return;}
  notice(e.reason.message || '操作未完成');
});
async function api(path, data) {
  const res = await fetch('/api/' + path, data === undefined ? {} : {method:'POST',
    headers:{'Content-Type':'application/json','X-Radar':'1'},body:JSON.stringify(data)});
  const result = await res.json();
  if (!res.ok) {
    if(result.setup)promptSetup(result.setup);
    throw Object.assign(Error(result.error || '请求失败'),{setup:result.setup});
  }
  return result;
}

// Tokenize math before Markdown changes underscores and backslashes. Never execute raw HTML.
const mathTokens = ['block','inline'].map((level,i) => ({
  name:'tex'+level, level,
  start(src) {return src.indexOf(i ? '$' : '$$');},
  tokenizer(src) {
    const m = (i ? /^\$(?!\$)([^$\n]+?)\$/ : /^\$\$([\s\S]+?)\$\$(?:\n|$)/).exec(src);
    if(m) return {type:'tex'+level,raw:m[0],text:m[1]};
  },
  renderer(token) {return `<span class="tex${level}">${h(token.text)}</span>`;}
}));
marked.use({extensions:mathTokens, renderer:{html(token){return h(token.text);}}});
// Restrict image fetches before markup is attached to the live document.
DOMPurify.addHook('uponSanitizeAttribute', (node, attr)=>{
  if(attr.attrName==='src' && !/^\/api\/papers\/\d+\/images\/[a-f0-9]{64}\.png$/.test(attr.attrValue)) {
    attr.keepAttr=false;
  }
});
function render(target, text) {
  const html = marked.parse(text);
  target.innerHTML = DOMPurify.sanitize(html, {ALLOWED_TAGS: [
    'p','br','h1','h2','h3','h4','h5','h6','ul','ol','li','blockquote','pre','code','em',
    'strong','del','table','thead','tbody','tr','th','td','hr','a','img','span'],
    ALLOWED_ATTR:['class','href','src','alt','title'],ALLOW_DATA_ATTR:false});
  target.querySelectorAll('a').forEach(a=>{
    if (!['https:', 'http:'].includes(a.protocol)) a.removeAttribute('href');
    a.target='_blank'; a.rel='noopener noreferrer';
  });
  target.querySelectorAll('.texinline,.texblock').forEach(el => {
    katex.render(el.textContent, el, {throwOnError:false, trust:false, maxSize:25, displayMode:el.className==='texblock'});
  });
}
