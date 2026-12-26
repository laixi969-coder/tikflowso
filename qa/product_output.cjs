// Optional end-to-end run against original, synthetic p08 fixtures in an isolated split stack.
// Review actions exercise the test account only. Inspect the exported files independently.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

module.exports = async function run(base, page, post, fixture, output) {
  const scope = { source:'demo', market:'CN', date:'2026-11-19', days:7 };
  const get = async (route, params = {}) => {
    const response = await page.request.get(base + '/api/' + route, { params });
    assert.ok(response.ok(), await response.text());
    return response.json();
  };
  const send = (route, data) => post(page, base, route, data);
  const field = name => page.locator('.ct [name="' + name + '"]');
  const click = action => page.locator('[data-do="' + action + '"]').first().click();
  const order = page.locator('[data-order] [data-id]');
  const item = id => page.locator('[data-assets] article[data-id="' + id + '"]');
  const errors = [];
  page.on('pageerror', err => errors.push(err.message));
  fs.mkdirSync(output, {recursive:true});
  await send('register', {email:'production@example.test', name:'验收', password:'quality-test-12345'});
  const {items:[product]} = await get('rankings', {...scope, kind:'products', sort:'sales', intent:'selection'});
  assert.equal(product.id, 'p08');
  const focus = product.id;
  const {decision_evidence:evidence} = await get('detail', {...scope, id:focus, kind:'products'});
  const reason = '销量排在本期第一。先验证带壳适配，不承诺稳定性。';
  const {id} = await send('research-decisions', {...scope, product:focus, reason, request_key:'p08',
    version:evidence.version});
  const link = {decision_id:id, decision_version:evidence.version};
  const library = await get('assistant/skills');
  const ask = (skill, extra={}) => send('assistant/ask', {...scope,...link,focus,exact:true,locale:'zh-CN',
    skill,text:library.items.find(row => row.id===skill).prompt.zh,...extra});
  const opportunity = await ask('opportunity');
  const cue_index = opportunity.cues.findIndex(cue => cue.text.includes('手机壳'));
  assert.ok(cue_index >= 0);
  const script = await ask('video_script', {chat:opportunity.chat, cue_turn:opportunity.turn, cue_index});
  const community = await ask('community');
  const brief = await ask('image_prompts');
  const pages = brief.result.split('\n').filter(row=>/^\d\. .* ｜ /.test(row)).map(row=>row.split(' ｜ '));
  assert.equal(pages.length, 4, brief.result);
  assert.doesNotMatch(community.draft,/拍清|机位|镜头/);
  fs.writeFileSync(path.join(output,'script.txt'), script.draft+'\n');
  fs.writeFileSync(path.join(output,'gallery.txt'), brief.result.split('\n\n').at(-1)+'\n');
  fs.writeFileSync(path.join(output,'selection.json'), JSON.stringify({scope, reason, product, evidence}, null, 2));
  console.log(product.id, product.sales, community.draft, script.draft);
  async function enter(answer, dir, ext) {
    const {chat,turn,draft} = answer;
    const {revision} = await send('assistant/draft',{chat,turn,draft,revision:0});
    await page.goto(base+'/#creative?'+new URLSearchParams({tool:'content', ...scope, ...link,
      product_id:focus, chat, turn, revision}));
    await page.locator('[data-confirmed-script]').filter({hasText: draft.split('\n')[0]}).waitFor();
    assert.equal(await field('product').inputValue(), focus);
    await field('sku').fill('p08-blue-CGI');
    await field('consent').check();
    await field('rights').selectOption('export');
    await field('files').setInputFiles(pages.map((_,i)=>path.join(fixture,dir,'0'+(i+1)+ext)));
    await click('upload');
    await order.nth(3).waitFor({timeout:30000});
    return order.evaluateAll(nodes => nodes.map(el=>el.dataset.id));
  }
  async function approve(id) {
    await item(id).locator('[data-do=inspect]').click();
    const modal = page.locator('dialog.ct-modal');
    await modal.locator('[data-check=product]').waitFor();
    for (const check of await modal.locator('[data-check]').all()) await check.check();
    await modal.locator('[data-do=approved]').click();
    await modal.waitFor({state:'detached'});
  }
  async function download(name, body) {
    await click('tab-gallery');
    const proof=page.locator('[data-preflight]');
    if (name==='video')assert.match(await proof.innerText(),/静音.*4 段字幕.*结构示意/);
    else assert.equal(await proof.locator('img').count(),2);
    await proof.screenshot({path:path.join(output,name+'-check.png')});
    await field('publicTitle').fill(pages[0][1]);
    await field('body').fill(body + '\n画面为结构示意，适配请以实物为准。');
    await field('tags').fill('#手机支架 #带壳适配');
    await field('checkCopy').check();
    await field('checkOrder').check();
    await click('review-delivery');
    await page.getByText('已确认当前版本').waitFor();
    const pending = page.waitForEvent('download');
    await click('export');
    await (await pending).saveAs(path.join(output,name+'.zip'));
  }
  try {
    const stills = await enter(community,'stills','.png');
    for (const [i,original] of stills.entries()) {
      await item(original).locator('[data-do=edit]').click();
      const modal = page.locator('dialog.ct-modal');
      await modal.locator('[name=copy]').fill(pages[i][1]);
      await modal.locator('details summary').click();
      await modal.locator('[name=kicker]').fill('0'+(i+1)+' / 04    折叠手机支架    ·    结构示意');
      await modal.locator('[name=subhead]').fill(pages[i][2]);
      if (i===0) {
        assert.equal(await modal.locator('[data-layout] canvas').count(),3);
        await modal.locator('[data-layout=bottom]').click();
        await modal.locator('[data-square]').check();
        assert.ok(await modal.locator('[data-layout] canvas').evaluateAll(list=>list.every(c=>c.width===c.height)));
        await modal.locator('[data-square]').uncheck();
        await modal.locator('[data-layout=paper]').click();
        await modal.locator('details').screenshot({path:path.join(output,'cover-choices.png')});
      }
      await modal.locator('[data-act=heading]').click();
      assert.equal(await modal.locator('[data-labels] button').count(),3,await modal.locator('output').innerText());
      await modal.locator('[data-act=save]').click();
      await modal.waitFor({state:'detached'});
      await approve(await order.nth(i).getAttribute('data-id'));
    }
    await click('use-body');
    assert.equal(await field('body').inputValue(),community.draft);
    await download('gallery',community.draft);
    console.log('PASS approved gallery');
    const clips = await enter(script,'clips','.mp4');
    for (const clip of clips) await approve(clip);
    await click('tab-gallery');
    assert.equal(await field('timed').isChecked(), false);
    await field('timed').check();
    await field('illustration').check();
    await click('sequence');
    await click('quote');
    await click('confirm');
    await page.locator('[data-do=result]').waitFor({timeout:30000});
    const inventory = await get('content-remakes');
    const movie = inventory.assets.find(a=>a.details.kind==='sequence');
    assert.equal(movie.details.timeline.length,4);
    assert.equal(movie.details.seconds,15);
    assert.equal(movie.details.audio,false);
    assert.equal(movie.details.script_turn,script.turn);
    assert.equal(movie.details.decision_id,id);
    assert.doesNotMatch(JSON.stringify(inventory),/subtitle_png/);
    await approve(movie.id);
    await click('clear');
    await item(movie.id).locator('[data-do=pick]').click();
    await download('video',community.draft);
    await page.setViewportSize({width:390,height:850});
    assert.ok(await page.locator('.ct').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    assert.deepEqual(errors,[]);
    console.log('PASS selection, cue, saved script, silent MP4, subtitles, mobile layout');
  } catch (error) {
    console.error(errors,(await page.locator('body').innerText()).slice(-780));
    throw error;
  }
};
