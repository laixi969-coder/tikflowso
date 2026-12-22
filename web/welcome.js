import { localeTag } from "./locale.js";
import { changeSummary, evidenceTable } from "./research-decisions.js";

const t = (zh,en) => localeTag()==="en-US" ? en : zh;
export function guideDone(key,done) {
  const name="tikflowso-"+key;
  try {
    if (done!==undefined) localStorage.setItem(name,done?"1":"0");
    return localStorage.getItem(name)==="1" || (key==="visit" && !!localStorage.getItem("tikflowso-scope"));
  } catch { return false; }
}

export function welcome(samples,metric,{esc,thumb,href,number,money}) {
  const sort=metric==="sales"?"sales":"gmv";
  const {item,evidence:s}=samples.examples[sort];
  const scope={market:s.market,source:s.source,days:s.days,date:s.date};
  const detail=href("detail",{...scope,kind:"products",id:item.id,from:"products",sort,entry:"welcome"});
  const sales=sort==="sales";
  const metricName=sales?t("销量","Units sold"):t("成交额","GMV");
  const change=item.growth_display ?? item.growth;
  const tabs=[["gmv",t("成交额榜","GMV"),t("按美元","USD")],["sales",t("销量榜","Unit sales"),t("按件数","Units")]];
  return `<div class="welcome">
    <div class="welcome-title"><div><b>${t("抖音电商与 TikTok Shop 选品","Douyin & TikTok Shop research")}</b>
    <h1>${t("这周，哪款商品值得跟进？","Which product deserves a closer look?")}</h1>
    <p>${t("先看多卖了几件、均价变没变，再从评价里挑一个值得拍给顾客看的细节。","Compare units and average price across two weeks. Use reviews to choose one detail to show shoppers.")}</p></div>
    <small>${t("美国站 · 合成演示数据","US · Synthetic example")}<br> ${esc(s.start_date)} — ${esc(s.date)}</small></div>
    <div class="welcome-tabs">${tabs.map(([k,name,unit])=>`<a href="#welcome?sort=${k}" aria-current="${k===sort?'page':'false'}">${name}<small>${unit}</small></a>`).join("")}
    <small>${samples.total} ${t("款商品 · 免登录体验","products · no login")}</small></div>
    <div class="sample-story">
      <div class="sample-product">
        <span>01 / ${samples.total}　　 ${metricName} ${t("第一","leader")}</span>
        <div class="sample-name">${thumb(item,s.source)}<div><h2 data-source-text>${esc(item.name)}</h2><small><span class="category-chip">${esc(item.category)}</span>　·　${esc(s.product)}</small></div></div>
        <div class="sample-value"><div><small>${metricName} · ${sales?t('件','units'):s.currency}</small><strong>${sales?number(item.sales):money(item.gmv,s.currency,false)}</strong></div>
        <div><small>${t("成交额环比","GMV change")}</small><b>${change==null?"—":(change>0?"+":"")+change+"%"}</b></div></div>
        <a href="${esc(detail)}" class="mobile-try">${t("用这款做判断","Evaluate this product")} →</a>
      </div>
      <section class="sample-evidence"><h2>${esc(changeSummary(s))}</h2>
        ${evidenceTable(s,esc)}
        <p>${t("两周单品记录齐全。先看量价变化，再查关联视频。演示没有独立对账单，无法核验全市场成交。","Complete item coverage. No independent statement is available to reconcile the market.")}</p>
        <div><a class="btn primary" href="${esc(detail)}" data-sample-open>${t("用这款商品做判断","Evaluate this product")} →</a>
        <a href="${esc(href("products",{...scope,sort,entry:"welcome"}))}">${t("查看全部商品","View all products")}</a></div>
      </section>
    </div>
    <div class="welcome-more"><strong>${t("同款商品，下一步怎么拍？","Ready to plan a shoot?")}</strong>
      <a href="${esc(href("creative",{...scope,tool:"content",product_id:s.product}))}">${t("看拍摄建议与制作额度","See shot ideas & quota")} →</a>
      <a href="#plans">${t("比较套餐","Compare plans")}</a></div>
  </div>`;
}

export function boardStart(data,{boardLink,esc}) {
  const recent=data.lastDecision;
  const hide=guideDone("guide");
  const resume=recent?boardLink("detail",{source:recent.source,market:recent.market,date:recent.date,
    days:recent.days,kind:"products",id:recent.product}):boardLink("products");
  return `<div class="board-start">
    <div><b>${hide?t("继续研究","Continue research"):t("先选一款商品，看看增长来自销量还是均价","Start with one product. Did volume or price change?")}</b>
    ${hide && recent?`<a href="${resume}" data-source-text>${esc(recent.name)} · ${esc(recent.market)} · ${esc(recent.date)} →</a>`:""}
    ${!hide?`<small>${t("核对本期与上期，保存判断，再用原日期复查。","Compare adjacent periods, save a decision and revisit the same dates.")}</small>`:""}</div>
    <nav><a class="btn primary" href="${boardLink("products",{sort:"gmv"})}">${t("按成交额选品","Compare by GMV")}</a>
    <a href="${boardLink("products",{sort:"sales"})}">${t("按销量选品","Compare by units")}</a>
    <a href="#favorites">${t("查看选品判断","Review decisions")}</a>
    <button data-guide-toggle="${hide?'show':'hide'}">${hide?t("新手引导","Show guide"):t("收起引导","Hide guide")}</button></nav>
  </div>`;
}
