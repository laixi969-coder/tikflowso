const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createInterface } = require('node:readline');
const { chromium } = require('playwright-core');

const root = path.resolve(__dirname, '..');
async function post(page, base, route, body) {
  const response = await page.request.post(base + '/api/' + route, { data: body });
  const result = await response.json();
  assert.equal(response.status(), 200, route + ' ' + JSON.stringify(result));
  return result;
}

async function verify(base, page) {
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('response', (r) => {
    if (r.status() >= 400) console.log(r.status(), r.url());
  });
  await post(page, base, 'register', {
    email: 'studio@example.test',
    name: '创作',
    password: 'content-test-12345',
  });
  const product = {
    date: '2026-11-14',
    kind: 'products',
    id: 'coat-01',
    name: '外套',
    market: 'US',
    sales: 2,
    gmv: 200,
    profile: { reviews: [{ text: '担心袖长，尺码怎么选？' }] },
  };
  const { source } = await post(page, base, 'import', { source: 'studio', rows: [product] });
  await page.goto(
    base +
      '/#detail?' +
      new URLSearchParams({
        market: product.market,
        kind: product.kind,
        id: product.id,
        date: product.date,
        days: 1,
        source,
      }),
  );
  await page.locator('[data-create-content]').click();
  const click = (id) =>
    page
      .locator('[data-do="' + id + '"]')
      .first()
      .click();
  const field = (name) => page.locator('.ct [name="' + name + '"]');
  try {
    await field('product').waitFor();
    assert.equal(await field('product').inputValue(), product.id);
    const hint=page.locator('[data-shot-hint]');
    assert.match(await hint.innerText(),/量尺起止点/);
    assert.doesNotMatch(await hint.innerText(),/担心袖长/);
    await field('product').fill('another-coat');
    await field('product').blur();
    assert.ok(await hint.isHidden());
    await field('product').fill(product.id);
    await field('product').blur();
    assert.ok(await hint.isVisible());
    assert.ok((await page.locator('[data-context]').textContent()).includes(source));
    await field('sku').fill('coat-black');
    await field('consent').check();
    await field('rights').selectOption('export');
    await field('files').setInputFiles(path.join(root, 'remake/resources/sample/example-0.jpg'));
    await click('upload');
    await page.locator('.ct-item').waitFor();
    await click('save');
    await page.getByText('已保存 v1').waitFor();
    await page.reload();
    await field('draft').selectOption({ index: 1 });
    await click('open');
    await page.locator('.ct-item').waitFor();
    assert.equal(await field('sku').inputValue(), 'coat-black');
    await field('scene').fill('室内\n室外');
    await field('copies').fill('2');
    await click('plan');
    assert.equal(await page.locator('[data-row]').count(), 4);
    // Exercise quota reduction without contacting a provider or submitting a paid job.
    const quotes=[];
    const route='**/api/content-remakes/quotes';
    await page.route(route,async request=>{
      const {items}=request.request().postDataJSON();
      quotes.push(items.length);
      await request.fulfill({json:{id:'preview-only',remaining:1,quota:items.length,
        items:items.map(i=>({...i,provider:{label:'个人 · example.invalid',reserve:null}}))}});
    });
    await click('quote');
    await page.locator('[data-do=limit-one]').waitFor();
    assert.equal(await page.locator('[data-do=confirm]').count(),0);
    assert.match(await page.locator('[data-cost]').textContent(),/还差 3 次/);
    await click('limit-one');
    await page.locator('[data-do=confirm]').waitFor();
    assert.deepEqual(quotes,[4,1]);
    assert.equal(await page.locator('[data-row]:checked').count(),1);
    assert.match(await page.locator('[data-cost]').textContent(),/外部费用未知/);
    await page.locator('[data-row]').first().uncheck();
    assert.equal(await page.locator('[data-do=confirm]').count(),0);
    await page.unroute(route);
    await click('edit');
    await page.locator('dialog.ct-modal .ct-stage canvas').waitFor();
    await page.locator('dialog.ct-modal [name=copy]').fill('黑色外套');
    await page.locator('[data-act=type]').click();
    await page.locator('[data-labels] button').waitFor();
    const width = page.locator('dialog.ct-modal [data-box="2"]');
    const oldWidth = await width.inputValue();
    await width.fill(String(Math.floor(Number(oldWidth)/2)));
    for (const action of ['crop','fill','overlay']) {
      await page.locator('[data-act='+action+']').click();
      await page.locator('dialog.ct-modal output').filter({hasText:/整段文字|遮挡/}).waitFor();
      assert.equal(await page.locator('[data-labels] button').count(),1);
    }
    await width.fill(oldWidth);
    await page.locator('[data-act=save]').click();
    await page.locator('dialog.ct-modal').waitFor({ state: 'detached' });
    await click('inspect');
    await page.locator('dialog.ct-modal [data-reason]').selectOption('unverified');
    await click('rejected');
    await page.locator('dialog.ct-modal').waitFor({ state: 'detached' });
    await click('inspect');
    await page.locator('[data-reviews] summary').click();
    await page.locator('[data-reviews] p').filter({hasText:'无法核验'}).waitFor();
    for (const check of await page.locator('dialog.ct-modal [data-check]').all()) await check.check();
    await click('approved');
    await page.locator('dialog.ct-modal').waitFor({ state: 'detached' });
    await click('tab-gallery');
    await field('publicTitle').fill('黑色外套');
    await field('body').fill('侧面细节');
    async function review() {
      await field('checkCopy').check();
      await field('checkOrder').check();
      await click('review-delivery');
      await page.getByText('已确认当前版本').waitFor();
    }
    await review();
    await field('tags').fill('#外套');
    assert.equal(await field('checkCopy').isChecked(), false);
    await click('export');
    await page.getByText('请先确认当前版本的交付文案及顺序').waitFor();
    await review();
    const dl = page.waitForEvent('download');
    await click('export');
    assert.equal((await dl).suggestedFilename(), 'tikflowso-content.zip');
    await click('sequence');
    await click('quote');
    await page.locator('[data-do=confirm]').waitFor();
    assert.match(await page.locator('[data-cost]').textContent(),/本机合成，不向模型平台发送/);
    await click('confirm');
    await page.locator('[data-do=result]').waitFor({ timeout: 20000 });
    await click('result');
    await page.locator('dialog.ct-modal video').waitFor();
    await click('close');
    await page.setViewportSize({ width: 390, height: 850 });
    assert.ok(await page.locator('.ct').evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
    assert.deepEqual(errors, []);
    console.log('PASS upload, draft reload, plan, edit, review, ZIP, local video, mobile layout');
  } catch (e) {
    console.error(errors, (await page.locator('body').innerText()).slice(-900));
    throw e;
  }
}
async function main() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tikflowso-content-'));
  const db = path.join(dir, 'content.db');
  const env = {
    PATH: process.env.PATH,
    PYTHONDONTWRITEBYTECODE: '1',
    TIKFLOWSO_ENV_FILE: path.join(dir, 'empty.env'),
  };
  const server = spawn('python3', ['qa/split_stack.py', '--db', db, '--port', '0'], {
    cwd: root,
    env,
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  const exited = once(server, 'exit');
  let browser;
  try {
    const lines = createInterface({ input: server.stdout });
    const [ready] = await Promise.race([
      once(lines, 'line'),
      exited.then(([code]) => {
        throw Error('Server exited: ' + code);
      }),
    ]);
    lines.close();
    assert.match(ready, /^tikflowso\s+http:\/\/127\.0\.0\.1:\d+$/);
    const base = ready.trim().split(/\s+/).at(-1);
    browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
    const page = await browser.newPage({ locale: 'zh-CN' });
    page.setDefaultTimeout(10000);
    if (process.argv[2] === '--output-fixture') {
      await require('./product_output.cjs')(base, page, post, process.argv[3], process.argv[4]);
      return;
    }
    await verify(base, page);
    await require('./remake_acceptance.cjs')(base, page);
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

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
