const opsSession=require('./ops_session.cjs');
// Run the product research path against a private, synthetic merchant and a temporary database.
const assert = require('node:assert/strict');
const { execFileSync, spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createInterface } = require('node:readline');
const { chromium } = require('playwright-core');

const root = path.resolve(__dirname, '..');
const cutoff = '2026-11-14';
const shop = '合成试点店';
const statDay = day => '2026-11-' + String(day).padStart(2, '0');

function fixture() {
  const rows = [];
  for (let day = 1; day <= 14; day++) {
    for (let rank = 1; rank <= 23; rank++) {
      const id = 'p' + String(rank).padStart(2, '0');
      const sales = (25 - rank) * (day <= 7 ? 1 : 2);
      rows.push({ date: statDay(day), market: 'US', kind: 'products', id, shop_id: 's1',
        name: [3, 21].includes(rank) ? '同名水杯' : '商品 ' + id, sales, gmv: sales * 4 });
    }
    rows.push({ date: statDay(day), market: 'US', kind: 'videos', id: 'v-switch',
      name: '换品视频', product_id: day < 10 ? 'p03' : 'p21', sales: 1, gmv: day < 10 ? 100 : 5 });
    rows.push({ date: statDay(day), market: 'US', kind: 'videos', id: 'v03',
      name: '只关联排名第三的商品', product_id: 'p03', sales: 1, gmv: 1 });
    rows.push({ date: statDay(day), market: 'US', kind: 'videos', id: 'v22',
      name: '榜外商品视频', product_id: 'p22', sales: 1, gmv: 1 });
  }
  return rows;
}

async function post(page, base, route, body) {
  const response = await page.request.post(base + '/api/' + route, { data: body });
  const result = await response.json();
  assert.equal(response.status(), 200, route + ' ' + JSON.stringify(result));
  return result;
}

async function checkDecision(page, base, upload, rows) {
  const reason = '同名水杯 p21：销量由 28 件增至 56 件，成交均价维持 4 美元，继续跟踪。';
  const form = page.locator('#research-decision');
  const sales = page.locator('[data-decision-comparison] tbody tr').first();
  assert.deepEqual(await sales.locator('td').allTextContents(), ['56', '28', '+100.0%']);
  await form.locator('[name=reason]').fill(reason);
  await form.locator('button[type=submit]').click();
  await form.locator('output').getByText('选品判断已保存').waitFor();
  // A late reply to an idempotent save must not mark newly edited text as saved, even after redraw.
  let opened, release;
  const pending = new Promise(resolve => { opened=resolve; });
  const resume = new Promise(resolve => { release=resolve; });
  await page.route('**/api/research-decisions', async route => {
    opened();
    await resume;
    await route.continue();
  },{times:1});
  const viewport = page.viewportSize();
  const reply = page.waitForResponse(response => response.url().endsWith('/api/research-decisions'));
  await form.locator('button[type=submit]').click();
  await pending;
  try {
    await form.locator('[name=reason]').fill('暂缓，等待补充样本。');
    await page.setViewportSize({width:540,height:800});
  } finally { release(); }
  await (await reply).finished();
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  assert.equal(await form.locator('[name=reason]').inputValue(),'暂缓，等待补充样本。');
  assert.equal(await form.locator('output').textContent(),'');
  await page.setViewportSize(viewport);
  const last = rows.find(row => row.id === 'p21' && row.date === cutoff);
  await upload([{ ...last, sales: 9, gmv: 36 }, { ...last, date: statDay(21), sales: 90, gmv: 360 }]);

  await form.locator('button[type=submit]').click();
  await form.locator('[data-refresh-decision]').click();
  const reviewed=form.locator('[data-reviewed]');
  await reviewed.waitFor();
  assert.equal(await form.locator('[name=reason]').inputValue(),'暂缓，等待补充样本。');
  assert.equal(await reviewed.evaluate(el=>el.checkValidity()),false);
  await reviewed.check();
  assert.equal(await reviewed.evaluate(el=>el.checkValidity()),true);

  // Reopen from a fresh session, with a corrected fact and a newer reporting week in the same source.
  const context = await page.context().browser().newContext({ locale: 'zh-CN' });
  try {
    const later = await context.newPage();
    const guest = await later.request.get(base + '/api/research-decisions');
    assert.equal(guest.status(), 200);
    assert.equal((await guest.json()).items.length, 0);
    await post(later, base, 'login', { email: 'pilot@test.invalid', password: 'local-test-12345' });
    await later.goto(base + '/#favorites');
    const record = later.locator('[data-decision-record]').filter({ hasText: reason });
    await record.locator('summary').first().click();
    const saved = record.locator('[data-decision-comparison]').first().locator('tbody tr').first();
    assert.deepEqual(await saved.locator('td').allTextContents(), ['56', '28', '+100.0%']);
    await record.locator('[data-compare-decision]').click();
    const current = record.locator('[data-current-decision]');
    await current.getByText('依据已更新').waitFor();
    assert.match(await current.locator('[data-market-risk]').textContent(),/有差异 1 天/);
    assert.equal(await current.locator('tbody tr').first().locator('td').first().textContent(), '57');
    assert.equal(await saved.locator('td').first().textContent(), '56');
    console.log('PASS compare periods, save reasoning, reopen in a new session after revision, and retain original evidence');
  } finally {
    await context.close();
  }
}

async function firstVisit(base, browser) {
  const page=await browser.newPage({ locale:'zh-CN', viewport:{width:1440,height:960} });
  page.setDefaultTimeout(8000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const usage=async()=> (await (await page.request.get(base+'/api/me')).json()).usage;
  const capture=async name=>{
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    if(name==='selection-mobile')await page.waitForFunction(()=>document.querySelector('#sidebar').getBoundingClientRect().right<=1);
    if(process.env.QA_SCREENSHOTS)await page.screenshot({path:path.join(process.env.QA_SCREENSHOTS,name+'.png')});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),name+' layout overflow');
  };
  try {
    await page.goto(base+'/');
    const sample=page.locator('.sample-product');
    await sample.waitFor();
    assert.match(await sample.textContent(),/p02/);
    await capture('welcome');
    await page.locator('.welcome-tabs [href*="sales"]').click();
    await sample.filter({hasText:'p08'}).waitFor();
    assert.match(await sample.textContent(),/47\.2%/);
    assert.match(await page.locator('[data-decision-comparison]').textContent(),/47\.2%/);
    await page.setViewportSize({width:390,height:844});
    await capture('welcome-mobile');
    assert.equal((await usage()).detail_views||0,0);
    await page.setViewportSize({width:1440,height:960});
    await page.locator('[data-sample-open]').click();
    const current=id=>page.locator('.candidate[aria-current][href*="id='+id+'"]');
    await current('p08').waitFor();
    assert.match(await page.locator('.detail-stats').first().textContent(),/47\.2%/);
    assert.match(await page.locator('[data-market-risk]').textContent(),/未核验 7 天/);
    await page.locator('[data-opportunity] summary').click();
    assert.match(await page.locator('[data-opportunity]').innerText(),/标价相差不超过 20%/);
    await capture('selection');
    await page.locator('[data-opportunity] summary').click();
    await page.locator('.candidate[href*="id=p02"]').click();
    await current('p02').waitFor();
    await page.locator('[data-reason-prefix]').first().click();
    const reason=page.locator('#research-decision textarea');
    assert.match(await reason.inputValue(),/17,248\.00/);
    const text='跟进耳机，先核对关联视频。';
    await reason.fill(text);
    await page.locator('[data-decision-panel] details:not(.evidence-help) summary').click();
    await page.locator('[data-decision-panel] a[href*="kind=videos"]').first().click();
    await page.locator('.fact-panel').waitFor();
    await page.goBack();
    await current('p02').waitFor();
    assert.equal(await reason.inputValue(),text);
    await page.setViewportSize({width:390,height:844});
    await page.locator('[data-write-decision]').click();
    assert.equal(await reason.inputValue(),text);
    assert.equal(await page.locator('.candidates details').evaluate(el=>el.open),false);
    await capture('selection-mobile');
    assert.ok(await page.locator('[data-decision-comparison]').evaluate(el=>el.scrollWidth<=el.parentElement.clientWidth+1));
    await page.locator('#research-decision button[type=submit]').click();
    await page.locator('#research-decision output').getByText('选品判断已保存').waitFor();
    await page.goto(base+'/');
    await page.locator('.board-start a[href*="id=p02"]').waitFor();
    await capture('return-mobile');
    await page.locator('.board-start a[href*="id=p02"]').click();
    await page.locator('[data-create-content]').click();
    await page.locator('[data-resume-content]').waitFor();
    assert.match(await page.locator('.brief-preview').textContent(),/p02/);
    await capture('brief-mobile');
    await page.locator('[data-resume-content]').click();
    const register=page.locator('[data-action=register]');
    await register.locator('[name=name]').fill('体验测试');
    await register.locator('[name=email]').fill('demo-creative@test.invalid');
    await register.locator('[name=password]').fill('local-test-12345');
    await register.locator('button').click();
    await page.locator('.ct [data-shot-hint]').waitFor();
    assert.equal(await page.locator('.ct [name=product]').inputValue(),'p02');
    assert.equal((await usage()).generation||0,0);
    await page.goto(base+'/#plans');
    await page.locator('.plan-options').waitFor();
    await capture('plans-mobile');
    await page.goto(base+'/#agent?'+new URLSearchParams({source:'demo',market:'CN',date:'2026-11-19',days:7,product_id:'p08',skill:'community'}));
    const brief=page.locator('[data-brief]');
    await brief.locator('summary').click();
    await brief.locator('[name=channel]').selectOption('note');
    await brief.locator('[name=audience]').fill('地铁通勤的上班族');
    await brief.locator('[name=goal]').selectOption('saves');
    const pendingAsk=page.waitForRequest(r=>r.url().endsWith('/assistant/ask'));
    await page.locator('[data-action=gen] button[type=submit]').click();
    assert.match((await pendingAsk).postDataJSON().text,/渠道：小红书。受众：地铁通勤的上班族。目标：收藏。/);
    const draft=page.locator('.research-draft');
    await draft.locator('summary').click();
    const save=draft.locator('[data-save-draft]').first();
    await save.click();
    await draft.getByText('已保存 v1',{exact:true}).waitFor();
    const first=await draft.locator('textarea').inputValue();
    await draft.locator('textarea').fill('带壳手机能落到底吗？先把壳也算进去，再量底边最厚的地方。');
    await save.click();
    await draft.locator('[data-blind]').click();
    const blind=page.locator('.draft-compare');
    await blind.waitFor();
    assert.deepEqual(await blind.locator('strong').allTextContents(),['A','B']);
    assert.ok(await blind.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.setViewportSize({width:1280,height:900});
    if(process.env.QA_SCREENSHOTS)await blind.screenshot({path:path.join(process.env.QA_SCREENSHOTS,'draft-review.png')});
    const pair=await blind.locator('section p').allTextContents();
    assert.notEqual(pair.indexOf(first),-1);
    await blind.locator('[data-vote]').nth(pair.indexOf(first)).click();
    assert.equal(await blind.locator('[data-adopt]').getAttribute('data-adopt'),'1');
    const loaded=page.waitForResponse(r=>r.url().includes('/assistant/draft?'));
    await blind.locator('[data-adopt]').click();
    await (await loaded).finished();
    await draft.getByText('v1 · 改动未保存',{exact:true}).waitFor();
    assert.equal(await draft.locator('textarea').inputValue(),first);
    console.log('PASS channel controls and blind draft selection without overwriting saved versions');
    assert.deepEqual(errors,[]);
    console.log('PASS public demo, exact growth, candidates, video draft, phone, return visit and account resume');
  } catch(e) {
    console.error(page.url(),errors,(await page.locator('body').innerText()).slice(-550));
    throw e;
  } finally { await page.context().close(); }
}

async function verify(base, page, dir, db, env) {
  const errors = [];
  const externalSearches = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', req => {
    if (new URL(req.url()).pathname === '/api/inspiration/videos') externalSearches.push(req.url());
  });
  await post(page, base, 'register', { email: 'pilot@test.invalid', name: '试点运营', password: 'local-test-12345' });
  const rows = fixture();
  const omitted = row => row.date === statDay(9) || (row.date === statDay(10) && row.id === 'p23');
  const upload = batch => post(page, base, 'import', { source: 'pilot', filename: 'synthetic.json', rows: batch });
  const { source } = await upload(rows.filter(row => !omitted(row)));
  assert.match(source, /^ws-\d+-pilot$/);

  // Independent daily controls include product facts only, even when the source also supplies videos.
  const manifest = ['source,market,date,shop_scope,product_rows,sales,gmv'];
  for (let day = 1; day <= 14; day++) {
    manifest.push([source, 'US', statDay(day), shop, 23, day <= 7 ? 299 : 598, day <= 7 ? 1196 : 2392].join(','));
  }
  const file = path.join(dir, 'controls.csv');
  fs.writeFileSync(file, manifest.join('\n') + '\n');
  execFileSync('python3', ['manage.py', 'import-source-baseline', '--db', db, '--file', file], { cwd: root, env });

  const scope = new URLSearchParams({ source, market: 'US', date: cutoff, days: '14' });
  const ranking = () => base + '/#products?' + scope;
  await page.goto(ranking());
  await page.locator('[data-source-reconciliation][data-matched="12"][data-missing="1"][data-mismatch="1"]').waitFor();
  assert.ok((await page.locator('[data-source-reconciliation]').textContent()).includes(shop));
  const before=await (await page.request.get(base+'/api/detail?'+scope+'&kind=products&id=p21')).json();
  assert.equal(before.market_reconciliation.counts.missing,1);
  assert.equal(before.market_reconciliation.counts.mismatch,1);
  await upload(rows.filter(row=>row.date===statDay(9)));
  const snapshot=async()=> (await page.request.get(base+'/api/detail?'+scope+'&kind=products&id=p21')).json();
  const valid=await snapshot();
  assert.equal(valid.decision_evidence.current.covered_days,14);
  assert.equal(valid.market_reconciliation.counts.mismatch,1);
  await page.goto(base+'/#dashboard?'+scope+'&days=7');
  await page.locator('[data-market-checks]').filter({hasText:'2026-11-10 有差异'}).waitFor();
  assert.match(await page.locator('.kpi-grid').textContent(), /已入库金额变化/);
  const reportFile=page.waitForEvent('download');
  await page.locator('[data-market-report]').click();
  const report=fs.readFileSync(await (await reportFile).path(),'utf8');
  assert.match(report,/上期.*商品覆盖 7\/7.*相符 7 天/);
  assert.match(report,/本期.*商品覆盖 7\/7.*有差异 1 天/);
  assert.match(report,/2026-11-10 有差异/);
  await upload(rows.filter(omitted));
  const repaired=await snapshot();
  assert.equal(repaired.market_reconciliation.counts.matched,14);
  assert.equal(repaired.decision_evidence.version,valid.decision_evidence.version);
  await upload(rows);
  await page.goto(ranking());
  await page.locator('[data-source-reconciliation][data-matched="14"][data-unverified="0"]').waitFor();
  console.log('PASS 14 merchant days, missing delivery, short delivery, repair and replay');

  scope.set('days', '7');
  await page.goto(ranking());
  await page.locator('[data-source-reconciliation][data-matched="7"]').waitFor();
  const download = page.waitForEvent('download');
  await page.locator('[data-export]').click();
  const csv = fs.readFileSync(await (await download).path(), 'utf8').trim().split(/\r?\n/);
  const headers = csv.shift().replace(/^\uFEFF/, '').split(',');
  assert.equal(csv.length, 23);
  const exported = Object.fromEntries(headers.map((name, i) => [name, csv[20].split(',')[i]]));
  assert.deepEqual([exported.id, exported.source, exported.rank, exported.days, exported.sales, Number(exported.gmv)],
    ['p21', source, '21', '7', '56', 224]);

  async function detailFromRanking(id, pageNumber) {
    await page.goto(ranking() + '&page=' + pageNumber);
    await page.locator('a.record[href*="id=' + id + '&"]').click();
    await page.locator('[data-product-inspiration]').waitFor();
  }
  async function checkInspiration(id, expectedVideos, video, linkedDays) {
    await page.locator('[data-product-inspiration]').click();
    const query = new URLSearchParams(new URL(page.url()).hash.split('?')[1]);
    assert.deepEqual(['source', 'market', 'date', 'days', 'product_id'].map(key => query.get(key)),
      [source, 'US', cutoff, '7', id]);
    const panel = page.locator('[data-product-videos]');
    await panel.waitFor();
    const ids = await panel.locator('a[data-video-id]').evaluateAll(links => links.map(a => a.dataset.videoId));
    assert.deepEqual(ids.sort(), expectedVideos);
    const link = panel.locator('a[data-video-id="' + video + '"]');
    assert.ok((await link.textContent()).includes('关联 ' + linkedDays + ' 天'));
    await link.click();
    await page.locator('.fact-panel').waitFor();
    const linked = new URLSearchParams(new URL(page.url()).hash.split('?')[1]);
    assert.deepEqual(['kind', 'id', 'source', 'date', 'days'].map(key => linked.get(key)), ['videos', video, source, cutoff, '7']);
  }
  await detailFromRanking('p03', 1);
  await checkInspiration('p03', ['v-switch', 'v03'], 'v-switch', 2);
  await detailFromRanking('p21', 3);
  await checkInspiration('p21', ['v-switch'], 'v-switch', 5);
  await detailFromRanking('p22', 3);
  await checkInspiration('p22', ['v22'], 'v22', 7);
  assert.deepEqual(externalSearches, []);
  console.log('PASS duplicate product names, products beyond rank 20, video switching products, and CSV ranking');
  await detailFromRanking('p21', 3);
  await checkDecision(page, base, upload, rows);
  const ops=await opsSession.enroll(page,db,{email:'pilot@test.invalid',password:'local-test-12345'},base);
  await page.goto(ops+'/#admin');
  await page.locator('nav [data-tab=weekly]').click();
  const cohort = page.locator('[data-weekly-research] [data-cohort=imported]');
  await cohort.waitFor();
  assert.deepEqual((await cohort.locator('td').allTextContents()).slice(-3), ['1', '1', '100%']);
  const outcomes=page.locator('[data-weekly-outcomes] [data-cohort=imported]');
  const cells=await outcomes.locator('td').allTextContents();
  assert.deepEqual(cells.slice(1,5),['1 / 1 · 100%','1','—','0 / 1 · 0%']);
  assert.match(cells[5],/^\d+ 秒$/);
  const visitors=page.locator('[data-weekly-entries] [data-cohort=home]');
  assert.deepEqual((await visitors.locator('td').allTextContents()).slice(1),['1','1 / 1 · 100%','0 / 1 · 0%','0 / 1 · 0%']);
  const creative=page.locator('[data-weekly-creation] [data-cohort=demo]');
  assert.deepEqual((await creative.locator('td').allTextContents()).slice(1),['1 / 1 · 100%','1','0 / 1 · 0%','—','—','—']);
  console.log('PASS five-minute completion appears in the imported-source weekly report');
  const precise = {market:'US',kind:'products',id:'high',name:'高金额合成样本',sales:4,gmv:'99999999999999.01',date:cutoff};
  const precisionSource = await post(page,base,'import',{source:'precision',rows:[precise]});
  await page.goto(base+'/#products?'+new URLSearchParams({source:precisionSource.source,market:'US',date:cutoff,days:'1'}));
  const rankedGMV = page.locator('table.records tr').filter({hasText:precise.name}).locator('td.num').first();
  await rankedGMV.waitFor();
  assert.ok((await rankedGMV.textContent()).includes('99,999,999,999,999.01'));
  await page.goto(base+'/#detail?'+new URLSearchParams({source:precisionSource.source,market:'US',
    id:precise.id,kind:'products',date:cutoff,days:'1'}));
  const exactGMV = page.locator('[data-decision-comparison] tbody tr').nth(1).locator('td').first();
  await exactGMV.waitFor();
  assert.ok((await exactGMV.textContent()).includes('99,999,999,999,999.01'));
  await post(page,base,'import',{source:'precision',rows:[{...precise,gmv:'99999999999999.02'}]});
  await page.reload();
  await exactGMV.waitFor();
  assert.ok((await exactGMV.textContent()).includes('99,999,999,999,999.02'));
  console.log('PASS exact cent revisions and late responses after editing a decision');
  await page.goto(ranking());
  await page.locator('[data-compare-product]').first().check();
  await page.locator('[data-compare-product]').nth(1).check();
  await page.locator('[data-compare-products]').click();
  const plans=page.locator('[data-candidate-plan]');
  await plans.first().waitFor();
  assert.equal(await plans.count(),2);
  assert.match(await plans.first().locator('[data-contribution]').textContent(),/—/);
  for (const [name,value] of Object.entries({price:4,cost:5,ship:1,other:0,fee:0,commission:0}))
    await plans.first().locator('[name='+name+']').fill(String(value));
  assert.match(await plans.first().locator('[data-contribution]').textContent(),/-2\.00/);
  assert.match(await plans.nth(1).locator('[data-contribution]').textContent(),/—/);
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  for (const plan of await plans.all()) {
    await plan.locator('[name=action]').selectOption('hold');
    await plan.locator('[name=reason]').fill('暂缓投入');
    await plan.locator('[name=condition]').fill('核实成本');
    await plan.locator('summary').click();
    await plan.locator('[name=reference][value=market]').check();
    await plan.locator('button[type=submit]').click();
    await plan.locator('[data-saved]').filter({hasText:'已保存'}).waitFor();
  }
  await page.goto(base+'/#favorites');
  const record=page.locator('[data-decision-record]').filter({hasText:'-2.00'});
  await record.locator('[data-observe-decision]').click();
  await record.locator('[data-observation]').filter({hasText:'已观察 0/7'}).waitFor();
  assert.ok((await record.locator('a[href^="#creative"]').getAttribute('href')).includes('decision_version='));
  await record.locator('[data-publications]').click();
  const publication=record.locator('.publication-form');
  const published=new Date(Date.now()-2*86400000).toISOString().slice(0,10);
  for (const [name,value] of Object.entries({platform:'Store',reference:'pilot-001',version:'v1',published,orders:'0'}))
    await publication.locator('[name='+name+']').fill(value);
  await publication.locator('[name=authorized]').check();
  await publication.locator('button[type=submit]').click();
  await record.locator('[data-publication-panel]').filter({hasText:'下单笔数 0'}).waitFor();
  const fill=async values=>{
    for (const [key,value] of Object.entries(values))
      await publication.locator('[name='+key+']').fill(String(value));
  };
  for (const i of [1,2]) {
    if(i===1) {
      await publication.locator('[data-compare]').check();
      await fill({platform:'Store',account:'creator',sku:'base',material:'A',topic:'opening',hook:'grab',script:'A',hours:24});
      await publication.locator('[name=format]').selectOption('video');
      await publication.locator('[name=traffic]').selectOption('organic');
    } else {
      await fill({reference:'discard',clicks:99});
      await publication.locator('[name=authorized]').check();
      await publication.locator('details summary').click();
      await publication.locator('[name=share_quality]').check();
      page.once('dialog',dialog=>dialog.accept());
      await record.locator('[data-reuse]').first().click();
      assert.equal(await publication.locator('[name=clicks]').inputValue(),'');
      assert.equal(await publication.locator('[name=reference]').inputValue(),'');
      assert.equal(await publication.locator('[name=authorized]').isChecked(),false);
      assert.equal(await publication.locator('[name=share_quality]').isChecked(),false);
      assert.equal(await publication.locator('[name=script]').inputValue(),'A');
    }
    await publication.locator('summary').click();
    await fill({reference:'photo-'+i,version:'v'+i,published,cover:'C'+i,impressions:1000,clicks:50*i,
      plays:200,completed:i===1?150:100,edit_minutes:5});
    await publication.locator('[name=outcome]').selectOption('reworked');
    await publication.locator('[name=share_quality]').check();
    await publication.locator('[name=authorized]').check();
    await publication.locator('button[type=submit]').click();
    await record.locator('.publication-item').filter({hasText:'photo-'+i}).waitFor();
  }
  const pair=record.locator('[data-comparison]');
  await pair.filter({hasText:'点击上升'}).waitFor();
  assert.match(await pair.innerText(),/封面 C1 → C2(.|\n)*点击率 \+5(.|\n)*完播率 -25/);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  if(process.env.QA_SCREENSHOTS)
    await pair.locator('..').screenshot({path:path.join(process.env.QA_SCREENSHOTS,'cover-comparison.png')});
  await page.goto(ops+'/#admin');
  await page.locator('nav [data-tab=weekly]').click();
  const publish=page.locator('[data-weekly-publishing] [data-cohort=imported]');
  await publish.waitFor();
  assert.deepEqual((await publish.locator('td').allTextContents()).slice(1),['0 / 2 · 0%','2','0','2','5 分钟']);
  assert.doesNotMatch(await page.locator('[data-weekly-publishing]').innerText(),/photo-1|creator/);
  if(process.env.QA_SCREENSHOTS) {
    await page.setViewportSize({width:1280,height:900});
    await page.locator('[data-weekly-publishing]').screenshot({path:path.join(process.env.QA_SCREENSHOTS,'weekly.png')});
  }
  console.log('PASS single-change cover observation and opt-in operations report');
  console.log('PASS recorded market risks, side-by-side seller costs, all on hold and independent publication observations');
  assert.deepEqual(errors, []);
}

async function main() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tikflowso-research-'));
  const db = path.join(dir, 'research.db');
  const env = { PATH: process.env.PATH, PYTHONDONTWRITEBYTECODE: '1', TIKFLOWSO_ENV_FILE: path.join(dir, 'empty.env') };
  const server = spawn('python3', ['qa/split_stack.py', '--db', db, '--port', '0'], { cwd: root, env, stdio: ['ignore', 'pipe', 'inherit'] });
  const exited = once(server, 'exit');
  let browser;
  try {
    const lines = createInterface({ input: server.stdout });
    const [ready] = await Promise.race([once(lines, 'line'), exited.then(([code]) => { throw Error('Server exited: ' + code); })]);
    lines.close();
    assert.match(ready, /^tikflowso\s+http:\/\/127\.0\.0\.1:\d+$/);
    const base = ready.trim().split(/\s+/).at(-1);
    browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
    const page = await browser.newPage({ locale: 'zh-CN' });
    page.setDefaultTimeout(10000);
    await firstVisit(base,browser);
    await verify(base, page, dir, db, env);
  } finally {
    try {
      await browser?.close();
    } finally {
      if (server.exitCode === null) server.kill();
      await exited;
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
