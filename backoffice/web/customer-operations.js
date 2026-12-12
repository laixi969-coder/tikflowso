import {number, money, percent, label, table, cells, card, empty} from './admin-dashboard.js';

const segments = {all:'全部客户',open:'待跟进',onboarding:'新客待激活',not_returned:'上月使用、本月未回访',
  budget:'接近或超出预算',increased:'费用高于上月',pending:'有待结算调用',handled:'已跟进'};
const guidance = {
  onboarding:'新客户已注册。可先确认是否有可导入的数据，或是否需要协助完成第一次研究或成片。',
  not_returned:'这个工作区上月有有效使用。可结合上月交付量和本月已过天数判断是否需要回访。',
  increased:'可先看费用增量最大的模型，再比较两个月的调用次数以及失败、重试费用。',
  budget:'本月预算占用达 80% 或已超额。可先核对待结算预留与可用余额，再安排后续生成。',
  pending:'可核对待结算金额集中的模型及供应商用量回执，再评估最终成本。'
};
const change = value => value === 0 ? money(0) : (value > 0 ? '+' : '−') + money(Math.abs(value));
const signals = r => [
  r.is_new && !r.active && 'onboarding', r.prior_active && !r.active && 'not_returned',
  r.near_budget && 'budget', r.delta > 0 && 'increased', r.pending_calls > 0 && 'pending'
].filter(Boolean);
const notice = text => '<p class="ad-note" data-ui-label>' + text + '</p>';
const button = (key,text) => '<button type="button" class="btn" data-customer-action="' + key + '">' + label(text) + '</button>';

function kpis(entries) {
  return '<dl class="ad-kpis">' + entries.map(([title,value,note,extra]) =>
    '<div><dt data-ui-label>' + title + '</dt><dd>' + value + '</dd><small>' + label(note) + ' ' + extra + '</small></div>').join('') + '</dl>';
}

function planPanel(groups) {
  if (!groups.length) return card('按当前套餐看使用和成本',empty('当前筛选下没有客户工作区。'));
  const total = groups.reduce((v,g) => v + g.metered,0);
  const rows = groups.map(g => '<tr><th scope="row">' + g.plan.toUpperCase() + '</th>' +
    cells([number(g.customers),number(g.active),money(g.metered),
      percent(g.metered,total) + '<span class="ad-unit-bar" aria-hidden="true"><i style="width:' +
      (total ? 100*g.metered/total : 0) + '%"></i></span>',money(g.pending)]) + '</tr>').join('');
  return card('按当前套餐看使用和成本',table(['当前套餐','客户数','有效使用客户','已计量费用','客户成本占比','待结算预留'],rows));
}

function customerTable(data, state, esc) {
  const count = key => data.groups.reduce((sum,g) => sum+g[key+'_count'],0);
  const filters = '<div class="ac-segments">' + Object.entries(segments).filter(([key]) =>
    key!=='budget' || data.current_month===data.month).map(([key,text]) =>
    '<button type="button" class="btn" data-client-segment="' + key + '" aria-pressed="' + (key===state.segment) +
    '">' + label(text) + '<b>' + number(count(key)) + '</b></button>').join('') + '</div>';
  const rows = data.customers.map(r => '<tr><th scope="row"><button class="text-link" data-client="' + r.id +
    '"><span data-source-text>' + esc(r.name) + '</span> <small>#' + r.id + '</small></button></th>' +
    cells([r.plan.toUpperCase(),number(r.days),number(r.films+r.answers),money(r.metered),change(r.delta),money(r.pending)]) +
    '<td><div class="ac-signals">' + (signals(r).map(key => label(segments[key])).join('') || '—') + '</div></td><td>' +
    label(r.handled?'已跟进':'未跟进') + '</td></tr>').join('');
  const pager = data.pages > 1 ? '<div class="ac-pager">' +
    (data.page>1 ? button('prev','上一页') : '') + '<span>' + number(data.page) + ' / ' + number(data.pages) + '</span>' +
    (data.page<data.pages ? button('next','下一页') : '') + '</div>' : '';
  return card('客户跟进清单', filters + (rows ? table(['客户工作区','当前套餐','导入数据研究天数','成功产出','已计量费用','较上月增减','待结算预留','跟进信号','跟进状态'],rows) :
    empty('当前条件下没有需要列出的客户。')) + pager +
    notice('费用与上一个完整 UTC 月比较，当月显示截至目前的累计值。待跟进汇总未处理的激活、回访、预算和待结算信号。'));
}

function overview(data,state,esc) {
  const sum = k => data.groups.reduce((s,g)=>s+g[k],0);
  const covered = data.through >= data.tracking_since;
  const form = '<form class="ac-filters" data-client-filters><label>' + label('统计月份') +
    '<input type="month" required min="1970-01" max="' + data.current_month + '" name="month" value="' + data.month +
    '"></label><label>' + label('当前套餐') + '<select name="plan">' +
    ['all','free','pro','team'].map(p => '<option data-ui-label value="' + p + '"' + (state.plan===p?' selected':'') +
      '>' + (p==='all'?'全部套餐':p.toUpperCase()) + '</option>').join('') + '</select></label><label>' +
    label('客户名称或工作区编号') + '<input type="search" name="q" maxlength="100" value="' + esc(state.q) +
    '"></label><button class="btn" type="submit" data-ui-label>查询</button></form>';
  return '<div class="ad-title"><h2 data-ui-label>客户运营</h2><span>UTC · ' + data.through + '</span></div>' + form +
    kpis([['有效使用客户',number(sum('active')),'筛选内客户',number(sum('customers'))],
      ['新注册客户',covered || sum('registered') ? number(sum('registered')) : '—','注册统计起始日',data.tracking_since],
      ['新客当月激活率',percent(sum('activated'),sum('registered')),'已激活 / 新注册',number(sum('activated'))+' / '+number(sum('registered'))],
      ['上月客户回访率',percent(sum('retained'),sum('prior_active')),'已回访 / 上月有效使用',number(sum('retained'))+' / '+number(sum('prior_active'))]]) +
    customerTable(data,state,esc) + planPanel(data.groups) +
    notice('以当前已注册的独立工作区为客户，排除访客和平台管理员，团队成员归入所属工作区。有效使用指研究导入数据、交付真实成片或取得模型研究回答。') +
    notice('历史月份按当前客户名单和套餐归类。启用前的新客数仅含有注册凭证的客户。成片和模型回答从成本归因启用日起计。');
}

function profile(data, currentMonth, esc) {
  const r = data.customer;
  const hints = signals(r);
  const rows = data.models.map(m=>'<tr><th scope="row" data-source-text>' + esc(m.model) + '</th>' +
    cells([money(m.metered),money(m.previous),change(m.metered-m.previous),number(m.calls)+' / '+number(m.previous_calls),
      money(m.failed),money(m.retry),money(m.pending)])+'</tr>').join('');
  let budget = '';
  if (data.month===currentMonth && data.budget!==null) {
    const used=r.metered+r.pending;
    budget = '<div class="ad-leader">' + label('工作区预算占用') + '<b>' + money(used) + ' / ' + money(data.budget) + '</b>' +
      label('可用余额') + '<b>' + money(Math.max(0,data.budget-used)) + '</b></div>';
  }
  const log = data.followup;
  const unitRows = ['film','creative','research'].map(kind=>{
    const unit=data.units.find(u=>u.kind===kind);
    return '<tr><th scope="row">' + label(kind==='film'?'成片':kind==='creative'?'素材制作':'研究任务') + '</th>' +
      cells([number(unit?.outputs || 0),number(unit?.settled || 0),unit?.average != null ? money(unit.average) : '—',
        money(unit?.metered || 0),money(unit?.pending || 0)]) + '</tr>';
  }).join('');
  const record = '<form class="ac-record" data-followup data-revision="' + (log?.revision || 0) + '"><label>' +
    label('内部备注') + '<textarea rows="2" maxlength="500" name="note" data-source-text>' + esc(log?.note || '') +
    '</textarea></label><div><label><input type="checkbox" name="handled"' + (r.handled ? ' checked':'') + '> ' +
    label('本月已跟进') + '</label> <button class="btn" type="submit" data-ui-label>保存跟进记录</button></div>' +
    (log ? '<small>'+ label('最近更新') + ' <span data-source-text>' + esc(log.editor) + '</span> · ' +
        new Date(log.updated*1000).toISOString().slice(0,16).replace('T',' ') + ' UTC</small>' : '') +
    '<output role="status"></output></form>';
  return '<div class="ad-title"><h2><span data-source-text>' + esc(r.name) + '</span> <small>#' + r.id +
    '</small></h2><div><button class="btn" type="button" data-profit-customer="'+r.id+'">'+label('查看客户毛利')+'</button> ' + button('back','返回客户清单') + '</div>' + '</div><div class="ac-context">' + label('当前套餐') + ' ' +
    r.plan.toUpperCase() + ' · ' + data.month + ' UTC</div>' +
    kpis([['客户已计量费用',money(r.metered),'较上月增减',change(r.delta)],['待结算预留',money(r.pending),'待结算调用',number(r.pending_calls)],
      ['导入数据研究天数',number(r.days),'上月研究天数 / 成功产出',number(r.prior_days)+' / '+number(r.previous_outputs)],
      ['成功产出',number(r.films+r.answers),'成片 / 研究回答',number(r.films)+' / '+number(r.answers)]]) +
    card('模型费用变化',budget + (rows?table(['模型','本月已计量','上月已计量','费用增减','本月 / 上月调用','失败尝试费用','重试尝试费用','待结算预留'],rows):
      empty('该工作区在所选月和上月均无平台模型调用。')) +
      notice('按调用入账月比较，增量最大者在前。失败与重试费用取已关联任务的已计量金额，两列有重叠。')) +
    card('客户每份交付成本',table(['产出类型','关联计费的交付','完整计量样本','平均每份成本','已计量费用','待结算预留'],unitRows) +
      notice('按客户交付月归集跨月调用及重试。均价仅使用全部平台费用已计量的交付。')) +
    (hints.length ? card('跟进依据', '<ul class="ac-guidance">' + hints.map(k=>'<li><b data-ui-label>'+segments[k]+'</b><span data-ui-label>'+
       guidance[k]+'</span></li>').join('')+'</ul>') : '') + card('本月跟进记录',record);
}

export function mountCustomerOperations(root, api, esc, initialMonth, setMonth, initialOwner=null) {
  const state = {month:initialMonth,plan:'all',q:'',segment:'all',page:1};
  let data, owner=initialOwner, version=0, saved=false;
  root.className='ad-dashboard ac-customers';
  function showList() {
    root.innerHTML=overview(data,state,esc);
  }
  async function load() {
    const request=++version;
    const params = new URLSearchParams(owner ? {owner} : state);
    if(state.month) params.set('month',state.month); else params.delete('month');
    root.innerHTML='<div class="loading" data-ui-label>正在读取数据…</div>';
    try {
      const result=await api('customers?'+params);
      if(request!==version || !root.isConnected)return;
      if (owner) {
        root.innerHTML=profile(result,result.current_month,esc);
        if (saved) root.querySelector('output').innerHTML=label('跟进记录已保存');
        saved=false;
      }
      else {
        data=result;
        state.month=data.month;state.page=data.page;setMonth(data.month);
        showList();
      }
    } catch(error) {
      if(request!==version||!root.isConnected)return;
      root.innerHTML='<p role="alert">'+esc(error.message)+'</p>'+button('retry','重试')+
        (owner ? button('back','返回客户清单') : '');
    }
  }
  root.onclick=event=>{
    const btn=event.target.closest('button');
    if(!btn)return;
    if(btn.dataset.client){owner=btn.dataset.client;load();}
    if(btn.dataset.clientSegment){state.segment=btn.dataset.clientSegment;state.page=1;load();}
    switch(btn.dataset.customerAction){
      case 'back': owner=null;saved=false;load();break;
      case 'prev': --state.page;load();break;
      case 'next': ++state.page;load();break;
      case 'retry': load();break;
    }
  };
  root.onsubmit=async event=>{
    event.preventDefault();event.stopPropagation();
    const form=event.target, fields=form.elements;
    if(form.hasAttribute('data-followup')){
      const submit=form.querySelector('button[type=submit]');
      if(submit.disabled)return;
      submit.disabled=true;
      fields.note.readOnly=true;fields.handled.disabled=true;
      try{
        await api('customer-followup',{owner,month:state.month,revision:Number(form.dataset.revision),
          handled:fields.handled.checked,note:fields.note.value});
        if(form.isConnected){saved=true;await load();}
      }catch(error){
        if(form.isConnected)form.querySelector('output').innerHTML=esc(error.message)+' '+button('retry','重新读取');
      }finally{submit.disabled=false;fields.note.readOnly=false;fields.handled.disabled=false;}
      return;
    }
    if(state.segment==='budget' && fields.month.value!==data.current_month)state.segment='all';
    Object.assign(state,{month:fields.month.value,plan:fields.plan.value,q:fields.q.value.trim(),page:1});
    load();
  };
  load();
}
