export async function modelPlatforms(root, admin, {get,esc}) {
  const path=admin?'admin/platforms':'model-platforms';
  let data=await get(path), editing=null, message='', busy=false;
  const action=(name,label)=>'<button type="button" class="btn" data-service-action="'+name+'">'+label+'</button>';
  function advanced(item) {
    if(!item || item.kind!=='model')return '';
    const opts='<option value="">自动选择</option>'+item.models.map(m=>'<option value="'+esc(m)+'">'+esc(m)+'</option>').join('');
    return '<details><summary>高级模型选择</summary>'+Object.entries(data.roles).map(([k,label])=>
      '<label>'+esc(label)+'<select data-role="'+k+'">'+opts+'</select></label>').join('')+'</details>';
  }
  function draw() {
    const item=data.items.find(x=>x.id===editing);
    root.innerHTML='<a class="tf-back" href="'+(admin?'#admin':'#account')+'">← '+(admin?'管理员后台':'账户设置')+'</a>'+
      '<div class="rm-layout"><section class="panel tf-panel"><h2>'+(admin?'平台模型服务':'我的模型平台')+'</h2>'+
      '<p class="muted">'+(admin?'供工作区使用。保存后自动同步模型，并按能力分配。':'仅用于你提交的任务。同一能力优先使用个人平台。')+'</p>'+
      (data.items.length?data.items.map(row=>'<article class="rm-service" data-service="'+esc(row.id)+'"><h3>'+esc(row.name)+'</h3><code>'+esc(row.base)+'</code><p>'+
        (row.kind==='share'?'分享链接解析':Object.entries(row.routes).map(([k,v])=>esc(data.roles[k])+' · '+esc(v)).join('<br>')||'目录未识别出支持的模型能力')+'</p><small>'+
        (row.preferred?'首选 · ':'')+new Date(row.synced*1000).toLocaleString()+'</small>'+
        (row.error?'<p role="alert">'+esc(row.error)+'</p>':'')+
        (row.kind==='model'?'<details><summary>已同步模型（'+row.models.length+'）</summary><div class="rm-catalog">'+row.models.map(esc).join('<br>')+'</div></details>':'')+
        '<div class="rm-actions">'+action('test','测试连接')+(row.kind==='model'?action('sync','同步最新模型'):'')+(!row.preferred?action('prefer','设为首选'):'')+action('edit','编辑')+action('delete','移除')+'</div></article>').join(''):'<p>尚未添加平台。</p>')+'</section>'+
      '<section class="panel tf-panel"><h2>'+(item?'编辑服务':'新增服务')+'</h2><form class="tf-form" data-service-form>'+
      (admin&&!item?'<label>服务类型<select name="kind"><option value="model">大模型平台</option><option value="share">TikHub 分享链接解析</option></select></label>':'')+
      '<label>Base URL<input required name="base" list="model-base-urls" placeholder="https://…" value="'+esc(item?.base||'')+'"></label><datalist id="model-base-urls"><option value="https://ark.cn-beijing.volces.com/api/v3">火山方舟 · 视觉、图像和视频</option><option value="https://api.openai.com/v1">OpenAI</option><option value="https://openrouter.ai/api/v1">OpenRouter</option></datalist>'+
      '<label>API Key<input type="password" name="key" autocomplete="new-password" '+(item?'placeholder="留空保留原密钥"':'required')+'></label>'+advanced(item)+
      '<div class="rm-actions"><button class="btn primary">'+(item?'保存更改':'保存并连接')+'</button>'+(item?action('cancel','取消编辑'):'')+'</div></form></section></div>'+
      '<output class="rm-status" role="status">'+esc(message)+'</output>';
    for(const select of root.querySelectorAll('[data-role]'))select.value=item.overrides[select.dataset.role]||'';
  }
  async function run(fn) {
    if(busy)return;
    busy=true;root.setAttribute('aria-busy','true');
    const out=root.querySelector('output');
    out.textContent='正在连接服务…';
    try {message=await fn();data=await get(path);draw();}
    catch(e){out.textContent=e.message;}
    finally{busy=false;root.removeAttribute('aria-busy');}
  }
  root.addEventListener('change',event=>{
    if(event.target.name==='kind')root.querySelector('[name=base]').value=event.target.value==='share'?'https://api.tikhub.io':'';
  });
  root.addEventListener('submit',event=>{
    if(!event.target.matches('[data-service-form]'))return;
    event.preventDefault();
    const fields=Object.fromEntries(new FormData(event.target)), item=data.items.find(x=>x.id===editing);
    if(item?.kind==='model' && fields.base===item.base)fields.overrides=Object.fromEntries(
      Array.from(event.target.querySelectorAll('[data-role]')).filter(s=>s.value).map(s=>[s.dataset.role,s.value]));
    run(async()=>{const r=await get(path,{...fields,id:item?.id,revision:item?.revision});editing=null;
      return fields.kind==='share'||item?.kind==='share'?'分享链接服务已连接。':'已保存，已同步 '+r.count+' 个模型。';});
  });
  root.addEventListener('click',event=>{
    const btn=event.target.closest('[data-service-action]');if(!btn||busy)return;
    const a=btn.dataset.serviceAction, item=data.items.find(x=>x.id===btn.closest('[data-service]')?.dataset.service);
    if(a==='edit'||a==='cancel'){editing=item?.id||null;message='';draw();root.querySelector('[name=base]').focus();return;}
    if(a==='delete'&&!confirm('移除这个平台及其保存的密钥？'))return;
    run(async()=>{const r=await get(path,{id:item.id,revision:item.revision,action:a});
      if(a==='delete')editing=null;
      if(a==='test')return r.inference?'连接成功，模型已响应测试请求。':r.kind==='share'?'连接成功，已验证服务账户。':'目录接口已连接，可读取 '+r.count+' 个模型。';
      return a==='sync'?'已同步 '+r.count+' 个模型。':a==='prefer'?'已设为首选平台。':'平台已移除。';});
  });
  draw();
}
