import {localMessage} from './locale.js';
import {dashboardView} from './admin-dashboard.js';
import {mountProfit} from './profit.js';
import {mountCustomerOperations} from './customer-operations.js';
const e=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const statusText={running:'执行中',passed:'通过',failed:'失败',interrupted:'已中断',pending_key:'等待密钥'};
const actions={sync:'同步模型',probe:'测试连接',acceptance:'一键样例验收'};
const cases={en:'英文商品图 → 中文',zh:'中文商品图 → 英文',empty:'空白图',video:'双镜头视频'};

async function api(path,data){
  const res=await fetch('/api/admin/'+path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const body=await res.json();
  if(!res.ok)throw Error(body.error||'请求失败');
  return body;
}
const time=stamp=>stamp?new Date(stamp*1000).toLocaleString():'尚未同步';

export async function renderAdmin(root, initialTab='dashboard'){
  let config, selected, prompt, records=[], timer=0, weekly=null, ops=null;
  let tab=initialTab, message='',busy=false,watchId=null;
  let dashboard=null, month='', rankBy='metered', rankGroup='models', outputKind='film', reportRequest=0;
  async function loadSettings(){
    if(config)return;
    const [settings,jobs]=await Promise.all([api('settings'),api('jobs')]);
    config=settings;
    selected=config.providers.some(p=>p.name===config.active)?config.active:'bailian';
    prompt=config.prompts[0].name;
    records=jobs.items;
    if(records.some(r=>r.status==='running'))timer=setTimeout(poll,1200);
  }
  async function loadDashboard(){
    const request=++reportRequest;
    const params=new URLSearchParams({rank_by:rankBy});
    if(month)params.set('month',month);
    dashboard=null;
    message='';
    draw();
    try{
      const report=await api('dashboard?'+params);
      if(request!==reportRequest||tab!=='dashboard'||!root.isConnected)return;
      dashboard=report;
      month=report.month;
    }catch(err){
      if(request!==reportRequest||tab!=='dashboard'||!root.isConnected)return;
      message=err.message;
    }
    draw();
  }
  const provider=()=>config.providers.find(p=>p.name===selected);
  const stamp=()=>config.revision;
  function tell(text){message=text;const target=root.querySelector('[data-message]');if(target)target.textContent=text;}
  function history(rows){
    if(!rows.length)return '<p class="ca-muted">还没有运行记录。</p>';
    return rows.map(j=>'<details class="ca-run" '+(j.id===watchId?'open':'')+'><summary><strong>'+e(actions[j.kind])+'</strong><span>'+e(j.provider)+' · '+e(j.model)+'</span><b data-state="'+e(j.status)+'">'+e(statusText[j.status]||j.status)+'</b></summary><p>'+e(time(j.created))+' · 配置版本 '+Number(j.revision)+'</p>'+
      (j.error?'<p>'+e(j.error)+'</p>':'')+j.results.map(row=>{
        if(row.case)return '<div class="ca-case"><b>'+e(cases[row.case])+' · '+(row.passed?'通过':'失败')+'</b>'+(!row.passed&&row.expected?'<p>验收条件　'+e(row.expected)+'</p>':'')+'<pre>'+e(row.error||row.output?.result)+'</pre></div>';
        if(j.kind==='sync')return '<p>'+(row.state==='pending_key'?'服务商已响应，请填写密钥。':'已刷新 '+Number(row.count)+' 个模型，当前模型'+(row.listed?'在目录中。':'未列入目录。'))+'</p>';
        return '<p>样图首行识别结果　'+e(row.title)+'</p>';
      }).join('')+'<button type="button" class="btn" data-report="'+Number(j.id)+'">下载报告 JSON</button></details>').join('');
  }
  function options(p){
    const choices=p.entries.filter(r=>!r.inputs?.length||r.inputs.includes('image')||r.inputs.includes('vision'));
    return '<option value="">从已同步目录选择（'+choices.length+'）</option>'+choices.map(r=>'<option value="'+e(r.id)+'">'+e(r.id)+(r.inputs?.length?'':' · 输入类型待测')+'</option>').join('');
  }
  function providers(){
    const p=provider(),active=p.name===config.active;
    return '<div class="ca-layout"><nav class="ca-platforms" aria-label="云平台">'+config.providers.map(x=>'<button data-provider="'+e(x.name)+'" aria-pressed="'+(selected===x.name)+'"><strong>'+e(x.label)+'</strong><span>'+(x.name===config.active?'正在使用 · ':'')+(x.has_key?'已设密钥':'待填密钥')+'</span></button>').join('')+'</nav><section class="panel ca-editor"><h2>'+e(p.label)+'</h2><code>'+e(p.base)+'</code><form data-config><label>API key<input name="key" type="password" autocomplete="new-password" placeholder="'+(p.has_key?'已设置，留空保留':'输入服务端密钥')+'"></label><label>视觉模型<select name="catalog">'+options(p)+'</select><input required maxlength="250" name="model" value="'+e(p.model)+'" aria-label="模型 ID" placeholder="模型 ID 或专属接入点"></label><small data-sync-time>目录更新　'+e(time(p.synced_at))+'</small><label class="ca-check"><input type="checkbox" name="activate" '+(active?'checked disabled':'')+'>将此平台用于工作台视觉任务</label><label class="ca-check"><input type="checkbox" name="text" '+(active?'':'disabled ')+(active&&config.use_for_text?'checked':'')+'>同时用于数据问答与文本创作</label><div class="ca-actions"><button class="btn primary" type="submit">保存配置</button>'+(p.has_key?'<button class="btn" type="button" data-clear>清除密钥</button>':'')+'</div></form><div class="ca-test"><h3>连接与验收</h3><p>测试连接会发送一张英文样图。一键验收会提交中英文商品图、空白图和四秒视频的镜头采样，按所选平台计费。</p><details class="ca-fixtures"><summary>查看验收素材</summary><div>'+Object.entries(cases).map(([k,label])=>'<figure>'+(k==='video'?'<video controls preload="none" src="/api/admin/sample/video"></video>':'<img loading="lazy" src="/api/admin/sample/'+k+'" alt="'+e(label)+'">')+'<figcaption>'+e(label)+'</figcaption></figure>').join('')+'</div></details><div class="ca-actions">'+Object.entries(actions).map(([k,v])=>'<button class="btn" data-job="'+k+'" '+(k!=='sync'&&!p.has_key?'disabled':'')+'>'+v+'</button>').join('')+'<button type="button" class="btn" data-sync-all>同步全部目录</button></div></div><h3>最近运行</h3><div data-jobs></div></section></div>';
  }
  function prompts(){
    const p=config.prompts.find(x=>x.name===prompt);
    return '<section class="panel ca-editor"><h2>任务提示词</h2><form data-prompt-form><label>任务<select name="task">'+config.prompts.map(x=>'<option value="'+e(x.name)+'" '+(x.name===prompt?'selected':'')+'>'+e(x.label)+'</option>').join('')+'</select></label><label>模型指令<textarea name="body" required maxlength="6000" rows="7">'+e(p.text)+'</textarea></label><p>修改用于后续云端请求。图片坐标、镜头时间和 JSON 格式由程序校验。</p><div class="ca-actions"><button class="btn primary">保存提示词</button><button class="btn" type="button" data-reset '+(!p.custom?'disabled':'')+'>恢复默认提示词</button></div></form></section>';
  }
  function showJobs(){
    const box=root.querySelector('[data-jobs]');
    if(box)box.innerHTML=history(tab==='history'?records:records.filter(r=>r.provider===selected).slice(0,5));
  }
  function draw(){
    const tabs={dashboard:'运营总览',customers:'客户运营',profit:'客户盈利分析',providers:'预设视觉供应商',prompts:'提示词',history:'运行记录',weekly:'研究周报',operations:'运行与审计'};
    const nav='<nav class="ca-tabs ad-nav" aria-label="后台导航">'+Object.entries(tabs).map(([k,v])=>
      '<button class="btn" aria-pressed="'+(tab===k)+'" data-tab="'+k+'">'+v+'</button>').join('')+
      '<a class="btn" href="#admin?section=models">模型平台与分享链接 API</a><a class="btn" href="#tools?tool=capacity-review">监控额度审批</a><a class="btn" data-support-inbox href="#resources?section=support-inbox">支持工单</a></nav>';
    let view;
    if(tab==='dashboard'){
      view=dashboard?dashboardView(dashboard,rankGroup,e,outputKind):message?'<button class="btn" data-tab="dashboard" data-ui-label>重试</button>':'<div class="loading">正在读取数据…</div>';
    }else if(tab==='customers'||tab==='profit')view='<div data-customer-operations></div>';
    else if(tab==='providers')view=providers();
    else if(tab==='prompts')view=prompts();
    else if(tab==='weekly')view=weeklyReport()+trialPanel();
    else if(tab==='operations')view=operationsView();
    else view='<section class="panel ca-editor"><h2>运行记录</h2><div data-jobs></div></section>';
    root.innerHTML=nav+'<output class="ca-message" data-message role="status">'+e(message)+'</output>'+view;
    showJobs();
  }
  function operationsView(){
    if(!ops)return '';
    const section=(title,items)=>'<details><summary>'+title+'</summary><pre>'+e(JSON.stringify(items,null,2))+'</pre></details>';
    const retry=(kind,id,channel='')=>'<button class="btn" data-retry-kind="'+kind+'" data-retry-id="'+e(id)+'" data-channel="'+e(channel)+'">重新投递 '+e(id)+'</button>';
    return '<section class="panel"><h2>运行与审计</h2>'+section('HTTP 状态和延迟分布（毫秒）',[ops.requests_by_status,ops.request_ms_histogram])+
      section('队列和维护', [ops.jobs,ops.maintenance])+section('云模型费用（百万分之一美元）',ops.spend)+section('异常',ops.errors)+
      section('账单事件',ops.billing)+ops.billing.filter(x=>x.state==='failed').map(x=>retry('billing',x.event)).join('')+
      section('通知失败',ops.notifications)+ops.notifications.filter(x=>x.status==='failed').map(x=>retry('notification',x.aid,x.channel)).join('')+section('失败导出',ops.failed_exports)+ops.failed_exports.map(x=>retry('export',x.job)).join('')+section('最近访问',ops.audit)+'</section>';
  }
  function trialPanel(){
    if(!weekly.trials)return '';
    const tasks={leader:'找出榜首并解释变化',risk:'识别缺交或成本风险'};
    const rows=weekly.trials.map(r=>'<tr>'+[tasks[r.task],r.group,
      r.passed+' / '+r.participants+' · '+Math.round(10000*r.passed/r.participants)/100+'%',
      r.failed,r.timeouts,r.abandoned,r.prompted].map(v=>'<td>'+e(v)+'</td>').join('')+'</tr>').join('');
    const maxDate=[weekly.end,new Date().toISOString().slice(0,10)].sort()[0];
    return '<section class="panel ca-editor" data-trial-panel><h2>真人试用 · 五分钟独立判断</h2>'+
      '<p>从首次打开商品榜开始计时。300 秒内独立选对商品或识别风险，解释量价及关键依据，交付可复核的判断或文件，才算通过。主持人提示过、超时、放弃均保留在分母。每项任务、每组分别统计。</p>'+
      (rows?'<div class="table-wrap"><table class="records" data-weekly-trials><thead><tr>'+
        ['任务','测试组','独立通过 / 参加人数','时限内未通过','超时','放弃','其中曾提示'].map(v=>'<th>'+v+'</th>').join('')+
        '</tr></thead><tbody>'+rows+'</tbody></table></div>':'<p>本期尚无真人试用记录。</p>')+
      (maxDate<weekly.start?'':'<details><summary>录入匿名试用结果</summary>'+
      '<p>仅限主持人填写。每周每项任务、每个测试组内，给每位参与者分配一个独立编号。不要填写账户或客户信息。</p>'+
      '<form data-trial><div class="tf-inline"><label>试用日期（UTC）<input name="date" type="date" required min="'+e(weekly.start)+'" max="'+e(maxDate)+'" value="'+e(maxDate)+'"></label>'+
      '<label>任务<select name="trial_task">'+Object.entries(tasks).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('')+'</select></label>'+
      '<label>测试组<select name="group"><option>A</option><option>B</option></select></label>'+
      '<label>匿名编号<input required type="number" name="participant" min="1" max="9999"></label>'+
      '<label>实际耗时（秒）<input required type="number" name="seconds" min="0" max="86400"></label>'+
      '<label>结束状态<select required name="outcome"><option value="">请选择</option><option value="finished">完成核对</option>'+
      '<option value="timeout">超时停止</option><option value="abandoned">放弃</option></select></label></div>'+
      [['identified','选对商品或识别出任务风险'],['explained','解释量价和判断依据'],['delivered','交付可复核的结果'],['prompted','主持人给过提示']].map(([k,v])=>
        '<label class="ca-check"><input type="checkbox" name="'+k+'">'+v+'</label>').join('')+
      '<button class="btn primary">记录本次试用</button><output role="status"></output></form></details>')+'</section>';
  }
  async function recordTrial(f){
    const values=Object.fromEntries(new FormData(f)),out=f.querySelector('output');
    const {date,trial_task:task,group,participant,seconds,outcome}=values;
    const result={date,task,group,participant:Number(participant),seconds:Number(seconds),outcome};
    for(const key of ['identified','explained','delivered','prompted'])result[key]=!!values[key];
    out.textContent='正在保存…';
    try{
      const reply=await api('trials',result);
      const report=await api('weekly?'+new URLSearchParams({date:weekly.end}));
      if(!f.isConnected)return;
      weekly=report;
      root.querySelector('[data-trial-panel]').outerHTML=trialPanel();
      const next=root.querySelector('[data-trial]');
      next.closest('details').open=true;
      for(const key of ['trial_task','group','date'])next.elements[key].value=values[key];
      next.querySelector('output').textContent=reply.recorded?'已记录本次试用。':'本次试用已记录，未重复计入。';
      next.elements.participant.focus();
    }catch(err){out.textContent=err.message;}
  }
  function weeklyReport(){
    const pct=value=>value==null?'—':value+'%';
    const rate=(n,d)=>d?`${n} / ${d} · ${pct(Math.round(10000*n/d)/100)}`:'—';
    const usd=n=>n==null?'—':'$'+(n/1e6).toFixed(6);
    const summary=(key,labels,values)=>{
      const cohorts={demo:'演示数据',imported:'导入数据',other:'无榜单来源',home:'首次访问首页',intro:'产品介绍链接'};
      const rows=(weekly[key]||[]).map(r=>'<tr data-cohort="'+e(r.cohort)+'"><td>'+e(cohorts[r.cohort])+'</td>'+
        values(r).map(v=>'<td>'+e(v)+'</td>').join('')+'</tr>').join('');
      if(!rows)return '<p>本期暂无记录</p>';
      return '<div class="table-wrap"><table class="records" data-weekly-'+key+'><thead><tr>'+
        [key==='entries'?'入口':'数据来源',...labels].map(v=>'<th>'+e(v)+'</th>').join('')+'</tr></thead><tbody>'+rows+'</tbody></table></div>';
    };
    return '<section class="panel ca-editor"><h2>研究周报</h2><form data-weekly><label>统计截止日（UTC）<input required name="date" type="date" value="'+e(weekly.end)+'"></label><button class="btn">查看周报</button></form><p>'+e(weekly.start)+' — '+e(weekly.end)+'</p>'+
      '<div class="table-wrap"><table class="records" data-weekly-research><thead><tr>'+['数据来源','活跃工作区','首次完成选品','首次完成占比','跨日复访','跨日复访占比','首次入榜为空','首次打开商品榜','五分钟内完成','五分钟完成率'].map(v=>'<th>'+e(v)+'</th>').join('')+'</tr></thead><tbody>'+
      weekly.items.map(r=>'<tr data-cohort="'+r.cohort+'"><td data-ui-label>'+(r.cohort==='demo'?'演示数据':'导入数据')+'</td>'+[r.active,r.first_completed,pct(r.first_completed_pct),r.repeat_days,pct(r.repeat_pct),r.first_empty??'—',r.first_starts,r.within_300s,pct(r.within_300s_pct)].map(v=>'<td>'+e(v)+'</td>').join('')+'</tr>').join('')+
      '</tbody></table></div><p>活跃指查看过商品榜或详情，或在当天完成选品。完成选品指同一研究窗口查榜和详情后，收藏商品、保存判断或导出榜单。跨日复访按本周至少两个研究日统计。</p><p>五分钟完成率以本周首次打开该类来源商品榜的工作区为分母，包含空榜和未完成者。查找监控对象和全局搜索不计入榜。自首次入榜计满 300 秒，跨 UTC 截止日的完成仍计入首访周。</p>'+
      '<h2>官网首次体验</h2>'+summary('entries',['访客','切榜后做判断','直接做判断','进入工作台'],
        r=>[r.visitors,rate(r.switched,r.visitors),rate(r.direct,r.visitors),rate(r.board,r.visitors)])+
      '<p>按访客身份首次打开演示的入口分组。只记同一会话首次进入的页面。演示切榜不会计为打开商品榜。</p>'+
      '<h2>从选品判断到制作</h2>'+summary('outcomes',['五分钟内保存判断 / 首访','本周保存判断的工作区','七日内复核 / 已满七日','提交制作 / 保存判断','入榜至保存中位用时'],
        r=>[rate(r.decided,r.starts),r.owners,rate(r.reviewed,r.mature),rate(r.submitted,r.owners),r.median_seconds==null?"—":r.median_seconds+" 秒"])+
      '<p>按工作区去重。五分钟内需查榜、查看同一窗口的商品并保存理由。复核要求在另一个 UTC 日主动比对该组首次保存的判断，给足七日后归入保存周。提交制作指本周保存后提交同来源、市场、商品的场景图或微动任务。只看预览、报价不计入。中位用时只计本周首次入榜并在本周保存的工作区。</p>'+
      '<h2>从素材方案到交付</h2>'+summary('creation',['登录续作 / 访客预览','登录后预览','确认提交 / 预览','通过 / 提交','导出 / 通过','权益升级 / 预览'],
        r=>[rate(r.resumed,r.guests),r.previews,rate(r.submitted,r.previews),rate(r.approved,r.submitted),
          rate(r.exported,r.approved),r.upgraded==null?'—':rate(r.upgraded,r.previews)])+
      '<p>访客按会话去重，登录后须重开同一商品和研究范围。登录后按工作区去重，跟踪本周同款任务及导出，按当前审核状态统计。升级按预览后经订阅服务确认的权益提升统计，可含试用，不代表实收或归因。支付未配置时留空。</p>'+
      '<h2>脚本和交付质量</h2>'+summary('quality',['首稿可拍 / 已评估','24 小时内合格下载 / 已满 24 小时','已审核且下载','每份合格交付成本 · USD','错款或规格不符','无法核验','标记采用'],
        r=>[rate(r.shootable,r.graded),rate(r.delivered,r.mature),r.qualified??0,usd(r.delivery_cost),r.mismatch??0,r.unverified??0,r.adopted??0])+
      '<p>首稿按首次打分周计，每条脚本只算一次。场景图、微动按提交周统计，24 小时合格下载率保留失败与放弃。交付成本分摊到当前审核通过且已下载的不同版本，账单不全时留空。最后三列按质检发生周分别统计去重素材，同一版本可同时计入多列。</p>'+
      '<h2>发布前返工</h2>'+summary('publishing',['首版可发 / 已评估','修改后发布','弃用首版重做','记录用时','修改中位用时'],
        r=>[rate(r.ready,r.graded),r.reworked,r.abandoned,r.timed,r.median_minutes==null?'—':r.median_minutes+' 分钟'])+
      '<p>仅计自愿分享的成品评估和修改时长。按同一判断、登记人、平台和发布编号去重。评估和用时分别计入首次有效分享周，样本由用户自选。</p>'+
      '<h2>商品素材成本 · USD</h2>'+summary('production',['任务','当前通过或采用','已导出','已计量费用','待结或未知任务','每件通过素材成本'],
        r=>[r.jobs,r.approved,r.exported,usd(r.charged_micros),r.unsettled,usd(r.unit_micros)])+
      '<p>按场景图和微动提交周统计，取消除外。已计量费用包含失败与重试，按当前通过件数分摊。存在个人平台、在途、未计量任务或无通过件时，单件成本留空。审核、导出和结算进度会更新过往周报。</p></section>';
  }
  async function poll(){
    clearTimeout(timer);
    if(!root.isConnected)return;
    try{
      const synced=new Set(records.filter(r=>r.kind==='sync'&&r.status==='passed').map(r=>r.id));
      records=(await api('jobs')).items;
      if(records.some(r=>!synced.has(r.id)&&r.kind==='sync'&&r.status==='passed')){
        config=await api('settings');
        const select=root.querySelector('[name=catalog]');
        if(select){select.innerHTML=options(provider());root.querySelector('[data-sync-time]').textContent='目录更新　'+time(provider().synced_at);}
      }
      showJobs();
    }catch(err){tell(err.message);}
    if(records.some(r=>r.status==='running'))timer=setTimeout(poll,1200);
  }
  async function perform(fn){
    if(busy)return;busy=true;
    try{await fn();}catch(err){tell(err.message);}finally{busy=false;}
  }
  root.onclick=event=>{
    const btn=event.target.closest('button');if(!btn)return;
    if(btn.dataset.tab==='customers'||btn.dataset.tab==='profit'||btn.dataset.costCustomer||btn.dataset.profitCustomer){
      if(busy)return;
      tab=btn.dataset.tab||(btn.dataset.profitCustomer?'profit':'customers');message='';draw();
      const mount=tab==='profit'?mountProfit:mountCustomerOperations;
      mount(root.querySelector('[data-customer-operations]'),api,e,month,value=>{month=value;},btn.dataset.profitCustomer||btn.dataset.costCustomer);
      return;
    }
    if(btn.dataset.tab==='dashboard'||btn.dataset.period){
      if(busy)return;
      tab='dashboard';
      if(btn.dataset.period)month=btn.dataset.period;
      loadDashboard();return;
    }
    if(btn.dataset.outputKind && dashboard){
      outputKind=btn.dataset.outputKind;
      draw();
      root.querySelector('[data-output-kind="'+outputKind+'"]').focus();
      return;
    }
    if(btn.dataset.group && dashboard){
      rankGroup=btn.dataset.group;
      draw();
      root.querySelector('[data-group="'+rankGroup+'"]').focus();
      return;
    }
    if(btn.dataset.tab==='operations'||btn.dataset.retryKind){
      perform(async()=>{if(btn.dataset.retryKind)await api('retry',btn.dataset.retryKind==='billing'?{event:btn.dataset.retryId}:btn.dataset.retryKind==='export'?{job:Number(btn.dataset.retryId)}:{aid:Number(btn.dataset.retryId),channel:btn.dataset.channel});
        ops=await api('operations');tab='operations';draw();});return;
    }
    if(btn.dataset.tab==='weekly'){perform(async()=>{weekly=await api('weekly');tab='weekly';message='';draw();});return;}
    if(btn.dataset.tab){perform(async()=>{
      await loadSettings();
      if(btn.dataset.tab==='history')records=(await api('jobs')).items;
      tab=btn.dataset.tab;message='';draw();
    });return;}
    if(btn.dataset.provider){if(busy)return;selected=btn.dataset.provider;message='';draw();return;}
    if(btn.dataset.report){
      const row=records.find(r=>r.id===Number(btn.dataset.report));if(!row)return;
      const url=URL.createObjectURL(new Blob([JSON.stringify(row,null,2)],{type:'application/json'}));
      const a=document.createElement('a');a.href=url;a.download='tikflowso-'+row.provider+'-'+row.id+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);return;
    }
    if(btn.hasAttribute('data-sync-all'))perform(async()=>{
      const outcomes=await Promise.allSettled(config.providers.map(p=>api('jobs',{provider:p.name,kind:'sync',revision:stamp()})));
      const count=outcomes.filter(r=>r.status==='fulfilled').length;
      tab='history';message=count+' / '+outcomes.length+' 个模型目录同步任务已提交。';draw();await poll();
    });
    if(btn.dataset.job)perform(async()=>{
      const form=root.querySelector('[data-config]');
      if(form.elements.key.value||form.elements.model.value!==provider().model){tell('请先保存输入的密钥和模型，再执行测试。');return;}
      const job=await api('jobs',{provider:selected,kind:btn.dataset.job,revision:stamp()});
      watchId=job.id;tell('任务已提交，可在运行记录中查看结果。');await poll();
    });
    if(btn.hasAttribute('data-clear')&&confirm(localMessage('清除此平台密钥？')))perform(async()=>{
      await api('provider',{revision:stamp(),provider:selected,model:provider().model,clear_key:true});
      config=await api('settings');message='密钥已清除。';draw();
    });
    if(btn.hasAttribute('data-reset'))perform(async()=>{
      await api('prompt',{revision:stamp(),name:prompt,reset:true});config=await api('settings');message='已恢复默认提示词。';draw();
    });
  };
  root.onchange=ev=>{
    if(ev.target.name==='dashboard_month'){
      if(!ev.target.reportValidity())return;
      month=ev.target.value;loadDashboard();return;
    }
    if(ev.target.name==='rank_by'){rankBy=ev.target.value;loadDashboard();return;}
    if(ev.target.name==='activate')root.querySelector('[name=text]').disabled=!ev.target.checked;
    if(ev.target.name==='catalog'&&ev.target.value)root.querySelector('[name=model]').value=ev.target.value;
    if(ev.target.name==='task'){prompt=ev.target.value;message='';draw();}
  };
  root.onsubmit=ev=>{
    ev.preventDefault();const f=ev.target;
    perform(async()=>{
      if(f.hasAttribute('data-trial'))return recordTrial(f);
      if(f.hasAttribute('data-weekly')){
        weekly=await api('weekly?'+new URLSearchParams({date:f.elements.date.value}));draw();return;
      }else if(f.hasAttribute('data-config')){
        await api('provider',{provider:selected,revision:stamp(),model:f.elements.model.value,key:f.elements.key.value,activate:f.elements.activate.checked,use_for_text:f.elements.text.checked});
        f.elements.key.value='';message='配置已保存并生效。';
      }else{await api('prompt',{name:prompt,revision:stamp(),text:f.elements.body.value});message='提示词已保存并生效。';}
      config=await api('settings');draw();
    });
  };
  if(tab==='dashboard')await loadDashboard();
  else {await loadSettings();draw();}
}
