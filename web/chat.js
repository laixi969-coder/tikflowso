import {researchSender} from './research-request.js';
let chatListeners;
const copy={
  title:['数据助手','Data assistant'],history:['历史对话','Chat history'],fresh:['新对话','New chat'],remove:['删除对话','Delete chat'],askRemove:['永久删除所选对话？','Permanently delete this chat?'],
  library:['研究模板','Research templates'],all:['全部模板','All templates'],general:['自由提问','Free question'],
  question:['研究问题','Research question'],focus:['对象名称、ID 或品类（可选）','Object name, ID or category (optional)'],
  comments:['已授权的评论，每行一条（可选）','Authorized comments, one per line (optional)'],
  productComments:['首款候选商品的已授权评论，每行一条。留空使用商品评价。','Authorized comments for the first product, one per line. Leave blank to use product reviews.'],
  run:['查询数据','Run query'],runSkill:['运行模板','Run template'],edit:['编辑草稿','Edit draft'],
  download:['下载文本','Download text'],draft:['工作草稿','Working draft'],
  useCue:['用这条线索写脚本','Draft a script from this cue'],clearCue:['改用其他线索','Choose another cue'],
  product:['目标商品 ID','Target product ID'],creator:['达人筛选（可选）','Filter creators (optional)'],
  language:['稿件语言','Draft language'],automatic:['跟随界面','Use interface language'],
  save:['保存此稿','Save draft'],produce:['保存此稿并制作','Save and create assets'],
  saved:['已保存','Saved'],unsaved:['改动未保存','Unsaved changes'],review:['首稿可直接拍摄？（选填，保存后锁定）','Ready to film as written? (Optional, final once saved)'],
  unknown:['未评估','Not assessed'],yes:['是','Yes'],no:['否','No'],
  versions:['载入已保存版本','Load a saved version'],replace:['放弃未保存的改动并载入所选版本？','Discard unsaved changes and load this version?'],
  local:['本地模板按所选对象、市场和日期查询。可用筛选字段限定对象，再编辑生成的草稿。','Local templates use the selected objects, market and dates. Set the object filter to narrow the results, then edit the generated draft.'],
  cloud:['工作区授权后，提问与当前查询结果会发送到指定模型。评论和历史对话由账户页单独控制。','The designated model receives the question and current evidence when the workspace permits it. Account settings control comments and conversation history.'],
  blind:['盲选最近两版','Blind review of last two versions'],prefer:['选','Choose'],preferred:['本次选择','Selected'],
  neither:['两版都需修改','Both need changes'],dismiss:['关闭','Close'],adopt:['载入所选稿','Load selected draft'],
  criteria:['请同事先看稿，再看版本号。哪一版更快说清顾虑、给出能拍的证据，且没有多承诺？选择仅供本次编辑。','Hide version numbers until your reviewer picks. Which draft gets to the question sooner and shows evidence without overpromising? Choices stay in this editor.'],
  day:['天','days'],brief:['渠道、受众与目标（可选）','Channel, audience & goal (optional)'],
  channel:['渠道','Channel'],audience:['受众','Audience'],goal:['目标','Goal'],
  note:['小红书','Xiaohongshu'],video:['短视频','Short video'],live:['抖音直播','Douyin Live'],
  saves:['收藏','Saves'],clicks:['商品点击','Product clicks'],discussion:['评论','Comments']
};
const questions=[
  ['哪个商品销量最高？','Which products sell the most?'],
  ['哪些达人涨粉最快？','Which creators gained followers?'],
  ['市场概览','Market overview']
];

export async function renderChat(root,c,{get,form,panel,esc,scopeFor,mountForm,show}){
  const [config,history,library]=await Promise.all([get('config'),get('assistant/chats'),get('assistant/skills')]);
  const lang=()=>document.documentElement.lang==='en-US'?'en':'zh';
  const word=key=>copy[key][lang()==='en'?1:0];
  const label=key=>'<span data-chat-label="'+key+'">'+esc(word(key))+'</span>';
  const skills=new Map(library.items.map(s=>[s.id,s]));
  const groups=new Map(library.groups.map(g=>[g.id,g]));
  if(!document.querySelector('#chat-styles')){
    const css=document.createElement('link');css.id='chat-styles';css.rel='stylesheet';css.href='/chat.css';document.head.append(css);
  }
  let active='',category='',loaded=[],version=0,selectedCue=null;
  let submitResearch=researchSender();
  const edits=new Map();
  const choice=(name,options)=>'<label>'+label(name)+'<select name="'+name+'"><option value="">—</option>'+
    options.map(k=>'<option value="'+k+'" data-chat-label="'+k+'"></option>').join('')+'</select></label>';
  root.innerHTML=panel(label('title'),
    '<div class="tf-inline"><label>'+label('history')+' <select data-history><option value="">'+esc(word('fresh'))+'</option></select></label><button type="button" class="btn" data-new>'+label('fresh')+'</button><button type="button" class="btn" data-remove-chat>'+label('remove')+'</button></div>'+ 
    '<div data-turns></div>'+form('gen',
      '<div class="tf-inline">'+questions.map((_,i)=>'<button type="button" class="btn" data-question="'+i+'"></button>').join('')+'</div>'+
      '<div data-skill-fields hidden><div class="tf-inline"><strong data-selected-skill></strong><button class="btn" type="button" data-clear-skill>'+label('general')+'</button></div>'+
      '<div data-product-field hidden><label>'+label('product')+'<input name="product_id" maxlength="160"></label></div>'+
      '<div data-language-field hidden><label>'+label('language')+'<select name="language"><option value="" data-chat-label="automatic"></option><option value="zh-CN">中文</option><option value="en-US">English</option></select></label></div>'+
      '<details data-brief hidden><summary>'+label('brief')+'</summary><div class="tf-inline">'+
      choice('channel',['note','video','live'])+'<label>'+label('audience')+'<input name="audience" maxlength="80"></label>'+
      choice('goal',['saves','clicks','discussion'])+'</div></details>'+
      '<label data-focus-field>'+label('focus')+'<input name="focus" maxlength="160"></label>'+
      '<div data-selected-cue hidden><p data-source-text></p><button type="button" class="btn" data-clear-cue>'+label('clearCue')+'</button></div>'+
      '<label data-comments-field hidden>'+label('comments')+'<textarea rows="4" name="comments" maxlength="6000"></textarea></label></div>'+
      '<label>'+label('question')+'<textarea name="text" rows="3" maxlength="8000" required></textarea></label>'+
      '<p class="muted tf-note">'+label(config.model?'cloud':'local')+'</p>',word('run'))) +
    panel(label('library'),'<div class="tf-inline" data-groups></div><div class="research-skill-grid" data-skill-grid></div>');
  const select=root.querySelector('[data-history]'),newChat=root.querySelector('[data-new]'),turns=root.querySelector('[data-turns]');
  const input=root.querySelector('[name=text]'),focus=root.querySelector('[name=focus]'),comments=root.querySelector('[name=comments]');
  const product=root.querySelector('[name=product_id]'),cueBox=root.querySelector('[data-selected-cue]');
  let productId=c.params?.product_id;
  const send=root.querySelector('button[type=submit]'),output=root.querySelector('output');
  for(const h of history.items)select.add(new Option(h.title,h.id));
  function renderLibrary(){
    const language=lang();
    const filterButton=(id,text)=>'<button class="btn" type="button" data-group="'+id+'" aria-pressed="'+(category===id)+'">'+esc(text)+'</button>';
    root.querySelector('[data-groups]').innerHTML=filterButton('',word('all'))+library.groups.map(g=>filterButton(g.id,g[language])).join('');
    root.querySelector('[data-skill-grid]').innerHTML=library.items.filter(s=>!category||s.group===category).map(s=>
      '<button type="button" class="research-skill" data-skill="'+s.id+'" aria-pressed="'+(active===s.id)+'"><strong>'+esc(s.title[language])+
      '</strong><span>'+esc(s.prompt[language])+'</span></button>').join('');
  }
  function selectSkill(id,replaceText=true,cue=null){
    const before=skills.get(active),skill=skills.get(id);
    if(replaceText)selectedCue=cue;
    active=skill?id:'';
    root.querySelector('[data-skill-fields]').hidden=!skill;
    root.querySelector('[data-product-field]').hidden=id!=='creator_fit';
    root.querySelector('[data-language-field]').hidden=!['video_script','community'].includes(id);
    const brief=root.querySelector('[data-brief]');
    brief.hidden=root.querySelector('[data-language-field]').hidden;
    if(replaceText && brief.hidden){
      brief.open=false;
      brief.querySelectorAll('input,select').forEach(field=>field.value='');
    }
    const focusLabel=root.querySelector('[data-focus-field] span');
    focusLabel.dataset.chatLabel=id==='creator_fit'?'creator':'focus';
    focusLabel.textContent=word(focusLabel.dataset.chatLabel);
    cueBox.hidden=!selectedCue;
    focus.readOnly=!!selectedCue;
    if(selectedCue){
      const {scope,cue}=selectedCue;
      cueBox.querySelector('p').textContent=[scope.source,scope.market,scope.date,scope.days+' '+word('day'),cue.source,cue.text].join(' · ');
    }
    const field=root.querySelector('[data-comments-field]');
    field.hidden=!skill?.comments||!!selectedCue;
    const commentLabel=field.querySelector('span');
    commentLabel.dataset.chatLabel=id==='interest'?'comments':'productComments';
    commentLabel.textContent=word(commentLabel.dataset.chatLabel);
    root.querySelector('[data-selected-skill]').textContent=skill?groups.get(skill.group)[lang()]+' · '+skill.title[lang()]:'';
    send.textContent=word(skill?'runSkill':'run');
    if(replaceText){
      if(skill||before){
        input.value=skill?skill.prompt[lang()]:'';
        focus.value=skill?.kind==='products'?selectedCue?.product_id||productId||'':'';
        product.value=id==='creator_fit'?productId||'':'';
        comments.value='';
      }
    }
    renderLibrary();
  }
  function saveControls(a,i){
    if(!a.turn||!a.draft||!a.product_id||!['video_script','community'].includes(a.skill))return '';
    const review=a.skill==='video_script'?'<label>'+esc(word('review'))+'<select data-shootable '+(a.shootable!=null?'disabled':'')+'>'+
      [['','unknown'],['1','yes'],['0','no']].map(([v,key])=>'<option value="'+v+'" '+(v===(a.shootable==null?'':String(Number(a.shootable)))?'selected':'')+'>'+esc(word(key))+'</option>').join('')+'</select></label>':'';
    const versions=a.revision>1?'<label>'+esc(word('versions'))+'<select data-load-version="'+i+'">'+
      Array.from({length:a.revision},(_,j)=>'<option value="'+(a.revision-j)+'">v'+(a.revision-j)+'</option>').join('')+'</select></label>':'';
    const blind=versions?'<button type="button" class="btn" data-blind="'+i+'">'+esc(word('blind'))+'</button>':'';
    return versions+blind+review+'<div class="tf-inline"><button type="button" class="btn" data-save-draft="'+i+'">'+esc(word('save'))+'</button>'+
      '<button type="button" class="btn primary" data-save-draft="'+i+'" data-produce>'+esc(word('produce'))+'</button>'+
      '<small role="status" data-save-status>'+esc(edits.has(i)?word('unsaved'):a.revision?word('saved')+' v'+a.revision:'')+'</small></div>';
  }
  function renderTurns(){
    const opened=new Set([...turns.querySelectorAll('details[open] textarea')].map(el=>Number(el.dataset.draft)));
    turns.innerHTML=loaded.map((a,i)=>{
      const refs=(a.references||[]).filter(r=>r.href?.startsWith('#')).map(r=>'<a href="'+esc(r.href)+'">'+esc(r.label)+'</a>').join(' · ');
      const cue=a.skill==='opportunity'&&a.cue&&a.product_id&&a.turn&&!a.needs_input?
        (a.cues?.length>1?'<label>'+esc(word('clearCue'))+'<select data-cue-choice="'+i+'">'+a.cues.map((row,index)=>
          '<option value="'+index+'">'+esc(row.source+' · '+row.text.slice(0,120))+'</option>').join('')+'</select></label>':'')+
        '<p><button type="button" class="btn primary" data-use-cue="'+i+'">'+esc(word('useCue'))+'</button></p>':'';
      const draft=a.skill&&!a.needs_input?'<details class="research-draft" '+(opened.has(i)?'open':'')+'><summary>'+esc(word('edit'))+(a.revision?' · v'+a.revision:'')+'</summary><label>'+esc(word('draft'))+'<textarea rows="9" data-draft="'+i+'">'+esc(edits.get(i)??a.draft??a.result)+'</textarea></label>'+
        saveControls(a,i)+'<button type="button" class="btn" data-download-draft="'+i+'">'+esc(word('download'))+'</button></details>':'';
      return '<article class="research-turn"><h3>'+esc(a.question)+'</h3><small>'+esc([a.scope.source,a.scope.market,a.scope.date,a.scope.days+' '+word('day'),a.mode].filter(Boolean).join(' · '))+'</small>'+
        '<p data-source-text>'+esc(a.result)+'</p>'+refs+cue+draft+'</article>';
    }).join('');
  }
  turns.oninput=e=>{
    if(!e.target.hasAttribute('data-draft'))return;
    const i=Number(e.target.dataset.draft),a=loaded[i];
    if(e.target.value===a.draft)edits.delete(i);else edits.set(i,e.target.value);
    const status=e.target.closest('details').querySelector('[data-save-status]');
    if(status)status.textContent=edits.has(i)?word('unsaved'):a.revision?word('saved')+' v'+a.revision:'';
  };
  async function changeDraft(button,load){
    const i=Number(load?button.dataset.loadVersion:button.dataset.saveDraft),a=loaded[i];
    const box=button.closest('details'),status=box.querySelector('[data-save-status]');
    const target={chat:Number(select.value),turn:a.turn,revision:load?Number(button.value):a.revision||0};
    if(load&&edits.has(i)&&!window.confirm(word('replace'))){button.value=String(a.revision);return;}
    const score=box.querySelector('[data-shootable]')?.value;
    const request={...target,draft:edits.get(i)??a.draft,shootable:score?score==='1':null};
    const controls=box.querySelectorAll('textarea,button,select:not(:disabled)');
    controls.forEach(el=>el.disabled=true);
    try{
      const result=load?await get('assistant/draft?'+new URLSearchParams(target)):await get('assistant/draft',request);
      if(loaded[i]!==a||!box.isConnected)return;
      if(load){
        box.querySelector('textarea').value=result.draft;
        if(result.revision===a.revision)edits.delete(i);else edits.set(i,result.draft);
        status.textContent='v'+result.revision+(edits.has(i)?' · '+word('unsaved'):'');
        return;
      }
      edits.delete(i);
      Object.assign(a,result);
      renderTurns();
      if(button.hasAttribute('data-produce')){
        const {chat,turn,revision,product_id,scope,decision_id,decision_version}=result;
        location.hash='creative?'+new URLSearchParams({tool:'content',...scope,product_id,chat,turn,revision,
          ...(decision_id?{decision_id,decision_version}:{})});
      }
    }catch(err){show(status,err.message,true);}
    finally{controls.forEach(el=>el.disabled=false);}
  }
  async function compareDrafts(button) {
    const i=Number(button.dataset.blind), a=loaded[i], box=button.closest('details');
    const dialog=document.createElement('dialog');
    dialog.className='draft-compare';
    button.disabled=true;
    try {
      const pair=await Promise.all([a.revision-1,a.revision].map(revision=>get('assistant/draft?'+
        new URLSearchParams({chat:select.value,turn:a.turn,revision}))));
      if(!button.isConnected || loaded[i]!==a)return;
      if(crypto.getRandomValues(new Uint8Array(1))[0]&1)pair.reverse();
      dialog.innerHTML='<h3>'+esc(word('blind'))+'</h3><p>'+esc(word('criteria'))+'</p><div class="draft-pair">'+
        pair.map((r,n)=>'<section><strong>'+('AB'[n])+'</strong><p data-source-text>'+esc(r.draft)+'</p>'+
        '<button type="button" class="btn" data-vote="'+n+'">'+esc(word('prefer'))+' '+('AB'[n])+'</button></section>').join('')+
        '</div><footer><button type="button" class="btn" data-vote="both">'+esc(word('neither'))+'</button>'+
        '<button type="button" class="btn" data-dismiss>'+esc(word('dismiss'))+'</button></footer>';
      dialog.addEventListener('close',()=>dialog.remove());
      dialog.onclick=event=>{
        if(event.target.hasAttribute('data-dismiss'))return dialog.close();
        if(event.target.hasAttribute('data-adopt')){
          const selectVersion=box.querySelector('[data-load-version]');
          selectVersion.value=event.target.dataset.adopt;
          dialog.close();
          return changeDraft(selectVersion,true);
        }
        const vote=event.target.dataset.vote;
        if(vote===undefined)return;
        dialog.querySelectorAll('[data-vote]').forEach(b=>b.remove());
        dialog.querySelectorAll('section strong').forEach((el,n)=>{
          el.textContent+=' · v'+pair[n].revision;
          if(String(n)===vote)el.textContent+=' · '+word('preferred');
        });
        if(vote!=='both') dialog.querySelector('footer').insertAdjacentHTML('afterbegin',
          '<button type="button" class="btn primary" data-adopt="'+pair[vote].revision+'">'+esc(word('adopt'))+'</button>');
      };
      root.append(dialog);
      dialog.showModal();
    }catch(err){show(box.querySelector('[data-save-status]'),err.message,true);}
    finally{button.disabled=false;}
  }

  turns.onchange=e=>{if(e.target.hasAttribute('data-load-version'))changeDraft(e.target,true);};
  turns.onclick=e=>{
    const blind=e.target.closest('[data-blind]');
    if(blind)return compareDrafts(blind);
    const use=e.target.closest('[data-use-cue]');
    if(use){
      if(!send.disabled){
        const turn=loaded[Number(use.dataset.useCue)];
        const cue_index=Number(use.closest('article').querySelector('[data-cue-choice]')?.value||0);
        selectSkill('video_script',true,{...turn,cue_index,cue:turn.cues?.[cue_index]||turn.cue});
        input.focus();
      }
      return;
    }
    const save=e.target.closest('[data-save-draft]');
    if(save)return changeDraft(save,false);
    const button=e.target.closest('[data-download-draft]');
    if(!button)return;
    const i=Number(button.dataset.downloadDraft),a=loaded[i];
    const lines=[edits.get(i)??a.draft??a.result];
    if(!a.draft)lines.push(...(a.references||[]).map(r=>r.label+' '+new URL(r.href,location.href).href));
    const url=URL.createObjectURL(new Blob([lines.join('\n')],{type:'text/plain;charset=utf-8'}));
    const anchor=document.createElement('a');anchor.href=url;anchor.download='tikflowso-'+a.skill+'.txt';anchor.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
  function localize(){
    const selected=skills.get(active);
    if(selected&&[selected.prompt.zh,selected.prompt.en].includes(input.value))input.value=selected.prompt[lang()];
    root.querySelectorAll('[data-chat-label]').forEach(el=>el.textContent=word(el.dataset.chatLabel));
    root.querySelectorAll('[data-question]').forEach(b=>b.textContent=questions[Number(b.dataset.question)][lang()==='en'?1:0]);
    select.options[0].textContent=word('fresh');
    selectSkill(active,false);renderTurns();
  }
  localize();
  chatListeners?.abort();chatListeners=new AbortController();
  const signal=chatListeners.signal;
  window.addEventListener('tikflowso:locale',localize,{signal});
  window.addEventListener('hashchange',()=>chatListeners.abort(),{once:true,signal});
  root.querySelector('[data-groups]').onclick=e=>{
    const b=e.target.closest('[data-group]');if(b){category=b.dataset.group;renderLibrary();}
  };
  root.querySelector('[data-skill-grid]').onclick=e=>{
    const b=e.target.closest('[data-skill]');if(!b||send.disabled)return;
    selectSkill(b.dataset.skill);input.focus();
  };
  root.querySelector('[data-clear-skill]').onclick=()=>{if(!send.disabled){selectSkill('');input.focus();}};
  root.querySelector('[data-clear-cue]').onclick=()=>{if(!send.disabled){selectSkill('video_script');comments.focus();}};
  async function switchChat(){
    productId=null;submitResearch=researchSender();
    const token=++version;
    loaded=[];edits.clear();selectSkill('');renderTurns();input.value='';show(output,'');send.disabled=!!select.value;
    if(!select.value)return;
    try{const data=await get('assistant/chats?chat='+encodeURIComponent(select.value));if(token===version){loaded=data.turns;renderTurns();}}
    catch(e){if(token===version){select.value='';show(output,e.message,true);}}
    finally{if(token===version)send.disabled=false;}
  }
  root.querySelector('[data-remove-chat]').onclick=async()=>{
    if(!select.value||select.disabled||!window.confirm(word('askRemove')))return;
    try{await get('assistant/chats/remove',{chat:select.value});select.remove(select.selectedIndex);select.value='';await switchChat();}
    catch(e){show(output,e.message,true);}
  };
  select.onchange=switchChat;
  newChat.onclick=()=>{select.value='';switchChat();input.focus();};
  root.querySelectorAll('[data-question]').forEach(b=>b.onclick=()=>{if(!send.disabled){selectSkill('');input.value=b.textContent;input.form.requestSubmit();}});
  mountForm(root,'gen',async(d,out)=>{
    select.disabled=newChat.disabled=true;
    try{
      const params=active?{skill:active,focus:d.focus}:{};
      if(d.language&&['video_script','community'].includes(active))params.language=d.language;
      if(selectedCue)Object.assign(params,{exact:true,cue_turn:selectedCue.turn,cue_index:selectedCue.cue_index});
      else if(active==='creator_fit')params.product_id=d.product_id.trim();
      else{
        if(skills.get(active)?.comments)params.comments=d.comments;
        if(productId&&productId===d.focus&&skills.get(active)?.kind==='products'){
          params.exact=true;
          const {decision_id,decision_version}=c.params;
          if(decision_id)Object.assign(params,{decision_id,decision_version});
        }
      }
      if(['video_script','community'].includes(active)){
        const en=(d.language||document.documentElement.lang)==='en-US';
        const instructions=['channel','audience','goal'].filter(k=>d[k]?.trim()).map(k=>{
          const value=k==='audience'?d[k].trim():copy[d[k]][+en];
          return copy[k][+en]+(en?': ':'：')+value+(en?'.':'。');
        });
        if(instructions.length)d.text+='\n'+instructions.join(en?' ':'');
      }
      const a=await submitResearch({...scopeFor(selectedCue?.scope||c),...params,text:d.text,locale:document.documentElement.lang,chat:select.value||null},
        body=>get('assistant/ask',body));
      if(!select.value){select.add(new Option(d.text.trim().slice(0,80),a.chat),1);select.value=String(a.chat);}
      loaded.push({...a,question:d.text});
      if(!a.cloud_failed&&!a.needs_input){selectSkill('');input.value='';}
      renderTurns();show(out,a.mode);
    }finally{select.disabled=newChat.disabled=false;}
  });
  const requested=String(c.params?.chat||'');
  if(!requested && productId && (skills.get(c.params.skill)?.kind==='products'||c.params.skill==='creator_fit'))selectSkill(c.params.skill);
  if(!requested && productId && active==='video_script' && c.params.shot){
    input.value=c.params.shot.slice(0,input.maxLength);
  }
  if(requested&&history.items.some(h=>String(h.id)===requested)){select.value=requested;await switchChat();}
}
