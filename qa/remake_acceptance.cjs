// Runs in the disposable, signed-in product session created by content_acceptance.cjs.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {createHash} = require('node:crypto');

module.exports = async function verifyRemake(base, page) {
  const dir = process.env.TIKFLOWSO_PROOF_DIR;
  if(dir) fs.mkdirSync(dir,{recursive:true});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const click = name => page.locator('[data-rm="' + name + '"]').first().click();
  const board = page.locator('.rm [data-form="render"]');
  const wait = {timeout: 45000};
  await page.setViewportSize({width: 1250, height: 850});
  await page.goto(base + '/#creative?tool=remake');
  try {
    await click('sample');
    await page.locator('[data-rm=choose]').waitFor(wait);
    await click('choose');
    await page.locator('[name=actor][value=example]').check();
    await page.locator('[data-form=board] button.primary').click();
    await board.waitFor(wait);
    const durations = board.locator('[name=seconds]');
    assert.equal(await durations.count(), 4);
    for (const [i, duration] of ['2.52', '2.52', '2.52', '2.44'].entries()) {
      await durations.nth(i).fill(duration);
    }
    await board.locator('[name=dialogue]').nth(1).fill('这款外套衣长 50 cm');
    await board.locator('[name=dialogue]').first().fill('原价100元，现价69元');
    await board.locator('[value=render]').click();
    await page.locator('[data-rm=variant]').waitFor(wait);
    const original = page.url();
    const delivery = page.locator('[data-form=delivery]');
    await delivery.locator('..').locator('summary').click();
    const cover=delivery.locator('.rm-cover');
    const choices=cover.locator('[data-cover-frame]');
    await choices.nth(2).waitFor();
    const slider=cover.locator('[name=cover_frame]');
    const snapshot=()=>cover.locator('.rm-cover-stage canvas').evaluate(c=>c.toDataURL());
    const first=await snapshot();
    await choices.nth(1).click();
    assert.notEqual(await snapshot(),first);
    assert.equal(await slider.inputValue(),'151');
    if(dir) await cover.screenshot({path:path.join(dir,'delivery-cover.png')});
    await page.setViewportSize({width:390,height:844});
    await cover.locator('[data-crop=square]').click();
    await page.waitForFunction(()=>document.querySelector('#sidebar').getBoundingClientRect().right<=0);
    const box=await cover.locator('.rm-cover-stage canvas').boundingBox();
    assert.equal(box.width,box.height);
    assert.ok(await cover.evaluate(el=>el.scrollWidth<=el.clientWidth && el.getBoundingClientRect().right<=innerWidth));
    if(dir) await cover.screenshot({path:path.join(dir,'delivery-cover-mobile.png')});
    await cover.locator('[data-step="-1"]').click();
    assert.equal(await slider.inputValue(),'150');
    await cover.locator('[data-step="1"]').click();
    assert.equal(await slider.inputValue(),'151');
    await page.setViewportSize({width:1250,height:850});
    await slider.press('ArrowRight');
    assert.equal(await slider.inputValue(),'152');
    assert.deepEqual(await delivery.locator('[name=end]').evaluateAll(nodes => nodes.map(n => Number(n.value))),
      [2.5, 5.042, 7.542, 10]);
    await delivery.locator('[name=confirmed]').check();
    const caption = delivery.locator('[name=caption]').nth(1);
    await caption.fill('这款外套衣长 30 cm');
    await delivery.locator('button.primary').click();
    await page.locator('.rm output').filter({hasText:/尺寸不符/}).waitFor();
    await caption.fill('这款外套衣长 50 cm');
    const price=delivery.locator('[name=caption]').first();
    await price.fill('原价100元，现价59元');
    await delivery.locator('button.primary').click();
    const conflict=delivery.locator('fieldset').first();
    await conflict.locator('[role=alert]').filter({hasText:/第 1 条字幕.*价格不符.*59元.*69元/}).waitFor();
    assert.equal(await price.getAttribute('aria-invalid'),'true');
    assert.ok(await price.evaluate(el=>el===document.activeElement));
    if(dir) await conflict.screenshot({path:path.join(dir,'delivery-price-conflict.png')});
    await price.fill('原价100元，现价69元');
    assert.equal(await price.getAttribute('aria-invalid'),null);
    const downloading = page.waitForEvent('download', wait);
    await delivery.locator('button.primary').click();
    const downloaded = await downloading;
    assert.equal(downloaded.suggestedFilename(), 'tikflowso-video.zip');
    assert.equal(await downloaded.failure(), null);
    const zip=await downloaded.path();
    const read=file=>execFileSync('unzip',['-p',zip,file],{maxBuffer:100*1024*1024});
    const manifest=JSON.parse(read('manifest.json'));
    assert.equal(manifest.cover.frame,152);
    assert.equal(manifest.cover.shot,3);
    assert.match(String(read('subtitles.srt')),/原价100元，现价69元/);
    for(const [file,digest] of Object.entries(manifest.sha256))
      assert.equal(createHash('sha256').update(read(file)).digest('hex'),digest);
    if(dir){
      await downloaded.saveAs(path.join(dir,'delivery.zip'));
      fs.writeFileSync(path.join(dir,'delivery-cover.jpg'),read('cover.jpg'));
      await cover.locator('[data-crop=full]').click();
      await cover.screenshot({path:path.join(dir,'delivery-cover-selected.png')});
    }
    await click('variant');
    await board.waitFor(wait);
    assert.notEqual(page.url(), original);
    assert.equal(await board.locator('[name=dialogue]').first().inputValue(), '原价100元，现价69元');
    assert.deepEqual(errors, []);
    console.log('PASS remake sample, edited 24 fps timeline, subtitle conflict, delivery ZIP and variant');
  } catch(error) {
    console.error(errors, (await page.locator('body').innerText()).slice(-950));
    throw error;
  }
};
