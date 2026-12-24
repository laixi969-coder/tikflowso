import {localMessage,localeTag} from "./locale.js";
import {unitEconomics,terms} from "./unit-economics.js";
import {planActions,readReferences,referenceChoices} from "./research-decisions.js";

const t=(zh,en)=>localeTag()==="en-US"?en:zh;
const count=value=>value==null?"—":BigInt(value).toLocaleString(localeTag());
const pair=(previous,current)=>[previous??"—",current??"—"].join(" → ");

function comparisonTable(items,esc) {
  const row=(label,content)=>'<tr><th scope="row">'+label+'</th>'+items.map(d=>'<td>'+content(d.decision_evidence,d)+'</td>').join("")+'</tr>';
  const period=(s,key)=>pair(s.previous[key],s.current[key]);
  const difference=s=>{
    if ([s.current,s.previous].some(p=>p.covered_days!==s.days)) return t("缺日，暂不可比","Incomplete period");
    const delta=BigInt(s.current.sales_exact)-BigInt(s.previous.sales_exact);
    return (delta>0n?"+":"")+count(delta);
  };
  const entry=data=>{
    const input=(name,label,attrs="")=>'<label>'+label+'<input name="'+name+'" '+attrs+'></label>';
    return '<form data-candidate-plan>'+
      '<fieldset><legend>'+t("商家试算","Seller estimate")+'</legend>'+
      Object.entries(terms).map(([key,label])=>input(key,localMessage(label),'type="number" inputmode="decimal" min="0" step="0.01"')).join("")+
      '<output data-contribution aria-live="polite">—</output></fieldset>'+
      input("demonstration",t("可演示差别","What to demonstrate"),'maxlength="500"')+
      '<label>'+t("判断","Decision")+'<select required name="action"><option value="">—</option>'+
      Object.entries(planActions()).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join("")+'</select></label>'+
      '<label>'+t("理由","Reason")+'<textarea required maxlength="1200" name="reason"></textarea></label>'+
      input("condition",t("什么情况下改变判断","When to reconsider"),'required maxlength="500"')+
      referenceChoices(data,esc)+'<button class="btn primary" type="submit">'+t("保存这款判断","Save decision")+'</button>'+
      '<output data-saved aria-live="polite"></output></form>';
  };
  const first=items[0];
  const checks=first.market_reconciliation?.counts;
  const risk=checks ? [t("相符","Matched")+" "+checks.matched+"/"+first.days,
    t("缺交","Missing")+" "+checks.missing,t("有差异","Mismatched")+" "+checks.mismatch,
    t("未核验","Unverified")+" "+checks.unverified].join(" · ") : t("未核验","Unverified");
  return '<section class="candidate-comparison" tabindex="-1"><h2>'+t("同窗选品对比","Compare candidates")+'</h2>'+
    '<p>'+esc([first.source,first.market,first.start_date+" – "+first.date,first.currency].join(" · "))+'</p>'+
    '<p>'+t("本期全市场商品对账","Current market-wide product checks")+'　'+risk+'</p>'+
    '<p>'+t("上期 → 本期。试算按商家填写的单件金额和费率，全部填完才显示利润。无费用请填 0。可全部暂缓。",
      "Previous → current. Enter all unit amounts and rates for a profit estimate. Enter 0 for no charge. You can put every item on hold.")+'</p>'+
    '<div class="table-wrap"><table><thead><tr><th>'+t("候选","Candidates")+'</th>'+
    items.map(d=>'<th scope="col" data-source-text>'+esc(d.item.name)+'<br>'+esc(d.item.id+' · '+(d.item.category||"—"))+'</th>').join("")+
    '</tr></thead><tbody>'+
    row(t("记录天数","Days observed"),s=>pair(s.previous.covered_days+"/"+s.days,s.current.covered_days+"/"+s.days))+
    row(t("销量","Units"),s=>pair(count(s.previous.sales_exact),count(s.current.sales_exact)))+
    row(t("销量增量","Unit change"),difference)+
    row(t("成交额","GMV"),s=>period(s,"gmv")+(s.current.estimated||s.previous.estimated?t(" 含估算"," Est."):""))+
    row(t("成交均价","Avg. sold price"),s=>period(s,"avg_price"))+
    row(t("已观测日退款件数","Units refunded on observed days"),(_,d)=>count(d.item.refund_units))+
    row(t("单件利润与判断","Unit profit and decision"),(_,d)=>entry(d))+
    '</tbody></table></div><a class="text-link" href="#favorites">'+t("查看已保存的判断","Review saved decisions")+'</a></section>';
}

function bindPlan(form,data,api) {
  const s=data.decision_evidence, saved=form.querySelector("[data-saved]");
  const termsFromForm=()=>Object.fromEntries(Object.keys(terms).map(k=>[k,form.elements[k].value]).filter(([,v])=>v!==""));
  let prior;
  form.oninput=()=>{
    saved.textContent="";
    const result=unitEconomics(termsFromForm()), output=form.querySelector("[data-contribution]");
    output.textContent=localMessage("单件利润")+" · "+(result?s.currency+" "+result.profit.toFixed(2):"—");
    output.classList.toggle("loss",Boolean(result && result.profit<0));
  };
  form.oninput();
  form.onsubmit=async event=>{
    event.preventDefault();
    const button=form.querySelector("button");
    if (button.disabled) return;
    const {action,condition,reason,demonstration}=Object.fromEntries(new FormData(form));
    const body={source:s.source,market:s.market,date:s.date,days:s.days,product:s.product,version:s.version,
      draft_scope:data.draft_scope,reason,references:readReferences(form,data),
      plan:{action,condition,demonstration,economics:termsFromForm()}};
    const key=JSON.stringify(body);
    if (key!==prior?.key) prior={key,token:Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("")};
    button.disabled=true;
    saved.textContent=t("正在保存…","Saving…");
    try {
      await api("research-decisions",{...body,request_key:prior.token},true);
      if (saved.textContent) saved.textContent=t("已保存","Saved");
    } catch (error) {
      saved.textContent=error.status===409?t("数据有修订。请重新对比后核对并保存。","Data revised. Compare again and review before saving."):localMessage(error.message);
    } finally { button.disabled=false; }
  };
}

export function bindComparison(root,board,api,esc,scope) {
  const boxes=[...root.querySelectorAll("[data-compare-product]")];
  const button=root.querySelector("[data-compare-products]");
  if (!button) return;
  const output=root.querySelector("[data-comparison]");
  const selected=()=>boxes.filter(box=>box.checked);
  function refresh() {
    const n=selected().length;
    button.disabled=n<2;
    button.textContent=t("对比所选","Compare selected")+" · "+n;
    for(const box of boxes) box.disabled=n>=3 && !box.checked;
  }
  for(const box of boxes) box.onchange=refresh;
  refresh();
  button.onclick=async()=>{
    const {source,market,date,days}=board;
    button.disabled=true;
    for(const box of boxes) box.disabled=true;
    const status=root.querySelector("[data-compare-status]");
    status.textContent=t("正在核对商品…","Checking products…");
    try {
      const items=await Promise.all(selected().map(box=>api("detail",{source,market,date,days,kind:"products",id:box.value})));
      if (!root.isConnected) return;
      if (items.some(data=>data.draft_scope!==scope ||
          data.reference_options?.market?.version!==items[0].reference_options?.market?.version))
        throw Error(t("工作区或对账信息已变化，请刷新。","Workspace or market checks changed. Refresh before comparing."));
      output.innerHTML=comparisonTable(items,esc);
      output.querySelectorAll("[data-candidate-plan]").forEach((form,i)=>bindPlan(form,items[i],api));
      output.firstElementChild.focus();
      status.textContent="";
    } catch (error) {status.textContent=localMessage(error.message);}
    finally {refresh();}
  };
}
