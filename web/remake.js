const stages={source:'原片拆解',analyzed:'出镜人物',board:'确认分镜',complete:'原片与成片'};
const shotTime=n=>Number(n).toFixed(1)+' s';
const home='#creative?tool=remake';
const workLink=id=>home+'&work='+encodeURIComponent(id);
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
  function intake() {
    const modes=lib.capabilities.vision?'<option value="live">AI 视频复刻</option>':'';
    return '<div class="rm-layout">'+box('导入参考原片',lib.guest?'<p>登录后可以上传原片或导入分享链接。</p><a class="btn primary" href="#account">登录或注册</a>':
      '<form class="tf-form" data-form="import"><label>分享链接或 MP4 直链<input name="url" maxlength="3000" placeholder="粘贴原片链接"></label>'+
      file('或上传 MP4 · 最多 25 MiB，最长 3 分钟','upload','video/mp4,.mp4')+
      '<label>制作方式<select name="mode">'+modes+'<option value="demo">本地静音分镜样片</option></select></label>'+
      '<label>口播或字幕（选填）<textarea name="transcript" rows="2" maxlength="12000"></textarea></label>'+
      '<button class="btn primary">拆解原片</button></form><p><a href="#account?section=models">我的模型平台</a></p>')+
      box('四个镜头看外套搭配','<div class="rm-example"><img src="/api/remakes/actors/example" alt="外套搭配示例人物"><div><p>16 秒 · 本地示例</p>'+act('sample','体验示例')+'</div></div>')+'</div>'+
      box('复刻记录',lib.works.length?'<div class="rm-history">'+lib.works.map(w=>'<a href="'+workLink(w.id)+'">'+esc(w.title)+'<small>'+esc(stages[w.stage])+(w.mode==='demo'?' · 本地样片':'')+'</small></a>').join('')+'</div>':'<p class="muted">暂无复刻记录。</p>');
  }
  function analysis() {
    return box('内容结构', '<p>'+esc(work.summary)+'</p><div class="rm-shots">'+work.shots.map((s,i)=>'<article>'+thumb(i,'frame','原片关键帧')+
      '<div><small>'+shotTime(s.start)+' – '+shotTime(s.end)+'</small><h3>'+esc(s.title)+'</h3><p>'+esc(s.purpose)+'</p><p>'+esc(s.camera)+' · '+esc(s.action)+'</p></div></article>').join('')+'</div>'+
      '<details><summary>原声文字 · '+esc(work.transcript_source)+'</summary><p>'+esc(work.transcript||'未取得口播文字')+'</p></details>'+act('choose','选择出镜人物',true));
  }
  function actors() {
    const options=[{id:'source',name:'沿用原片人物'},...(work.mode==='demo'?[{id:'example',name:'示例人物 · 阿栗'}]:[]),...lib.actors];
    return box('选择出镜人物','<form class="tf-form" data-form="board"><div class="rm-actors">'+options.map(a=>'<label><input type="radio" name="actor" value="'+esc(a.id)+'" '+((actor||work.actor_id||'source')===a.id?'checked':'')+'><img src="'+(a.id==='source'?href('frame-0'):'/api/remakes/actors/'+esc(a.id))+'" alt=""><span>'+esc(a.name)+'</span></label>').join('')+'</div>'+
      file('服装商品图（选填）','garment','image/jpeg,image/png,image/webp')+
      (work.garment_asset_id?'<label><input type="checkbox" name="keep" checked> 保留已有服装参考</label>':'')+'<button class="btn primary">生成人物分镜</button></form>'+
      (!lib.guest?'<details><summary>新增出镜人物</summary><form class="tf-form" data-form="actor"><label>人物名称<input name="name" required maxlength="80"></label>'+
      file('人物照片','photo','image/jpeg,image/png,image/webp')+file('声音样本（选填，2–15 秒）','voice','audio/wav,audio/mpeg,.wav,.mp3')+
      '<details><summary>方舟已认证素材（选填）</summary><label>人像素材 ID<input name="portrait_uri"></label><label>声音素材 ID<input name="voice_uri"></label></details><button class="btn">保存人物</button></form></details>':'')+act('back','返回分镜'));
  }
  function board() {
    return box('确认分镜','<p>'+esc(work.actor_name)+' · '+work.shots.length+' 镜</p><form class="tf-form" data-form="render">'+work.shots.map((s,i)=>'<fieldset><legend>第 '+(i+1)+' 镜 · '+esc(s.title)+'</legend><div class="rm-pairs"><figure>'+thumb(i,'frame','原片关键帧')+'<figcaption>原片 · '+shotTime(s.at)+'</figcaption></figure><figure>'+thumb(i,'board','复刻关键帧')+'<figcaption>复刻关键帧</figcaption></figure></div>'+
      '<label>镜头提示词<textarea name="prompt" rows="3" required maxlength="1500">'+esc(s.prompt)+'</textarea></label><label>台词<textarea name="dialogue" rows="2" maxlength="500">'+esc(s.dialogue)+'</textarea></label><label>成片时长（秒）<input name="seconds" type="number" required min="0.25" max="15" step="0.01" value="'+s.seconds+'"></label></fieldset>').join('')+
      (work.mode==='demo'?'<p class="muted">本地分镜样片 · 静音</p>':'<label>声音<select name="sound"><option value="native">模型配音</option>'+(work.has_voice?'<option value="actor">所选人物的声音</option>':'')+'<option value="silent">静音</option></select></label><label><input type="checkbox" name="motion" checked> 使用原片的无声动作参考</label>')+
      '<div class="rm-actions"><button class="btn primary" value="render">'+(work.mode==='demo'?'生成分镜样片':'确认并生成成片')+'</button><button class="btn" value="save">保存分镜</button>'+act('choose','更换人物或服装')+'</div></form><a href="/api/'+base+'/pack" download>下载已保存的分镜包</a>');
  }
  function compareAt(index=0) {
    const [reference,output]=root.querySelectorAll('.rm-pairs video');
    if(!reference||!output)return;
    if(!comparison){
      const align=(force=false)=>{
        const time=output.currentTime;
        let offset=0;
        const shot=work.shots.find((s,i)=>{if(time<offset+s.seconds||i===work.shots.length-1)return true;offset+=s.seconds;return false;});
        const speed=(shot.end-shot.start)/shot.seconds;
        const target=Math.min(shot.end,shot.start+(time-offset)*speed);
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
    output.currentTime=work.shots.slice(0,index).reduce((n,s)=>n+s.seconds,0);
    comparison(true);
    Promise.all([reference.play(),output.play()]).catch(err=>{root.querySelector('output').textContent=err.message;});
  }
  function motionReview(){
    const measured=m=>m?.status==='measured'?Number(m.spanPercent).toFixed(1)+'%':'未取得稳定测量';
    return '<details><summary>逐镜运动对照</summary><table class="records"><thead><tr><th>镜头</th><th>原片位移</th><th>成片位移</th></tr></thead><tbody>'+work.shots.map((s,i)=>
      '<tr><td><button type="button" class="btn" data-rm="compare" data-shot="'+i+'">播放第 '+(i+1)+' 镜</button></td><td>'+measured(s.source_motion)+'</td><td>'+measured(work.output_motion?.[i])+'</td></tr>').join('')+'</tbody></table></details>';
  }
  function completed() {
    return box('原片与成片','<div class="rm-pairs">'+player('original','参考原片')+player('final',work.mode==='demo'?'静音分镜样片':'生成成片')+'</div><div class="rm-actions">'+act('compare','同步对照播放')+'<a class="btn primary" href="'+href('final')+'?download=1" download>下载 MP4</a><a class="btn" href="/api/'+base+'/pack" download>下载分镜包</a>'+act('variant','用这套分镜做新版本')+'</div>'+motionReview());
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
        if(work.task?.error)body+='<p class="rm-status" role="alert">'+esc(work.task.error)+'</p>';
        if(work.stage==='source')body+=box('重新拆解原片','<form class="tf-form" data-form="retry"><label>补充口播<textarea name="transcript" maxlength="12000">'+esc(work.transcript||'')+'</textarea></label><button class="btn">重新拆解</button></form>');
        else if(work.stage==='complete')body+=completed();
        else body+='<div class="rm-work"><aside class="panel">'+player('original','参考原片')+'</aside><div>'+(choosing?actors():work.stage==='analyzed'?analysis():board())+'</div></div>';
        body+='<div class="rm-actions">'+act('delete','删除作品')+'</div>';
      }
    }
    comparison=null;
    root.innerHTML='<div class="rm">'+body+'<output class="rm-status" role="status">'+esc(message)+'</output></div>';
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
    try{await fn();}catch(e){root.querySelector('output').textContent=e.message;}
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
        if(Boolean(upload.size)===Boolean(url))throw Error('请选择一份 MP4 或粘贴一个链接');
        let r;
        if(upload.size){
          if(upload.size>25*1024*1024)throw Error('原片最多 25 MiB');
          const caption=new TextEncoder().encode(transcript);
          const res=await fetch('/api/remakes/upload?'+new URLSearchParams({title:upload.name,mode}),{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Transcript-Bytes':String(caption.length)},body:new Blob([caption,upload])});
          r=await res.json();if(!res.ok)throw Error(r.error);
        }else r=await get('remakes',{url,mode,transcript});
        location.hash=workLink(r.id);return;
      }
      if(action==='actor'){
        const photo=await fileData(d.get('photo'));if(!photo)throw Error('请选择人物照片');
        const r=await get('remakes/actors',{name:d.get('name'),photo,voice:await fileData(d.get('voice')),portrait_uri:d.get('portrait_uri'),voice_uri:d.get('voice_uri')});
        lib=await get('remakes');actor=r.id;message='人物已保存。';draw();return;
      }
      if(action==='retry')await get(base+'/analyze',{revision:work.revision,transcript:d.get('transcript')});
      if(action==='board'){await get(base+'/board',{actor_id:d.get('actor'),garment:await fileData(d.get('garment')),garment_name:d.get('garment')?.name,keep_garment:d.has('keep'),revision:work.revision});choosing=false;}
      if(action==='render'){
        const shots=Array.from(form.querySelectorAll('fieldset'),f=>({prompt:f.querySelector('[name=prompt]').value,dialogue:f.querySelector('[name=dialogue]').value,seconds:Number(f.querySelector('[name=seconds]').value)}));
        work=await get(base+'/save',{revision:work.revision,shots});message='分镜已保存。';
        if(submit!=='save')await get(base+'/render',{revision:work.revision,sound:d.get('sound')||'silent',motion:d.has('motion')});
      }
      await refresh();
    });
  });
  await refresh();
}
