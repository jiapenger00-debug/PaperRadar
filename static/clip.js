import { notify } from './notes.js';
const clip = document.querySelector('#clip');
const viewport = document.querySelector('#viewport');
const box = document.createElement('div');
box.id = 'clipBox';
let drag;

function mode(on) {
  drag = null;
  box.remove();
  viewport.classList.toggle('clipping', on);
  clip.setAttribute('aria-pressed', String(on));
  if(on) notify('在同一页拖出矩形，Esc 取消');
}
clip.onclick = () => mode(!viewport.classList.contains('clipping'));
document.addEventListener('keydown', e=>{if(e.key==='Escape') mode(false);});
viewport.addEventListener('pointerdown', e=>{
  if(!viewport.classList.contains('clipping') || e.button !== 0) return;
  e.preventDefault(); e.stopPropagation();
  const page = e.target.closest('.page');
  const canvas = page?.querySelector('.canvasWrapper canvas');
  if (!canvas?.width) return notify('请在已渲染的页面上框选');
  viewport.setPointerCapture(e.pointerId);
  drag = {canvas, rect:canvas.getBoundingClientRect(),page:page.dataset.pageNumber,
    x:e.clientX, y:e.clientY};
  document.body.append(box);
  resize(e);
}, true);
function resize(e) {
  const {rect,x,y} = drag;
  const left = Math.max(rect.left,Math.min(x,e.clientX));
  const top = Math.max(rect.top,Math.min(y,e.clientY));
  const width = Math.min(rect.right,Math.max(x,e.clientX))-left;
  const height = Math.min(rect.bottom,Math.max(y,e.clientY))-top;
  Object.assign(box.style,{left:left+'px',top:top+'px',width:width+'px',height:height+'px'});
  return {left,top,width,height};
}
viewport.addEventListener('pointermove', e=>{if(drag)resize(e);});
viewport.addEventListener('pointercancel', ()=>mode(false));
viewport.addEventListener('pointerup', async e=>{
  if (!drag) return;
  const {canvas,rect,page} = drag;
  const {left,top,width,height} = resize(e);
  mode(false);
  if(width<8 || height<8) return notify('选区太小，请重新框选');
  const sx = canvas.width/rect.width, sy = canvas.height/rect.height;
  const crop = document.createElement('canvas');
  crop.width = width*sx; crop.height = height*sy;
  clip.disabled = true;
  try {
    crop.getContext('2d').drawImage(canvas,(left-rect.left)*sx,(top-rect.top)*sy,
      width*sx,height*sy,0,0,crop.width,crop.height);
    const api = document.body.dataset.api;
    const response = await fetch(api+'/images', {method:'POST',
      headers:{'Content-Type':'application/json','X-Radar':'1'},
      body:JSON.stringify({data:crop.toDataURL().split(',')[1]})});
    const data = await response.json();
    if(!response.ok) throw Error(data.error);
    const editor = document.querySelector('#paperText');
    document.querySelector('#paperNote').open = true;
    editor.value += `\n\n![第 ${page} 页截图](${data.url})\n[第 ${page} 页](${location.pathname}#page=${page})\n`;
    editor.dispatchEvent(new Event('input'));
    editor.scrollTop = editor.scrollHeight;
    notify('截图已插入，请保存整篇笔记');
  } catch (error) { notify(error.message); }
  finally { clip.disabled = false; }
});
