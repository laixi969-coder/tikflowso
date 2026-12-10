import {renderAdmin} from './admin.js';
import {modelPlatforms} from './model-platforms.js';
import {renderCapacityReview} from './monitor-capacity.js';
import {renderSupport} from './resource-center.js';
import {localMessage} from './locale.js';

const main=document.querySelector('#ops-main');
const logout=document.querySelector('[data-logout]');
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function get(path,data){
  const response=await fetch('/api/'+path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const result=await response.json();
  if(!response.ok)throw Error(localMessage(result.error));
  return result;
}
function login(root){
  root.innerHTML='<form class="panel ops-login"><h1 data-ui-label>平台管理员登录</h1><label>邮箱<input required name="email" type="email" autocomplete="username"></label><label>密码<input required name="password" type="password" autocomplete="current-password"></label><label>动态码或恢复码<input name="factor" autocomplete="one-time-code"></label><button class="btn primary" type="submit">登录</button> <output role="alert"></output></form>';
  const form=root.querySelector('form');
  form.onsubmit=async ev=>{ev.preventDefault();try{await get('login',Object.fromEntries(new FormData(form)));await render();}catch(err){form.querySelector('output').textContent=err.message;}};
}
function gate(root,initial){
  root.innerHTML='<section class="panel ops-login ca-gate">'+(initial?'<form><label>首次绑定初始化码<input required type="password" name="code" autocomplete="off"></label><button class="btn">绑定当前账户</button></form>':'<h2>当前账户没有平台管理权限。</h2><button class="btn" data-proof>生成十分钟账户交接凭证</button>')+'<output role="status"></output></section>';
  const status=root.querySelector('output');
  if(!initial){root.querySelector('[data-proof]').onclick=async()=>{try{status.textContent=(await get('admin-handoff',{})).proof;}catch(e){status.textContent=e.message;}};return;}
  const form=root.querySelector('form');
  form.onsubmit=async ev=>{
    ev.preventDefault();
    try{
      const {enrollment}=await get('admin/claim',{code:form.elements.code.value});
      form.replaceChildren();
      const text=document.createElement('pre');
      text.textContent='请将密钥添加到验证器，离线保存恢复码，然后使用动态码登录。\n'+enrollment.secret+'\n'+enrollment.recovery_codes.join('\n');
      const next=document.createElement('button');next.type='button';next.className='btn';next.textContent='已保存，前往登录';next.onclick=render;
      form.append(text,next);
    }catch(e){status.textContent=e.message;}
  };
}
async function render(){
  const root=document.createElement('div');
  main.replaceChildren(root);
  try{
    const me=await get('me');
    if(!root.isConnected)return;
    logout.hidden=me.guest;
    if(me.guest){login(root);return;}
    const access=await get('admin/access');
    if(!root.isConnected)return;
    if(!access.admin){gate(root,access.initial_setup);return;}
    const [view,query]=location.hash.slice(1).split('?');
    const params=Object.fromEntries(new URLSearchParams(query));
    if(view==='admin'&&params.section==='models')return await modelPlatforms(root,true,{get,esc});
    if(view==='tools'&&params.tool==='capacity-review')return await renderCapacityReview(root,get);
    if(view==='resources'&&params.section==='support-inbox'){
      root.innerHTML='<a class="btn" href="#admin">管理员后台</a><section class="panel tf-panel" data-customer-support></section>';
      return await renderSupport(root.querySelector('section'),{params,guest:false},{});
    }
    await renderAdmin(root);
  }catch(e){if(root.isConnected){root.replaceChildren();const out=document.createElement('p');out.setAttribute('role','alert');out.textContent=e.message;const b=document.createElement('button');b.className='btn';b.textContent='重试';b.onclick=render;root.append(out,b);}}
}
logout.onclick=async()=>{try{await get('logout',{});await render();}catch(e){logout.title=e.message;}};
window.addEventListener('hashchange',render);
render();
