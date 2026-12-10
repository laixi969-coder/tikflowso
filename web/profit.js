import {money,number,label,table,cells,card,empty} from './admin-dashboard.js';
import {localeTag} from './locale.js';

const kinds={receipt:'线下实收',refund:'线下退款',external_model:'未入调用账的模型费用',labor:'交付人工',render:'渲染与算力',storage:'存储与带宽',vendor:'外包交付',fees:'支付手续费',tax:'代收税费',other:'其他直接成本'};
const outcomes={profit:'盈利',loss:'亏损',even:'持平',idle:'无收支',unpriced:'待折算',unchecked:'待核对'};
const plans={free:'Free',pro:'Pro',team:'Team',unknown:'历史套餐待补'};
const columns=['实收','退款','净实收','模型消耗','其他交付成本','毛利','毛利率'];
const note=t=>'<p class="ad-note">'+label(t)+'</p>';
const button=(act,title)=>'<button type="button" class="btn" data-paction="'+act+'">'+label(title)+'</button>';
const option=(key,title,selected)=>'<option value="'+key+'" data-ui-label'+(key===selected?' selected':'')+'>'+title+'</option>';
const select=(name,values,selected)=>'<select name="'+name+'">'+Object.entries(values).map(([k,v])=>option(k,v,selected)).join('')+'</select>';
const dollars=v=>v<0?'−'+money(-v):money(v);
const rate=v=>v==null?'—':v.toLocaleString(localeTag(),{maximumFractionDigits:2})+'%';
const rowAmounts=r=>cells([r.unpriced_receipts?'—':dollars(r.receipts),r.unpriced_refunds?'—':dollars(r.refunds),r.fx?'—':dollars(r.net),dollars(r.model),dollars(r.direct),
  r.fx?'—':'<strong class="'+(r.gross<0?'pf-loss':r.gross>0?'pf-profit':'')+'">'+dollars(r.gross)+'</strong>',rate(r.margin)]);
const method='现金口径（USD）：净实收＝实收－退款，毛利＝净实收－模型消耗－其他直接交付成本。毛利率＝毛利÷净实收。净实收小于或等于零时仅展示毛利额。';
const basis='套餐按所选月末（本月截至今天）归组。套餐毛利率按合计金额计算。待折算行只展示已知金额。';
const scope='范围为注册客户工作区，排除平台管理员。未核对的结果为暂算；模型预留和待处理退款单列，尚未计入毛利。';
const headers=['期末套餐','客户数','已核对客户',...columns];
const reviewState=r=>label(r.verified?'已核对':'暂算');
function overview(r,state,esc){
  const filters='<form class="ac-filters" data-profit-filter><label>'+label('统计月份')+'<input type="month" required name="month" min="1970-01" max="'+r.current+'" value="'+r.month+'"></label><label>'+
    label('期末套餐')+select('plan',{all:'全部套餐',...plans},state.plan)+'</label><label>'+label('盈亏状态')+select('outcome',{all:'全部状态',...outcomes},state.outcome)+'</label><label>'+
    label('客户名称或工作区编号')+'<input type="search" name="q" maxlength="100" value="'+esc(state.q)+'"></label><button class="btn" type="submit">'+label('查询')+'</button></form>';
  const groupRows=r.groups.map(g=>'<tr><th scope="row">'+label(plans[g.plan])+'</th>'+cells([number(g.customers),number(g.verified)])+rowAmounts(g)+'</tr>').join('');
  const rows=r.customers.map(c=>'<tr><th scope="row"><button type="button" class="text-link" data-profit-owner="'+c.id+'"><span data-source-text>'+esc(c.name)+'</span> #'+c.id+'</button></th>'+
    cells([label(plans[c.plan]),label(outcomes[c.outcome]),reviewState(c)])+rowAmounts(c)+'</tr>').join('');
  const total=key=>r.groups.reduce((sum,g)=>sum+g[key],0);
  const kpis=[['合计毛利',total('fx')?'—':dollars(total('gross'))],['合计毛利率',rate(total('net')>0 && !total('fx')?100*total('gross')/total('net'):null)],
    ['盈利客户',number(total('winners'))],['亏损客户',number(total('losers'))],['待核对客户',number(r.total-total('verified'))]];
  const summary='<dl class="ad-kpis">'+kpis.map(([title,value])=>'<div><dt>'+label(title)+'</dt><dd>'+value+'</dd></div>').join('')+'</dl>';
  const priced=r.groups.filter(g=>!g.fx);
  const maximum=Math.max(1,...priced.map(g=>Math.abs(g.gross)));
  const chart=priced.length?'<figure class="pf-chart" aria-label="USD">'+priced.map(g=>'<div><span>'+label(plans[g.plan])+'</span><span class="pf-axis" aria-hidden="true"><i class="'+(g.gross<0?'negative':'positive')+'" style="width:'+
    (50*Math.abs(g.gross)/maximum)+'%"></i></span><b>'+dollars(g.gross)+'</b></div>').join('')+'</figure>':'';
  const pager=r.pages>1?'<div class="ac-pager">'+(r.page>1?button('prev','上一页'):'')+'<span>'+r.page+' / '+r.pages+'</span>'+(r.page<r.pages?button('next','下一页'):'')+'</div>':'';
  return '<div class="ad-title"><h2>'+label('客户盈利分析')+'</h2><span>USD · UTC · '+r.end+'</span></div>'+filters+summary+
    card('套餐毛利',groupRows?chart+table(headers,groupRows)+note(basis):empty('当前筛选下没有客户工作区。'))+
    card('客户盈亏明细',rows?table(['客户工作区','期末套餐','盈亏状态','核对状态',...columns],rows)+pager:empty('当前条件下没有需要列出的客户。'))+
    note(method)+note(scope);
}
function detail(r,esc){
  const c=r.customer;
  const book='<form data-profit-add class="ac-filters"><label>'+label('入账日期')+'<input required name="day" type="date" min="'+r.start+'" max="'+r.end+'" value="'+r.end+'"></label><label>'+
    label('收支类别')+select('kind',kinds,'labor')+'</label><label>'+label('金额（USD）')+'<input required type="number" name="amount" min="0.000001" step="0.000001" max="1000000000"></label><label>'+
    label('凭证编号')+'<input required name="reference" maxlength="120"></label><button class="btn" type="submit">'+label('记入流水')+'</button></form>';
  const rows=r.items.map(i=>{
    const stripe=i.source==='stripe';
    const title=stripe?(i.kind==='refund'?'Stripe 退款':'Stripe 实收'):kinds[i.kind];
    let action='—';
    if(i.voided_by!=null)action=label('已作废');
    else if(i.awaiting)action=label('退款处理中');
    else if(!stripe)action='<button type="button" class="text-link" data-profit-void="'+i.id+'">'+label('作废凭证')+'</button>';
    else if(i.usd==null)action='<button type="button" class="text-link" data-profit-fx="'+i.id+'">'+label('录入折算金额')+'</button>';
    return '<tr>'+cells([i.day,label(title),'<span data-source-text>'+esc(i.reference)+'</span>',i.usd==null?'—':dollars(i.usd),
      stripe?esc(i.currency.toUpperCase())+' '+number(i.native_amount):'—',i.fx_reference?esc(i.fx_reference):'—',action])+'</tr>';
  }).join('');
  const out='<output data-profit-status role="status"></output>';
  const planForm=c.plan==='unknown'||c.plan_reference?'<form data-profit-plan class="ac-filters"><label>'+label('补录该月期末套餐')+select('plan',{free:'Free',pro:'Pro',team:'Team'},c.plan==='unknown'?'free':c.plan)+'</label><label>'+label('凭证编号')+
    '<input required name="reference" maxlength="120"></label><button type="submit" class="btn">'+label('保存套餐凭证')+'</button></form>':'';
  return '<div class="ad-title"><h2><span data-source-text>'+esc(c.name)+'</span> #'+c.id+'</h2><div><button type="button" class="btn" data-cost-customer="'+c.id+'">'+label('查看模型成本')+'</button> '+button('back','返回客户清单')+'</div>'+'</div><div class="ac-context">'+r.month+' UTC · '+label(plans[c.plan])+' · '+label(outcomes[c.outcome])+' · '+reviewState(c)+'</div>'+
    card('客户毛利',table(columns,'<tr>'+rowAmounts(c)+'</tr>')+note(method)+
      '<div class="ad-leader">'+label('模型待结算预留')+' <b>'+dollars(c.pending)+'</b> '+label('待处理退款笔数')+' <b>'+number(c.open_refunds)+'</b> '+label('待折算流水笔数')+' <b>'+number(c.fx)+'</b></div>')+
    card('收支流水',book+note('Stripe 实收和退款自动同步。线下收退款和其他交付成本按实际凭证录入；外部模型仅录入平台承担且未计入调用账的费用。')+
      (r.mapped?button('sync','同步 Stripe 历史收退款')+' <small>'+label('最近全量同步')+' · '+(r.cash_sync?new Date(r.cash_sync*1000).toISOString().slice(0,16).replace('T',' ')+' UTC':'—')+'</small>':'')+(rows?table(['入账日期','收支类别','凭证编号','金额（USD）','原币最小单位','折算凭证','操作'],rows):empty('本月没有收支流水。'))+'<div data-profit-editor></div>')+
    card('账目核对',planForm+note('请核对截至所示日期的实收、退款和直接交付成本；零发生额也可核对。账目变化后需重新核对。')+
      (c.verified?label('已核对')+' · '+r.end:c.unsettled||c.open_refunds||c.fx?label('等待结算或折算后核对'):button('review','确认账目已核对'))+out);
}

export function mountProfit(root,api,esc,initialMonth,setMonth,initialOwner=null){
  const state={month:initialMonth,plan:'all',outcome:'all',q:'',page:1};
  let owner=initialOwner,data,version=0,saving=false;
  root.className='ad-dashboard ac-customers pf-dashboard';
  const message=(txt,error=false)=>{
    const out=root.querySelector('[data-profit-status]');
    if(out){out.textContent=txt;out.setAttribute('role',error?'alert':'status');}
  };
  async function load(feedback=''){
    const serial=++version;
    const params=new URLSearchParams(owner?{owner}:state);
    if(state.month)params.set('month',state.month);else params.delete('month');
    root.innerHTML='<p>'+label('正在读取数据…')+'</p>';
    try{
      const result=await api('profit?'+params);
      if(serial!==version||!root.isConnected)return;
      data=result;state.month=data.month;setMonth(data.month);
      if(!owner)state.page=data.page;
      root.innerHTML=owner?detail(data,esc):overview(data,state,esc);
      if(feedback)root.querySelector('[data-profit-status]').innerHTML=label(feedback);
    }catch(err){if(serial===version&&root.isConnected)root.innerHTML='<p role="alert">'+esc(err.message)+'</p>'+button('retry','重试')+(owner?button('back','返回客户清单'):'');}
  }
  async function submit(path,fields){
    if(saving)return;
    saving=true;root.setAttribute('aria-busy','true');
    try{await api(path,{owner,month:state.month,...fields});await load(path==='profit-sync'?'历史流水同步完成':'账务记录已更新');}
    catch(err){message(err.message,true);}
    finally{saving=false;root.removeAttribute('aria-busy');}
  }
  root.onclick=ev=>{
    const btn=ev.target.closest('button');if(!btn||saving)return;
    if(btn.dataset.profitOwner){owner=btn.dataset.profitOwner;load();return;}
    if(btn.dataset.profitVoid||btn.dataset.profitFx){
      const id=Number(btn.dataset.profitVoid||btn.dataset.profitFx);
      const item=data.items.find(i=>i.id===id);
      const editor=root.querySelector('[data-profit-editor]');
      editor.innerHTML=btn.dataset.profitVoid?'<form data-profit-void-form="'+id+'" class="ac-filters"><b>'+label('作废凭证')+' · '+esc(item.reference)+'</b><button class="btn" type="submit">'+label('确认作废')+'</button>'+button('cancel','取消')+'</form>':
        '<form data-profit-fx-form="'+id+'" class="ac-filters"><b>'+esc(item.reference)+'</b><label>'+label('金额（USD）')+'<input required type="number" min="0.000001" max="1000000000" step="0.000001" name="amount"></label><label>'+label('折算凭证')+'<input name="reference" required maxlength="120"></label><button class="btn" type="submit">'+label('保存折算')+'</button>'+button('cancel','取消')+'</form>';
      editor.querySelector('input,button').focus();return;
    }
    switch(btn.dataset.paction){
      case 'back': owner=null;load();break;
      case 'retry':load();break;
      case 'prev':--state.page;load();break;
      case 'next':++state.page;load();break;
      case 'cancel':root.querySelector('[data-profit-editor]').replaceChildren();break;
      case 'sync':submit('profit-sync',{});break;
      case 'review':submit('profit-entry',{action:'review',signature:data.customer.signature,through:data.end});break;
    }
  };
  root.onsubmit=ev=>{
    ev.preventDefault();ev.stopPropagation();if(saving)return;
    const form=ev.target,fields=Object.fromEntries(new FormData(form));
    if(form.hasAttribute('data-profit-filter')){Object.assign(state,fields,{page:1});load();return;}
    if(form.hasAttribute('data-profit-add'))submit('profit-entry',{...fields,action:'add'});
    else if(form.hasAttribute('data-profit-plan'))submit('profit-entry',{...fields,action:'plan',previous:data.customer.plan_reference});
    else if(form.hasAttribute('data-profit-void-form'))submit('profit-entry',{action:'void',entry:form.dataset.profitVoidForm});
    else if(form.hasAttribute('data-profit-fx-form'))submit('profit-entry',{...fields,action:'fx',entry:form.dataset.profitFxForm});
  };
  load();
}
