const stages={source:'原片拆解',analyzed:'出镜人物',board:'确认分镜',complete:'原片与成片'};
const shotTime=n=>Number(n).toFixed(1)+' s';
const home='#creative?tool=remake';
const workLink=id=>home+'&work='+encodeURIComponent(id);
const ui=(zh,en)=>document.documentElement.lang.startsWith('en')?en:zh;
const frameTime=n=>(n/24).toFixed(2)+' s';
// Shot titles and camera instructions suggest where to look. The visible
// candidates are decoded from the finished film, never from the storyboard.
function coverFrames({shots,frame_edges:edges}){
  const last=shots.length-1, frames=new Map();
  const cues=[
    [ui('结果','Result'),/结果|成品|效果|全貌|全身搭配|result|reveal|finished/i,last],
    [ui('动作','Action'),/特写|细节|拉近|动作|试穿|演示|demo|action|close.up/i,Math.floor(shots.length/2)],
    [ui('反差','Contrast'),/反差|对比|对照|差异|前后|contrast|compar|before/i,0],
  ];
  const used=new Set();
  for(const [name,pattern,fallback] of cues){
    const i=shots.findIndex((s,i)=>!used.has(i)&&pattern.test(s.title+' '+s.camera));
    const index=i>=0?i:fallback;
    if(used.has(index))continue;
    used.add(index);
    frames.set(Math.floor((edges[index]+edges[index+1])/2),i>=0?name:ui('镜头 '+(index+1),'Shot '+(index+1)));
  }
  const fallback=last<2?[.2,.5,.8].map(f=>Math.floor(f*edges.at(-1))):
    [0,Math.floor(shots.length/2),last].map(i=>Math.floor((edges[i]+edges[i+1])/2));
  for(const frame of fallback){
    if(frames.size===3)break;
    const n=edges.findIndex(end=>end>frame);
    if(!frames.has(frame))frames.set(frame,ui('镜头 '+n,'Shot '+n));
  }
  return new Map([...frames].sort(([a],[b])=>a-b));
}
function coverPicker(edges,frames){
  const last=edges.at(-1)-1, initial=frames.keys().next().value;
  return `<section class="rm-cover">
    <div class="rm-cover-head"><h3>${ui('选一帧做封面','Pick a cover')}</h3>
      <div><button type="button" data-crop="full" aria-pressed="true">${ui('原图','Full')}</button>
        <button type="button" data-crop="square" aria-pressed="false">${ui('方形预览','Square preview')}</button></div></div>
    <div class="rm-cover-body">
      <div class="rm-cover-stage"><canvas role="img" aria-label="${ui('所选封面','Selected cover')}"></canvas></div>
      <div class="rm-cover-controls">
        <div class="rm-cover-options"></div>
        <label for="rm-cover-frame">${ui('逐帧微调','Fine-tune frame')} <b></b></label>
        <div class="rm-cover-scrub">
          <button type="button" data-step="-1" aria-label="${ui('上一帧','Previous frame')}">‹</button>
          <input id="rm-cover-frame" type="range" name="cover_frame" min="0" max="${last}" value="${initial}" step="1">
          <button type="button" data-step="1" aria-label="${ui('下一帧','Next frame')}">›</button>
        </div>
        <small role="status">${ui('正在读取成片…','Reading the video…')}</small>
      </div>
    </div></section>`;
}

// Decode the final render locally, once the delivery panel is opened. The
// export uses the same zero-based frame, independently of the preview crop.
function initCover(box,edges,src,frames){
  const slider=box.querySelector('input'),stage=box.querySelector('canvas');
  const options=box.querySelector('.rm-cover-options'),status=box.querySelector('small');
  const label=n=>ui('第 '+edges.findIndex(t=>t>n)+' 镜','Shot '+edges.findIndex(t=>t>n))+' · '+frameTime(n);
  const video=document.createElement('video');
  video.muted=video.playsInline=true;
  const previews=new Map();
  let seeking=null,rendered=null;
  function paint(canvas,source){
    canvas.width=432;canvas.height=Math.round(432*video.videoHeight/video.videoWidth);
    canvas.getContext('2d').drawImage(source,0,0,canvas.width,canvas.height);
  }
  function show(){
    if(!box.isConnected)return;
    const n=Number(slider.value);
    slider.setAttribute('aria-valuetext',label(n));
    box.querySelector('b').textContent=label(n);
    box.querySelector('[data-step="-1"]').disabled=n===0;
    box.querySelector('[data-step="1"]').disabled=n===Number(slider.max);
    for(const btn of options.children)btn.setAttribute('aria-pressed',Number(btn.dataset.coverFrame)===n);
    if(rendered!==n && previews.has(n)){paint(stage,previews.get(n));rendered=n;}
    if(!video.videoWidth || seeking!==null)return;
    const next=rendered!==n?n:[...frames.keys()].find(f=>!previews.has(f));
    if(next===undefined)return;
    seeking=next;
    video.currentTime=(next+.5)/24;
  }
  video.onseeked=()=>{
    const n=seeking;
    if(n===null || !box.isConnected)return;
    seeking=null;
    if(frames.has(n) && !previews.has(n)){
      const btn=document.createElement('button'),image=document.createElement('canvas');
      btn.type='button';btn.dataset.coverFrame=n;
      paint(image,video);previews.set(n,image);
      const cue=document.createElement('strong');
      cue.textContent=frames.get(n);
      btn.append(image,cue,frameTime(n));btn.setAttribute('aria-label',frames.get(n)+' · '+label(n));
      btn.onclick=()=>{slider.value=n;show();};
      options.insertBefore(btn,Array.from(options.children).find(b=>Number(b.dataset.coverFrame)>n)||null);
    }
    if(n===Number(slider.value)){
      paint(stage,video);rendered=n;
      status.textContent=ui('按分镜取帧，请检查方裁后主体是否清晰。cover.jpg 按原比例导出，含所选角标。','Frames follow the shot plan. Check the subject in square view. The full cover.jpg includes your optional logo.');
    }
    show();
  };
  video.onerror=()=>{status.textContent=ui('当前浏览器无法预览。可对照成片按时间选择封面。','Preview unavailable. Select a time using the video above.');};
  for(const button of box.querySelectorAll('[data-crop]'))button.onclick=()=>{
    stage.classList.toggle('square',button.dataset.crop==='square');
    for(const b of box.querySelectorAll('[data-crop]'))b.setAttribute('aria-pressed',b===button);
  };
  slider.oninput=show;
  for(const button of box.querySelectorAll('[data-step]'))button.onclick=()=>{
    slider.value=Number(slider.value)+Number(button.dataset.step);
    show();
  };
  video.onloadedmetadata=show;
  video.src=src;
  show();
}
const act=(name,title,primary=false)=>'<button type="button" data-rm="'+name+'" class="btn'+(primary?' primary':'')+'">'+title+'</button>';
function fileData(file) {
  if(!file?.size)return Promise.resolve('');
  if(file.size>2*1024*1024)throw Error('参考照片和声音样本最多 2 MiB');
  return new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result);r.onerror=()=>reject(Error('文件读取失败'));r.readAsDataURL(file);});
}
export async function renderRemake(root,c,{get,esc}) {
  const id=c.params.work, base='remakes/'+encodeURIComponent(id||'');
  let lib=await get('remakes'), work=null, choosing=false, actor='', busy=false, message='';
  let variantKey='',comparison=null;
  const href=slot=>'/api/'+base+'/media/'+slot;
  const player=(slot,label)=>'<figure><figcaption>'+label+'</figcaption><video playsinline controls preload="metadata" aria-label="'+label+'" src="'+href(slot)+'"></video></figure>';
  const thumb=(n,slot,alt)=>'<img loading="lazy" src="'+href(slot+'-'+n)+'" alt="'+alt+'">';
  const box=(title,html)=>'<section class="panel tf-panel"><h2>'+title+'</h2>'+html+'</section>';
  const file=(label,name,accept)=>'<label>'+label+'<input name="'+name+'" type="file" accept="'+accept+'"></label>';
  const languageField=()=>{
    const english=(work?.language || (c.market==='CN'?'zh-CN':'en-US'))==='en-US';
    return '<label>目标口播语言<select name="language"><option value="zh-CN"'+(!english?' selected':'')+'>普通话</option>'+
      '<option value="en-US"'+(english?' selected':'')+'>美式英语</option></select></label>';
  };
  const cut=i=>work.frame_edges ? work.frame_edges[i]/24 : work.shots.slice(0,i).reduce((sum,s)=>sum+s.seconds,0);
  async function approve(stage,mode,link=false){
    if(mode!=='live'&&!link)return true;
    const [routes,me]=await Promise.all([get('remakes'),get('me')]);
    if(!root.isConnected)return false;
    const share=link && routes.share_ready;
    if(mode!=='live'&&!share)return true;
    const left=Math.max(0,me.limits.generation-(me.usage.generation||0));
    const roles=stage==='拆解原片'?['vision','speech']:stage==='生成分镜'?['wardrobe']:['video'];
    const providers=(mode==='live'?roles:[]).concat(share?['share']:[]).map(k=>routes.destinations?.[k]||routes.capabilities[k]).filter(Boolean);
    const inputs={'拆解原片':'原片画面、音频或字幕','生成分镜':'人物与商品参考图、场景和文字','生成视频':'分镜、动作、文字或声音参考'};
    if(!left)throw Error('本月生成次数已用完，请核对套餐额度。');
    return confirm(stage+' · 本次用 1 次，当前剩余 '+left+' 次。\n按需发送'+[share?'链接':'',mode==='live'?inputs[stage]:''].filter(Boolean).join('、')+'。\n'+
      providers.join('\n')+'\n外部金额未知，请核对服务商账单。任务失败退回本期次数，外部费用另计。确认素材授权并继续？');
  }
  function intake() {
    const modes=lib.capabilities.vision?'<option value="live">AI 视频复刻</option>':'';
    return '<a class="tf-back" href="#creative?tool=content">无原片？从商品实拍或图文链接开始 →</a><div class="rm-layout">'+box('导入参考原片' ,lib.guest?'<p>登录后可以上传原片或导入分享链接。</p><a class="btn primary" href="#account">登录或注册</a>':
      '<form class="tf-form" data-form="import"><label>分享链接或 MP4 直链<input name="url" maxlength="3000" placeholder="粘贴原片链接"></label>'+
      file('或上传 MP4 · 最多 25 MiB，最长 3 分钟','upload','video/mp4,.mp4')+
      '<label>制作方式<select name="mode">'+modes+'<option value="demo">本地静音分镜样片</option></select></label>'+
      (modes?languageField():'')+
      '<label>口播或字幕（选填）<textarea name="transcript" rows="2" maxlength="12000"></textarea></label>'+
      '<button class="btn primary">拆解原片</button></form><p><a href="#account?section=models">我的模型平台</a></p>')+
      box('四个镜头看外套搭配','<div class="rm-example"><img src="/api/remakes/actors/example" alt="外套搭配示例人物"><div><p>16 秒 · 本地示例</p>'+act('sample','体验示例')+'</div></div>')+'</div>'+
      box('复刻记录',lib.works.length?'<div class="rm-history">'+lib.works.map(w=>'<a href="'+workLink(w.id)+'">'+esc(w.title)+'<small>'+esc(stages[w.stage])+(w.mode==='demo'?' · 本地样片':'')+'</small></a>').join('')+'</div>':'<p class="muted">暂无复刻记录。</p>');
  }
  function analysis() {
    if(work.trial){
      const i=work.trial.trial_index;
      return box('试做第 '+(i+1)+' 镜','<div class="rm-pairs">'+thumb(i,'frame','原片')+thumb(i,'board','试做结果')+'</div><p>确认后复用试做结果，仅生成剩余镜头。</p>'+act('accept-trial','确认并继续生成',true)+act('choose','重新选择参考'));
    }
    return box('内容结构', '<p>'+esc(work.summary)+'</p><div class="rm-shots">'+work.shots.map((s,i)=>'<article>'+thumb(i,'frame','原片关键帧')+
      '<div><small>'+shotTime(s.start)+' – '+shotTime(s.end)+'</small><h3>'+esc(s.title)+'</h3><p>'+esc(s.purpose)+'</p><p>'+esc(s.camera)+' · '+esc(s.action)+'</p></div></article>').join('')+'</div>'+
      '<details><summary>原声文字 · '+esc(work.transcript_source)+'</summary><p>'+esc(work.transcript||'未取得口播文字')+'</p></details>'+act('choose','选择出镜人物',true));
  }
  function replacementFields(){
    if(work.mode==='demo')return '<small>本地样片仅供布局预览，商品和背景重绘需选择 AI 视频复刻。</small>';
    const changes=work.changes||{};
    return '<details><summary>按镜头更换商品或背景</summary>'+
      [['product','商品实物'],['background','新背景']].map(([k,label])=>
        file(label+'参考（选填）',k,'image/jpeg,image/png,image/webp')+
        (changes.refs?.[k]?'<label><input type="checkbox" name="keep_'+k+'" checked>沿用已有'+label+'</label>':'')).join('')+
      '<label>要替换的位置和需保留的细节<textarea name="edit_note" maxlength="600" placeholder="如：仅替换左侧人物手中的水杯，保留握持动作和杯身印字">'+esc(changes.note)+'</textarea></label>'+
      '<p>应用商品或背景替换的镜头。人物与服装仍作用于全片。</p>'+
      work.shots.map((shot,i)=>'<label><input type="checkbox" name="edit_shots" value="'+i+'" '+(!changes.shots||changes.shots.includes(i)?'checked':'')+'> 第 '+(i+1)+' 镜 · '+esc(shot.title)+'</label>').join('')+
      '<label><input type="checkbox" name="confirmed">已确认使用权限，并同意把这些参考图发送至模型平台</label></details>';
  }
  function actors() {
    const options=[{id:'source',name:'沿用原片人物'},...(work.mode==='demo'?[{id:'example',name:'示例人物 · 阿栗'}]:[]),...lib.actors];
    return box('选择出镜人物','<form class="tf-form" data-form="board"><div class="rm-actors">'+options.map(a=>'<label><input type="radio" name="actor" value="'+esc(a.id)+'" '+((actor||work.actor_id||'source')===a.id?'checked':'')+'><img src="'+(a.id==='source'?href('frame-0'):'/api/remakes/actors/'+esc(a.id))+'" alt=""><span>'+esc(a.name)+'</span></label>').join('')+'</div>'+
      file('服装商品图（选填）','garment','image/jpeg,image/png,image/webp')+replacementFields()+
      (work.garment_asset_id?'<label><input type="checkbox" name="keep" checked> 保留已有服装参考</label>':'')+(work.mode==='live'&&work.stage==='analyzed'?
        '<label>试做镜头<select name="trial_index"><option value="">全部生成</option>'+work.shots.map((shot,i)=>'<option value="'+i+'">只试第 '+(i+1)+' 镜 · '+esc(shot.title)+'</option>').join('')+'</select></label>':'')+'<button class="btn primary">生成人物分镜</button></form>'+
      (!lib.guest?'<details><summary>新增出镜人物</summary><form class="tf-form" data-form="actor"><label>人物名称<input name="name" required maxlength="80"></label>'+
      file('人物照片','photo','image/jpeg,image/png,image/webp')+file('声音样本（选填，2–15 秒）','voice','audio/wav,audio/mpeg,.wav,.mp3')+
      '<details><summary>方舟已认证素材（选填）</summary><label>人像素材 ID<input name="portrait_uri"></label><label>声音素材 ID<input name="voice_uri"></label></details><button class="btn">保存人物</button></form></details>':'')+act('back','返回分镜'));
  }
  function board() {
    return box('确认分镜','<p>'+esc(work.actor_name)+' · '+work.shots.length+' 镜</p><form class="tf-form" data-form="render">'+work.shots.map((s,i)=>'<fieldset><legend>第 '+(i+1)+' 镜 · '+esc(s.title)+'</legend><div class="rm-pairs"><figure>'+thumb(i,'frame','原片关键帧')+'<figcaption>原片 · '+shotTime(s.at)+'</figcaption></figure><figure>'+thumb(i,'board','复刻关键帧')+'<figcaption>复刻关键帧</figcaption></figure></div>'+
      '<label>镜头提示词<textarea name="prompt" rows="3" required maxlength="1500">'+esc(s.prompt)+'</textarea></label><label>台词<textarea name="dialogue" rows="2" maxlength="500">'+esc(s.dialogue)+'</textarea></label><label>成片时长（秒）<input name="seconds" type="number" required min="0.25" max="15" step="0.01" value="'+s.seconds+'"></label><button class="btn" value="redo-'+i+'">保存并只重做此镜关键帧</button></fieldset>').join('')+
      (work.mode==='demo'?'<p class="muted">本地分镜样片 · 静音</p>':languageField()+
        '<small>按上方台词原文配音。切换语言后请同步改稿。估算每秒最多 5 个汉字或 3 个英文单词。</small>'+
        '<label>声音<select name="sound"><option value="native">模型配音</option>'+(work.has_voice?'<option value="actor"'+(work.sound==='actor'?' selected':'')+'>所选人物的声音</option>':'')+
        '<option value="silent"'+(work.sound==='silent'?' selected':'')+'>静音</option></select></label><label><input type="checkbox" name="motion"'+(work.use_motion===false?'':' checked')+'> 使用原片的无声动作参考</label>'+
        (work.variant_of?'<small>有缓存时会复用未改动的片段。修改配音、动作参考或画面可能需要重新生成。</small>':''))+
      '<div class="rm-actions"><button class="btn primary" value="render">'+(work.mode==='demo'?'生成分镜样片':'确认并生成成片')+'</button><button class="btn" value="save">保存分镜</button>'+act('choose','更换人物、服装、商品或背景')+'</div></form><a href="/api/'+base+'/pack" download>下载已保存的分镜包</a>');
  }
  function compareAt(index=0) {
    const [reference,output]=root.querySelectorAll('.rm-pairs video');
    if(!reference||!output)return;
    if(!comparison){
      const align=(force=false)=>{
        const time=output.currentTime;
        const i=work.shots.findIndex((s,i)=>time<cut(i+1)||i===work.shots.length-1);
        const shot=work.shots[i], speed=(shot.end-shot.start)/(cut(i+1)-cut(i));
        const target=Math.min(shot.end,shot.start+(time-cut(i))*speed);
        reference.playbackRate=Math.min(4,Math.max(.25,speed));
        if(force||Math.abs(target-reference.currentTime)>.22)reference.currentTime=target;
      };
      reference.muted=true;
      output.addEventListener('timeupdate',()=>align());
      output.addEventListener('seeking',()=>align(true));
      output.addEventListener('play',()=>{align(true);reference.play().catch(()=>{});});
      output.addEventListener('pause',()=>reference.pause());
      comparison=align;
    }
    output.currentTime=cut(index);
    comparison(true);
    Promise.all([reference.play(),output.play()]).catch(err=>{root.querySelector('output').textContent=err.message;});
  }
  function motionReview(){
    const measured=m=>m?.status==='measured'?Number(m.spanPercent).toFixed(1)+'%':'未取得稳定测量';
    return '<details><summary>逐镜运动对照</summary><table class="records"><thead><tr><th>镜头</th><th>原片位移</th><th>成片位移</th></tr></thead><tbody>'+work.shots.map((s,i)=>
      '<tr><td><button type="button" class="btn" data-rm="compare" data-shot="'+i+'">播放第 '+(i+1)+' 镜</button></td><td>'+measured(s.source_motion)+'</td><td>'+measured(work.output_motion?.[i])+'</td></tr>').join('')+'</tbody></table></details>';
  }
  function delivery(){
    if(lib.guest)return '';
    let start=0;
    const rows=work.shots.map((shot,i)=>{
      const end=Number(cut(i+1).toFixed(3));
      const row='<fieldset><legend>第 '+(i+1)+' 镜</legend><div class="tf-fields">'+
        '<label>开始秒数<input type="number" min="0" step="0.001" name="start" value="'+start+'"></label>'+
        '<label>结束秒数<input type="number" min="0" step="0.001" name="end" value="'+end+'"></label></div>'+
        '<small class="rm-script">'+ui('口播','Script')+' · '+esc(shot.dialogue)+'</small>'+
        '<label>独立字幕（留空跳过）<textarea name="caption" maxlength="500">'+esc(shot.dialogue)+'</textarea></label>'+
        '<div role="alert" class="tf-result bad"></div></fieldset>';
      start=end;return row;
    }).join('');
    return '<details><summary>'+ui('交付包 · 选封面、改字幕与固定品牌角标','Delivery · Cover, subtitles and logo')+'</summary><form data-form="delivery" class="tf-form">'+coverPicker(work.frame_edges,coverFrames(work))+
      '<p>字幕单独导出为 SRT，不改变口播。请核对品牌、价格、单位、否定词与实际画面，预留每秒 8 个汉字或 4 个英文单词的阅读时间。角标合成至副本。</p>'+rows+
      file('授权品牌角标（选填）','logo','image/jpeg,image/png,image/webp')+
      '<label>角标位置<select name="position"><option value="tr">右上</option><option value="tl">左上</option><option value="br">右下</option><option value="bl">左下</option></select></label>'+
      '<label><input type="checkbox" required name="confirmed">已核对口播与字幕，已确认成片和品牌授权，角标不遮挡来源标识</label><button class="btn primary">下载交付包</button></form></details>';
  }
  function completed() {
    return box('原片与成片','<div class="rm-pairs">'+player('original','参考原片')+player('final',work.mode==='demo'?'静音分镜样片':'生成成片')+'</div><div class="rm-actions">'+act('compare','同步对照播放')+'<a class="btn primary" href="'+href('final')+'?download=1" download>下载 MP4</a><a class="btn" href="/api/'+base+'/pack" download>下载分镜包</a>'+act('variant','用这套分镜做新版本')+'</div>'+motionReview()+delivery());
  }
  function draw() {
    if(!root.isConnected)return;
    let body;
    if(!work)body=intake();
    else{
      const running=['QUEUED','PROCESSING'].includes(work.task?.state);
      body='<a class="tf-back" href="'+home+'">← 复刻记录</a><div class="rm-heading"><h2>'+esc(work.title)+'</h2><small>'+(work.mode==='demo'?'本地分镜样片':'AI 视频复刻')+'</small></div><ol class="rm-steps">'+Object.entries(stages).map(([k,v])=>'<li '+(work.stage===k?'aria-current="step"':'')+'>'+v+'</li>').join('')+'</ol>';
      if(running)body+=box('处理中','<p role="status">'+esc(work.task.result?.message||'任务已排队')+'</p><progress></progress>');
      else {
        if(work.task?.error)body+='<p class="rm-status" role="alert">'+esc(work.task.error)+
          (work.task.state==='FAILED' && work.task.period?'<br>已退回 '+esc(work.task.period)+' 的 1 次生成额度。'+
            (work.task.result?.message?'中断于「'+esc(work.task.result.message)+'」。':'')+
            (work.task.kind==='render'?'<br>已保留 '+work.task.result.saved_clips+' 段视频，'+work.task.result.pending_handles+
              ' 个远端任务可续查。用相同参数继续时将复用已有进度。':'')+
            (work.mode==='live'?'重试前请核对服务商账单，已产生的外部费用另计。':''):'')+'</p>';
        if(work.stage==='source')body+=box('重新拆解原片','<form class="tf-form" data-form="retry"><label>补充口播<textarea name="transcript" maxlength="12000">'+esc(work.transcript||'')+'</textarea></label><button class="btn">重新拆解</button></form>');
        else if(work.stage==='complete'){
          if(work.reused_shots?.length)body+='<p>已复用第 '+work.reused_shots.map(i=>i+1).join('、')+' 镜视频，本次未重复请求这些片段。</p>';
          body+=completed();
        }
        else body+='<div class="rm-work"><aside class="panel">'+player('original','参考原片')+'</aside><div>'+(choosing?actors():work.stage==='analyzed'?analysis():board())+'</div></div>';
        if(work.mode==='live'&&['board','complete'].includes(work.stage))body+='<a class="btn" href="#creative?tool=content&board='+work.id+'">从分镜制作图文</a>';
        body+='<div class="rm-actions">'+act('delete','删除作品')+'</div>';
      }
    }
    comparison=null;
    root.innerHTML='<div class="rm">'+body+'<output class="rm-status" role="status">'+esc(message)+'</output></div>';
    const cover=root.querySelector('.rm-cover');
    if(cover)cover.closest('details').addEventListener('toggle',()=>initCover(cover,work.frame_edges,href('final'),coverFrames(work)),{once:true});
  }
  async function refresh(){
    if(!root.isConnected)return;
    work=id?await get(base):null;
    draw();
    if(['QUEUED','PROCESSING'].includes(work?.task?.state))setTimeout(()=>refresh().catch(err=>{if(root.isConnected){message=err.message;draw();}}),1100);
  }
  async function run(fn) {
    if(busy)return;
    busy=true;root.setAttribute('aria-busy','true');
    root.querySelector('output').textContent='正在处理…';
    try{await fn();if(root.querySelector('output')?.textContent==='正在处理…')root.querySelector('output').textContent='';}catch(e){root.querySelector('output').textContent=e.message;}
    finally{busy=false;root.removeAttribute('aria-busy');}
  }
  root.addEventListener('click',event=>{
    const a=event.target.closest('[data-rm]')?.dataset.rm;if(!a)return;
    if(a==='choose'||a==='back'){choosing=a==='choose';draw();return;}
    if(a==='compare'){
      compareAt(Number(event.target.closest('[data-rm]').dataset.shot||0));return;
    }
    if(a==='delete'&&!confirm('删除这份作品、原片和成片？'))return;
    run(async()=>{
      if(a==='accept-trial'){if(!await approve('生成分镜',work.mode))return;await get(base+'/board',{revision:work.revision,accept_trial:true});await refresh();}
      if(a==='sample'){const r=await get('remakes',{sample:true});location.hash=workLink(r.id);}
      if(a==='variant'){variantKey||=crypto.randomUUID().replaceAll('-','');const r=await get(base+'/variant',{revision:work.revision,request_id:variantKey});location.hash=workLink(r.id);}
      if(a==='delete'){await get(base+'/delete',{revision:work.revision});location.hash=home;}
    });
  });
  root.addEventListener('submit',event=>{
    const form=event.target;if(!form.dataset.form)return;event.preventDefault();
    const d=new FormData(form), action=form.dataset.form, submit=event.submitter?.value;
    run(async()=>{
      if(action==='import'){
        const upload=d.get('upload'),url=d.get('url').trim(),transcript=d.get('transcript'),mode=d.get('mode');
        const language=mode==='live'?{language:d.get('language')}:{};
        if(Boolean(upload.size)===Boolean(url))throw Error('请选择一份 MP4 或粘贴一个链接');
        if(!await approve('拆解原片',mode,!!url))return;
        let r;
        if(upload.size){
          if(upload.size>25*1024*1024)throw Error('原片最多 25 MiB');
          const caption=new TextEncoder().encode(transcript);
          const res=await fetch('/api/remakes/upload?'+new URLSearchParams({title:upload.name,mode,...language}),{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Transcript-Bytes':String(caption.length)},body:new Blob([caption,upload])});
          r=await res.json();if(!res.ok)throw Error(r.error);
        }else r=await get('remakes',{url,mode,transcript,...language});
        location.hash=workLink(r.id);return;
      }
      if(action==='actor'){
        const photo=await fileData(d.get('photo'));if(!photo)throw Error('请选择人物照片');
        const r=await get('remakes/actors',{name:d.get('name'),photo,voice:await fileData(d.get('voice')),portrait_uri:d.get('portrait_uri'),voice_uri:d.get('voice_uri')});
        lib=await get('remakes');actor=r.id;message='人物已保存。';draw();return;
      }
      if(action==='retry'&&!await approve('拆解原片',work.mode,work.origin==='share'))return;
      if(action==='board'&&!await approve('生成分镜',work.mode))return;
      if(action==='render'&&submit!=='save'&&!await approve(submit?.startsWith('redo-')?'生成分镜':'生成视频',work.mode))return;
      if(action==='retry')await get(base+'/analyze',{revision:work.revision,transcript:d.get('transcript')});
      if(action==='delivery'){
        const captions=Array.from(form.querySelectorAll('fieldset'),f=>({start:Number(f.querySelector('[name=start]').value),end:Number(f.querySelector('[name=end]').value),text:f.querySelector('textarea').value}));
        const response=await fetch('/api/'+base+'/delivery',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
          revision:work.revision,captions,cover_frame:Number(d.get('cover_frame')),confirmed:d.has('confirmed'),logo:await fileData(d.get('logo')),position:d.get('position')})});
        if(!response.ok){
          const {error}=await response.json();
          const row=form.querySelectorAll('fieldset')[Number(error?.match(/第 (\d+) 条字幕/)?.[1])-1];
          if(row){
            const field=row.querySelector(/时间|成片时长/.test(error)?'[name=start]':'textarea');
            const alert=row.querySelector('[role=alert]');
            alert.textContent=error;
            field.setAttribute('aria-invalid','true');
            row.addEventListener('input',()=>{field.removeAttribute('aria-invalid');alert.textContent='';},{once:true});
            field.focus({preventScroll:true});row.scrollIntoView({block:'center'});
          }
          throw Error(error);
        }
        const link=document.createElement('a');
        link.href=URL.createObjectURL(await response.blob());link.download='tikflowso-video.zip';link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),1000);root.querySelector('output').textContent='已准备交付包。';return;
      }
      if(action==='board'){await get(base+'/board',{
        trial_index:d.get('trial_index')?Number(d.get('trial_index')):null,
        product:await fileData(d.get('product')),background:await fileData(d.get('background')),
        keep_product:d.has('keep_product'),keep_background:d.has('keep_background'),edit_note:d.get('edit_note')||'',
        confirmed:d.has('confirmed'),edit_shots:d.getAll('edit_shots').map(Number),actor_id:d.get('actor'),garment:await fileData(d.get('garment')),garment_name:d.get('garment')?.name,keep_garment:d.has('keep'),revision:work.revision});choosing=false;}
      if(action==='render'){
        const shots=Array.from(form.querySelectorAll('fieldset'),f=>({prompt:f.querySelector('[name=prompt]').value,dialogue:f.querySelector('[name=dialogue]').value,seconds:Number(f.querySelector('[name=seconds]').value)}));
        work=await get(base+'/save',{revision:work.revision,shots,...(d.has('language')?{language:d.get('language')}:{})});message='分镜已保存。';
        if(submit?.startsWith('redo-'))await get(base+'/board',{revision:work.revision,redo:Number(submit.slice(5))});
        else if(submit!=='save')await get(base+'/render',{revision:work.revision,sound:d.get('sound')||'silent',motion:d.has('motion')});
      }
      await refresh();
    });
  });
  await refresh();
}
