// Runs in the disposable, signed-in product session created by content_acceptance.cjs.
const assert = require('node:assert/strict');

module.exports = async function verifyRemake(base, page) {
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
    await board.locator('[name=dialogue]').first().fill('50 mL $49');
    await board.locator('[value=render]').click();
    await page.locator('[data-rm=variant]').waitFor(wait);
    const original = page.url();
    const delivery = page.locator('[data-form=delivery]');
    await delivery.locator('..').locator('summary').click();
    assert.deepEqual(await delivery.locator('[name=end]').evaluateAll(nodes => nodes.map(n => Number(n.value))),
      [2.5, 5.042, 7.542, 10]);
    await delivery.locator('[name=confirmed]').check();
    const caption = delivery.locator('[name=caption]').first();
    await caption.fill('30 mL $49');
    await delivery.locator('button.primary').click();
    await page.locator('.rm output').filter({hasText:/容量不符/}).waitFor();
    await caption.fill('50 mL $49');
    const downloading = page.waitForEvent('download', wait);
    await delivery.locator('button.primary').click();
    const downloaded = await downloading;
    assert.equal(downloaded.suggestedFilename(), 'tikflowso-video.zip');
    assert.equal(await downloaded.failure(), null);
    await click('variant');
    await board.waitFor(wait);
    assert.notEqual(page.url(), original);
    assert.equal(await board.locator('[name=dialogue]').first().inputValue(), '50 mL $49');
    assert.deepEqual(errors, []);
    console.log('PASS remake sample, edited 24 fps timeline, subtitle conflict, delivery ZIP and variant');
  } catch(error) {
    console.error(errors, (await page.locator('body').innerText()).slice(-950));
    throw error;
  }
};
