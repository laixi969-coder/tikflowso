import {localMessage, localeTag} from './locale.js';
import {unitEconomics,terms} from './unit-economics.js';

const copy = (zh,en) => localeTag()==='en-US' ? en : zh;
// Drafts never leave this tab. Only reuse a request key for the same text and evidence.
const drafts = new Map();
let scope;
export function checkDraftScope(meta) {
  if (scope !== meta.draft_scope) drafts.clear();
  scope = meta.draft_scope;
  const sources = new Set(meta.sources?.map(s=>s.id));
  for (const [key,draft] of drafts) if (!sources.has(draft.source)) drafts.delete(key);
}

export function restoreDraft(data) {
  const s = data.decision_evidence;
  if (!s || !scope || data.draft_scope!==scope) return;
  data.draftKey = JSON.stringify([scope,s.source,s.market,s.product,s.date,s.days]);
  const prior = drafts.get(data.draftKey);
  if (!prior) return;
  data.decisionDraft = prior.text;
  const sources = Object.entries(prior.references||{});
  // On a revision, require the researcher to choose the replacement text explicitly.
  data.selectedReferences = Object.fromEntries(sources.filter(([key,value])=>data.reference_options?.[key]?.version===value));
  if (prior.version===s.version && sources.length===Object.keys(data.selectedReferences).length) data.decisionRequest = prior.request;
  else data.changedVersion = prior.version;
}

export function rememberDraft(data) {
  if (!data.draftKey || data.draft_scope!==scope) return;
  const s = data.decision_evidence;
  if (!data.decisionDraft && !Object.keys(data.selectedReferences||{}).length) drafts.delete(data.draftKey);
  else drafts.set(data.draftKey, {source:s.source, version:data.changedVersion || s.version,
    text:data.decisionDraft||'', references:data.selectedReferences, request:data.decisionRequest});
}

function marketRisk(data,esc) {
  const s = data.decision_evidence, r = data.market_reconciliation;
  const available = r?.counts && r.source===s.source && r.market===s.market &&
    r.since===s.start_date && r.until===s.date;
  const en = localeTag()==='en-US';
  const states = {matched:['相符','matched'],missing:['缺交','missing'],mismatch:['有差异','with discrepancies'],unverified:['未核验','unverified']};
  const summary = available ? Object.entries(states).filter(([k])=>r.counts[k]>0)
    .map(([k,[zh,label]])=>en ? r.counts[k]+' '+label : zh+' '+r.counts[k]+' 天').join(' · ') : '';
  const href = new URLSearchParams({market:s.market,source:s.source,date:s.date,days:s.days,reconcile:'1'});
  return '<a class="market-risk" data-market-risk data-ok="'+(available && r.counts.matched===s.days ? 'yes':'no')+
    '" href="#products?'+esc(href.toString())+'"><span>'+copy('单品本期 ','Product now ')+s.current.covered_days+'/'+s.days+
    copy(' 天，上期 ',' days, previously ')+s.previous.covered_days+'/'+s.days+copy(' 天',' days')+'</span>　'+
    copy('全市场 · 本期','Market-wide · current period')+
    '　'+esc(summary || copy('对账信息暂不可用','Reconciliation unavailable'))+'　'+copy('查看对账','View checks')+' →</a>';
}

export function changeSummary(s) {
  const a=s.current,b=s.previous;
  if ([a,b].some(p=>p.covered_days!==s.days || p.sales_exact==null || p.gmv==null)) return '';
  const count=BigInt(a.sales_exact)-BigInt(b.sales_exact);
  const cents=BigInt(a.gmv.replace('.',''))-BigInt(b.gmv.replace('.',''));
  const amount=cents<0n?-cents:cents;
  const units=(count>0n?'+':'')+count.toLocaleString(localeTag());
  const value=(cents>0n?'+':cents<0n?'−':'')+(amount/100n).toLocaleString(localeTag())+'.'+String(amount%100n).padStart(2,'0');
  const price = a.avg_price!=null && b.avg_price!=null ? (a.avg_price===b.avg_price ?
    copy('均价持平','Average price unchanged') : copy('均价变化','Average price changed'))+' · ' : '';
  return price+copy('销量 ','Units ')+units+copy(' 件，成交额 ',' · GMV ')+value+' '+s.currency;
}

export function evidenceTable(snapshot, esc) {
  const current = snapshot.current, previous = snapshot.previous;
  const complete = [current,previous].every(p => p.covered_days === snapshot.days);
  const dateRange = (start,end) => '<small>' + esc(start.slice(5) + ' – ' + end.slice(5)) + '</small>';
  const numbers = new Intl.NumberFormat(localeTag());
  const currency = new Intl.NumberFormat(localeTag(),{style:'currency', currency:snapshot.currency,
    currencyDisplay:'code', minimumFractionDigits:2, maximumFractionDigits:2});
  const value = (n,monetary) => {
    if (n == null) return '—';
    if (!monetary) return esc(numbers.format(BigInt(n)));
    const [whole,fraction] = String(n).split('.');
    return esc(currency.formatToParts(BigInt(whole)).map(p => p.type==='fraction' ? fraction : p.value).join(''));
  };
  const row = (label,key) => {
    const monetary = key !== 'sales';
    const a = monetary ? current[key] : current.sales_exact;
    const b = monetary ? previous[key] : previous.sales_exact;
    let change = '—';
    if (complete && a != null && b != null) {
      const aa=BigInt(String(a).replace('.','')), bb=BigInt(String(b).replace('.',''));
      if (bb) {
        const delta = aa-bb;
        const tenths = ((delta<0n ? -delta : delta)*1000n+bb/2n)/bb;
        change = (tenths===0n ? '' : delta<0n ? '−' : '+')+(tenths/10n)+'.'+(tenths%10n)+'%';
      }
    }
    return '<tr><th>' + localMessage(label) + '</th><td>' + value(a,monetary) + '</td><td>' +
      value(b,monetary) + '</td><td>' + change + '</td></tr>';
  };
  const coverage = p => esc(p.covered_days + '/' + snapshot.days);
  const estimate = current.estimated || previous.estimated ? '<small data-ui-label>含来源估算</small>' : '';
  return '<div class="comparison-scope">'+esc(snapshot.currency+' · '+snapshot.prev_date+' – '+snapshot.date)+'</div>'+
    '<div class="table-wrap"><table class="records" data-decision-comparison><thead><tr><th>' +
    localMessage('指标') + '</th><th>' + localMessage('本期') + '<br>' + dateRange(snapshot.start_date,snapshot.date) +
    '</th><th>' + localMessage('上期') + '<br>' + dateRange(snapshot.prev_date,snapshot.previous_end) +
    '</th><th>' + localMessage('环比') + '</th></tr></thead><tbody>' + row('销量','sales') + row('成交额','gmv') +
    row('成交均价','avg_price') + '<tr><th>' + localMessage('覆盖天数') + '</th><td>' + coverage(current) +
    '</td><td>' + coverage(previous) + '</td><td>—</td></tr></tbody></table></div>' + estimate +
    (complete ? (previous.sales_exact==='0' || previous.gmv==='0.00' || previous.avg_price==='0.00' ?
      '<p class="muted">'+copy('上期为零的指标不计算环比。','No percentage change is shown for a zero baseline.')+'</p>' : '') :
      '<p class="muted" data-ui-label>日快照不完整，环比不可比。</p>');
}

function videoEvidence(s, esc) {
  const label = localMessage('窗口内关联视频');
  const links = s.videos.map(v => {
    const params = new URLSearchParams({source:s.source, market:s.market, date:s.date, days:s.days, kind:'videos', id:v.id});
    return '<li><a data-source-text href="#detail?' + esc(params.toString()) + '">' + esc(v.name) +
      '</a> <small>' + esc(v.first_seen + ' – ' + v.last_seen + ' · ' + v.linked_days + 'd') + '</small></li>';
  });
  return '<details><summary>' + label + ' (' + s.videos.length + '/' + s.video_count + ')</summary>' +
    (links.length ? '<ul>' + links.join('') + '</ul>' : '<p data-ui-label>来源未记录关联视频。</p>') + '</details>';
}

function evidenceHelp(s,report,esc) {
  const a=s.current, b=s.previous, gaps=[];
  const complete=a.covered_days===s.days && b.covered_days===s.days;
  if (!complete) gaps.push(copy('先补齐两期商品日数据，才能比较。','Fill gaps in both periods before comparing them.'));
  if (a.estimated || b.estimated) gaps.push(copy('成交额含估算，请核对实付金额。','GMV includes estimates. Verify paid amounts.'));
  if (report?.counts?.matched!==s.days) gaps.push(copy('市场对账尚未全部相符，先核对商户日汇总。','Verify the daily merchant totals before extrapolating to this market.'));
  gaps.push(s.video_count ? copy('关联视频不能证明成交归因，还需订单来源。','Linked videos do not establish attribution. Check order sources.') :
    copy('暂无关联视频，需补充内容与订单来源。','No linked videos. Check content and order sources.'));
  const why=complete && a.avg_price!=null && b.avg_price!=null ?
    (a.avg_price===b.avg_price ? copy('按显示精度，均价没有变化。对照两期销量差与成交额差，检查销量变化能否解释增减。',
       'Average price is stable at displayed precision. Compare unit and GMV changes.') :
      copy('两期均价不同，成交额变化需同时看销量和价格。','Average prices differ. Check volume and price together.')) :
    copy('覆盖或销量不足，暂不拆分量价影响。','Coverage or volume is too low for a price and volume comparison.');
  return '<details class="evidence-help"><summary>'+copy('变化怎么解释？还缺什么？','What changed? What’s missing?')+
    '</summary><p>'+why+'</p><ul>'+gaps.map(text=>'<li>'+text+'</li>').join('')+'</ul><small data-source-text>'+
    copy('依据 · 上表销量、成交额、成交均价及覆盖天数 · ','Source · units, GMV, average price and coverage above · ')+
    esc([s.source,s.market,s.product,s.prev_date+' – '+s.date].join(' · '))+'</small></details>';
}

const referenceLabel = (key,ref) => {
  if (key==="market") return copy("本期全市场逐日对账结果","Daily market checks this period");
  if (key==="refunds") return copy("本期逐日退款件数","Daily refunded units this period");
  return copy("评价","Review")+" #"+ref.index+" · "+(ref.date||copy("日期未知","Undated"));
};

export function referenceChoices(data,esc) {
  const entries=Object.entries(data.reference_options||{});
  if (!entries.length) return '';
  const options=entries.map(([key,ref])=>{
    const review=data.item?.profile?.reviews?.[ref.index-1];
    const label=referenceLabel(key,ref)+(review?' · '+review.text:'');
    return '<label><input type="checkbox" name="reference" value="'+esc(key)+'" '+
      (data.selectedReferences?.[key]===ref.version?'checked':'')+'><span data-source-text>'+esc(label)+'</span></label>';
  });
  return '<details class="evidence-help decision-sources" '+(Object.keys(data.selectedReferences||{}).length?'open':'')+'><summary>'+
    copy('引用评价、退款或对账（选填）','Cite a review, refunds or checks (optional)')+'</summary>'+
    '<p>'+copy('勾选后才能复核这些依据的变化。评价只保留原快照编号和版本。','Only selected evidence is tracked. Reviews retain a snapshot reference and version only.')+'</p>'+
    options.join('')+'</details>';
}

export function readReferences(form,data) {
  return Object.fromEntries([...form.querySelectorAll('input[name=reference]:checked')].map(({value})=>[value,data.reference_options[value].version]));
}

export function decisionForm(data, esc) {
  const s = data.decision_evidence;
  if (!s) return '';
  const summary = changeSummary(s);
  const research = skill => esc('#agent?'+new URLSearchParams({skill,product_id:s.product,
    source:s.source,market:s.market,date:s.date,days:s.days,...data.decisionContext}));
  return '<section class="panel" data-decision-panel><h2 data-ui-label>选品判断</h2>' +
    (summary ? '<p class="change-summary">'+esc(summary)+'</p>' : '') + marketRisk(data,esc) +
    evidenceTable(s,esc) + videoEvidence(s,esc) + evidenceHelp(s,data.market_reconciliation,esc) +
    '<div class="reason-choices"><span>'+copy('用这款商品','Use this product')+'</span>'+
    '<a class="text-link" data-product-research href="'+research('opportunity')+'">'+copy('从评价找需求线索','Explore review evidence')+'</a>'+
    '<a class="text-link" data-product-creators href="'+research('creator_fit')+'">'+copy('筛选合作达人','Find relevant creators')+'</a>'+
    '<a class="text-link" data-product-script href="'+research('video_script')+'">'+copy('起草带货脚本','Draft a product video')+'</a></div>'+
    '<div class="reason-choices"><span>'+copy('写入判断','Start with')+'</span>'+
    [copy('跟进','Follow up'),copy('暂缓','Hold'),copy('补数据','More data')].map(label=>'<button type="button" class="btn" data-reason-prefix="'+label+' · ">'+label+'</button>').join('')+'</div>'+
    '<form id="research-decision">' +
    referenceChoices(data,esc)+
    (data.changedVersion ? '<label><input type="checkbox" required data-reviewed> '+copy('数据已修订，我已重新核对依据','Data revised. I checked the new evidence.')+'</label>' : '')+
    '<label><span data-ui-label>入选或暂缓的理由</span><textarea required maxlength="1200" rows="2" name="reason">' +
    esc(data.decisionDraft || '') + '</textarea></label><div><button class="btn primary" type="submit"' +
    (data.decisionPending && data.decisionPending.reason === data.decisionDraft.trim() ? ' disabled' : '') +
    '>保存选品判断</button> ' +
    '<a class="text-link" href="#favorites">查看已保存的判断</a></div><output aria-live="polite" data-ui-label>' +
    (data.decisionSaved ? localMessage('选品判断已保存') : '') + '</output>'+
    '<button type="button" data-refresh-decision hidden class="btn">'+copy('保留理由，重新核对数据','Keep draft and refresh evidence')+'</button></form></section>';
}

export async function submitDecision(form, data, api, activePage) {
  const s = data.decision_evidence, reason = form.elements.reason.value.trim();
  if (!reason || /^(跟进|暂缓|补数据|Follow up|Hold|More data) ·$/.test(reason)) {
    form.querySelector('output').textContent=copy('请补充入选或暂缓的理由','Add a reason for the decision');
    form.elements.reason.focus();
    return;
  }
  const references = data.selectedReferences || {};
  const signature = JSON.stringify(references);
  if (data.decisionRequest?.reason !== reason || data.decisionRequest.signature !== signature) {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    data.decisionRequest = {reason,signature, key:Array.from(bytes, n => n.toString(16).padStart(2,'0')).join('')};
  }
  data.decisionDraft = reason;
  rememberDraft(data);
  const request = data.decisionRequest;
  if (data.decisionPending === request) return;
  data.decisionPending = request;
  const button = form.querySelector('button');
  button.disabled = true;
  const status = (saved,message) => {
    if (data.decisionRequest !== request || data.decisionDraft.trim() !== reason || JSON.stringify(data.selectedReferences||{})!==signature) return;
    data.decisionSaved = saved;
    if (activePage() === data) {
      const output = document.querySelector('#research-decision output');
      if (output) output.textContent = localMessage(message);
    }
  };
  try {
    await api('research-decisions',{request_key:request.key,source:s.source,market:s.market,
      date:s.date,days:s.days,product:s.product,version:s.version,reason,references,draft_scope:data.draft_scope},true);
    const draft = drafts.get(data.draftKey);
    if (draft?.request === request && draft.text.trim()===reason && JSON.stringify(draft.references||{})===signature)
      drafts.delete(data.draftKey);
    if (data.decisionRequest===request) delete data.changedVersion;
    status(true,'选品判断已保存');
  } catch (err) {
    if (err.status===403) checkDraftScope({});
    status(false,err.message);
    if (err.status===409 && activePage()===data) {
      const refresh=document.querySelector('[data-refresh-decision]');
      if (refresh) refresh.hidden=false;
    }
  } finally {
    if (data.decisionPending === request) {
      delete data.decisionPending;
      if (activePage() === data) {
        const current = document.querySelector('#research-decision button[type="submit"]');
        if (current) current.disabled = false;
      }
    }
    // A newer request can use the same form after the detail panel redraws.
    if (!data.decisionPending) button.disabled = false;
  }
}

function historyLinks(s,esc,id) {
  const params={source:s.source,market:s.market,date:s.date,days:s.days,decision_id:id,decision_version:s.version};
  const link=(view,extra,label)=>'<a href="#'+view+'?'+esc(new URLSearchParams({...params,...extra}).toString())+'">'+label+'</a>';
  return link("detail",{kind:"products",id:s.product},copy("重开原窗口","Reopen period"))+
    link("agent",{skill:"video_script",product_id:s.product},copy("起草带货脚本","Draft a product video"))+
    link("creative",{tool:"content",product_id:s.product},copy("制作商品素材","Create assets"));
}

export function decisionHistory(page, esc) {
  if (!page.items.length) return '';
  const rows = page.items.map(row => {
    const s = row.evidence;
    return '<article class="tf-panel" data-decision-record="' + row.id + '"><h3 data-source-text>' + esc(s.name) +
      '</h3><small>' + esc([s.source,s.market,s.product,new Date(row.created*1000).toISOString().slice(0,16)+' UTC'].join(' · ')) +
      '</small><div class="decision-links">' + historyLinks(s,esc,row.id) + '</div><p data-source-text>' + esc(row.reason) + '</p>'+
      savedPlan(s,esc)+'<details><summary>保存时的依据</summary>' +
      Object.entries(s.references||{}).map(([key,ref])=>'<p>'+esc(referenceLabel(key,ref))+' · '+esc(ref.version.slice(0,12))+'</p>').join("")+
      evidenceTable(s,esc) + videoEvidence(s,esc) + '<small>' + localMessage('证据版本') + ' ' + esc(s.version.slice(0,12)) +
      '</small> <button class="btn" data-download-decision="' + row.id + '">下载判断依据</button></details>' +
      '<button class="btn" data-compare-decision="' + row.id + '">复核当前数据</button>' +
      '<div aria-live="polite" data-current-decision></div>'+
      '<button class="btn" data-observe-decision="'+row.id+'">'+copy("观察后续等长窗口","View the following period")+'</button>'+
      '<div aria-live="polite" data-observation></div>'+
      '<button class="btn" data-publications="'+row.id+'">'+copy("登记与查看发布记录","Record or review publications")+'</button>'+
      '<div data-publication-panel></div></article>';
  });
  return rows.join('') + (page.next ? '<button class="btn" data-older-decisions="' + page.next + '">更早的判断</button>' : '');
}

export function planActions() {
  return {follow:copy("跟进","Follow up"), hold:copy("暂缓","Hold"), evidence:copy("补数据","More data")};
}

function savedPlan(s,esc) {
  if (!s.plan) return '';
  const {action,condition,demonstration,economics={}}=s.plan;
  const calc=unitEconomics(economics);
  return '<p><b>'+esc(planActions()[action])+'</b> · '+copy("改判条件","Reconsider if")+'　'+esc(condition)+'</p>'+
    (demonstration?'<p>'+copy("可演示差别","Demonstration")+'　'+esc(demonstration)+'</p>':'')+
    '<p>'+copy("商家试算","Seller estimate")+' · '+esc(s.currency)+' · '+localMessage("单件利润")+' '+(calc?calc.profit.toFixed(2):"—")+
    '</p><small>'+Object.entries(terms).map(([k,label])=>localMessage(label)+' '+esc(economics[k]??"—")).join(" · ")+'</small>';
}

function changeList(changes,esc) {
  if (!changes?.length) return "";
  const status={matched:copy("相符","Matched"),missing:copy("缺交","Missing"),mismatch:copy("有差异","Mismatch"),unverified:copy("未核验","Unverified")};
  const labels={market:copy("市场对账","Market checks"),refunds:copy("退款件数","Refunded units"),facts:copy("销量 / 成交额","Units / GMV")};
  return '<ul class="decision-changes">'+changes.map(({date,metric,before,after,added,removed})=>{
    const value = v=>{
      if (v==null) return copy("未记录","Unrecorded");
      if (metric==="market") return status[v];
      if (metric==="facts") return v.sales+" / "+v.gmv+(v.estimated?copy(" 含估算"," Estimate"):v.estimated==null?copy(" 口径未知"," Unknown basis"):"");
      if (metric==="refunds") return v;
      return referenceLabel(metric,v)+" · "+v.version.slice(0,10);
    };
    const marker=added?copy("补交","Added"):removed?copy("缺失","Missing"):"";
    return '<li>'+esc([date,labels[metric]||copy("评价版本","Review version"),marker].filter(Boolean).join(" · "))+
      '　'+esc(value(before))+' → '+esc(value(after))+'</li>';
  }).join("")+'</ul>';
}

function publicationPanel(root,id,data,get,esc) {
  const metrics={impressions:copy("曝光次数","Impressions"),clicks:copy("点击次数","Clicks"),orders:copy("下单笔数","Orders"),
    refund_units:copy("退款件数","Refunded units"),cost:copy("费用","Cost")+" · "+data.currency};
  const input=(label,key,attrs)=>'<label>'+esc(label)+'<input name="'+key+'" '+attrs+'></label>';
  root.innerHTML='<p>'+copy("只登记本人已获授权的发布数据，缺失项留空。仅供本人观察，不能据此认定内容带来成交。",
    "Enter only authorized records. Leave unknowns blank. Private observations do not establish attribution.")+'</p>'+
    data.items.map(r=>'<p data-source-text>'+esc([r.platform,r.reference,r.version,r.published,r.asset?.name].filter(Boolean).join(" · "))+
      '<br>'+Object.entries(metrics).map(([key,label])=>esc(label+' '+(r[key]??"—"))).join("　")+'</p>').join("")+
    '<form class="publication-form">'+
    input(copy("平台","Platform"),"platform",'required maxlength="160"')+
    input(copy("发布编号或链接","Post ID or link"),"reference",'required maxlength="160"')+
    input(copy("发布版本","Published version"),"version",'required maxlength="160"')+
    input(copy("发布日期","Publication date"),"published",'type="date" required')+
    (data.assets.length?'<label>'+copy("关联本人素材","Link my asset")+'<select name="asset_id"><option value="">—</option>'+
      data.assets.map(a=>'<option value="'+esc(a.id)+'">'+esc([a.name,a.sku,a.digest.slice(0,12)].join(" · "))+'</option>').join("")+'</select></label>':'')+
    Object.entries(metrics).map(([key,label])=>input(label,key,'type="number" min="0" step="'+(key==="cost"?"0.01":"1")+'"')).join("")+
    '<label><input type="checkbox" name="authorized" required> '+copy("已获记录授权","Authorized to record")+'</label>'+
    '<button class="btn" type="submit">'+copy("登记发布记录","Record publication")+'</button><output role="status"></output></form>';
  const form=root.querySelector('form');
  const request_key=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("");
  form.onsubmit=async event=>{
    event.preventDefault();
    const button=form.querySelector("button");
    if (button.disabled) return;
    button.disabled=true;
    try {
      const updated=await get("research-publications",{...Object.fromEntries(new FormData(form)),id,request_key,
        authorized:form.elements.authorized.checked,decision_version:data.decision_version});
      publicationPanel(root,id,updated,get,esc);
    } catch(error) {
      form.querySelector("output").textContent=localMessage(error.message);
    } finally {button.disabled=false;}
  };
}

export async function reviewDecision(button,get,esc) {
  button.disabled = true;
  try {
    if (button.hasAttribute('data-download-decision')) {
      const id = button.dataset.downloadDecision;
      const stored = await get('research-decisions?saved=1&id='+encodeURIComponent(id));
      const url = URL.createObjectURL(new Blob([JSON.stringify(stored,null,2)],{type:'application/json'}));
      const link = document.createElement('a');
      link.href=url;
      link.download='tikflowso-decision-'+id+'.json';
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
      return;
    }
    if (button.hasAttribute('data-older-decisions')) {
      const next = await get('research-decisions?before='+encodeURIComponent(button.dataset.olderDecisions));
      button.insertAdjacentHTML('beforebegin',decisionHistory(next,esc));
      button.remove();
      return;
    }
    if (button.hasAttribute('data-observe-decision')) {
      const result=await get('research-decisions?observe=1&id='+encodeURIComponent(button.dataset.observeDecision));
      const r=result.market_reconciliation;
      button.nextElementSibling.innerHTML='<p>'+copy("本期为保存窗口之后的等长观察期，上期为保存时的原值。仅反映同期变化，不能据此归因。","Current is the next equal window. Previous uses the saved figures. This comparison does not establish attribution.")+'</p>'+
        '<small>'+esc(result.start_date+' – '+result.date)+' · '+copy("已观察","Observed")+' '+result.current.covered_days+'/'+result.days+
        ' · '+copy("市场相符天数","Days reconciled")+' '+r.counts.matched+'/'+result.days+'</small>'+evidenceTable(result,esc);
      return;
    }
    if (button.hasAttribute('data-publications')) {
      const id=button.dataset.publications;
      const data=await get('research-publications?id='+encodeURIComponent(id));
      publicationPanel(button.nextElementSibling,id,data,get,esc);
      return;
    }
    const result = await get('research-decisions?id='+encodeURIComponent(button.dataset.compareDecision));
    const message = !result.current ? '当前窗口已无此商品记录。' : result.changed ? '依据已更新' :
      copy('量价与视频摘要未变','Price, volume and video summary unchanged');
    const refs = Object.entries(result.references||{}).map(([key,ref])=>referenceLabel(key,ref||{index:key.split(':')[1]}));
    button.nextElementSibling.innerHTML = '<p data-ui-label>' + localMessage(message) + '</p>' +
      '<small>'+copy("附加复核项","Additional checks")+' · '+esc(refs.join(' / ')||copy("无","None"))+'。'+
      copy("未引用的评价、退款和市场对账不参与比较。","Unselected reviews, refunds and market checks were not compared.")+'</small>'+
      (result.current ? '<p>'+copy('当前覆盖与市场对账','Current coverage and market checks')+'</p>'+
        marketRisk({decision_evidence:result.current,market_reconciliation:result.market_reconciliation},esc) : '')+
      (result.changed && result.current ? evidenceTable(result.current,esc)+videoEvidence(result.current,esc) : '')+
      changeList(result.changes,esc);
  } catch (err) {
    button.textContent = localMessage(err.message);
  } finally { button.disabled = false; }
}
