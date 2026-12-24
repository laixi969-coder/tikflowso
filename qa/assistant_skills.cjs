// Exercise each template using a fresh empty-key SQLite deployment and a real Chrome page.
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {spawn}=require('node:child_process'),{once}=require('node:events'),{createInterface}=require('node:readline');
const {chromium}=require(process.env.PLAYWRIGHT_CORE||'playwright-core');
const root=path.resolve(__dirname,'..'),dir=fs.mkdtempSync(path.join(os.tmpdir(),'tikflowso-skills-'));
const env=Object.fromEntries(Object.entries(process.env).filter(([key])=>!key.startsWith('TIKFLOWSO_')));
env.TIKFLOWSO_ENV_FILE=path.join(dir,'empty.env');env.DASHSCOPE_API_KEY='';
const server=spawn('python3',['server.py','--db',path.join(dir,'qa.db'),'--port','0'],{cwd:root,env,stdio:['ignore','pipe','inherit']});
async function main(){
  const line=createInterface({input:server.stdout});const [ready]=await once(line,'line');line.close();
  const base=ready.trim().split(/\s+/).at(-1);
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try{
    const page=await browser.newPage({viewport:{width:920,height:800}}),errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    const url=base+'/#agent?market=GB&source=demo&days=7&date=2026-11-15';
    await page.goto(url);
    const cards=page.locator('button[data-skill]'),input=page.locator('textarea[name=text]');
    await cards.first().waitFor();assert.equal(await cards.count(),12);
    const library=await (await page.request.get(base+'/api/assistant/skills')).json();
    const cloud=await (await page.request.get(base+'/api/config')).json();assert.equal(cloud.model,false);
    let count=0,chat='',savedDraft='';
    for(const group of library.groups){
      await page.locator('[data-group="'+group.id+'"]').click();assert.equal(await cards.count(),3);
      for(const template of library.items.filter(s=>s.group===group.id)){
        await page.locator('[data-skill="'+template.id+'"]').click();
        assert.equal(await input.inputValue(),template.prompt.zh);
        if(template.id==='interest')await page.locator('[name=comments]').fill('多少钱？\n多少钱？\n不想买，别发链接了。');
        if(template.id==='video_script'){
          await page.locator('[name=comments]').fill('周五能送到吗？私下询问');
          await input.fill('拍摄自然光下的展示');await page.locator('[name=focus]').fill('p01');
          await page.locator('[data-locale-toggle]').click();
          assert.equal(await input.inputValue(),'拍摄自然光下的展示');
          await page.getByRole('button',{name:'Run template'}).waitFor();
          await page.locator('[data-locale-toggle]').click();
        }
        await page.locator('[data-action=gen] [type=submit]').click();
        const turn=page.locator('[data-turns] article').nth(count++);
        await turn.waitFor();
        assert.ok((await turn.innerText()).includes(template.title.zh));
        const href=await turn.locator('a').first().getAttribute('href');
        const ref=new URLSearchParams(href.split('?')[1]);assert.equal(ref.get('market'),'GB');assert.equal(ref.get('days'),'7');
        if(template.id==='interest'){
          assert.match(await turn.innerText(),/粘贴的评论 · 3[\s\S]*去重后共 2 条[\s\S]*拒绝，停止推销/);
        }
        if(template.id==='video_script'){
          assert.equal(ref.get('id'),'p01');
          const edited='现场拍摄草稿 QA';
          await turn.locator('summary').click();
          savedDraft=await turn.locator('[data-draft]').inputValue();
          assert.match(savedDraft,/预计送达日期/);
          assert.doesNotMatch(savedDraft,/私下询问|GMV|制作说明|粘贴第/);
          await turn.locator('[data-draft]').fill(edited);
          const next=page.waitForEvent('download');await turn.locator('[data-download-draft]').click();
          assert.equal(fs.readFileSync(await (await next).path(),'utf8'),edited);
          await turn.locator('[data-shootable]').selectOption('0');
          await turn.locator('[data-save-draft]:not([data-produce])').click();
          await turn.getByText('已保存 v1',{exact:true}).waitFor();
          assert.equal(await turn.locator('[data-shootable]').inputValue(),'0');
          savedDraft=edited;
        }
        chat=await page.locator('[data-history]').inputValue();
      }
    }
    await page.goto(url+'&chat='+chat);await page.locator('[data-turns] article').nth(11).waitFor();
    await page.reload();
    const restored=page.locator('[data-turns] article').filter({hasText:'拍摄自然光下的展示'});
    assert.equal(await restored.locator('[data-draft]').inputValue(),savedDraft);
    assert.ok(await restored.locator('[data-shootable]').isDisabled());
    await restored.locator('summary').click();
    await restored.locator('[data-draft]').fill('现场拍摄草稿 QA 第二稿');
    await restored.locator('[data-save-draft]:not([data-produce])').click();
    await restored.getByText('已保存 v2',{exact:true}).waitFor();
    await restored.locator('[data-load-version]').selectOption('1');
    await restored.getByText('v1 · 改动未保存',{exact:true}).waitFor();
    assert.equal(await restored.locator('[data-draft]').inputValue(),savedDraft);
    await page.locator('[data-locale-toggle]').click();
    await page.locator('[data-group=operations]').click();
    await page.getByRole('button',{name:/Full-cycle shop plan/}).click();
    assert.equal(await input.inputValue(),library.items.find(s=>s.id==='shop_plan').prompt.en);
    await page.locator('[name=focus]').fill('no-such-shop-qa');await page.getByRole('button',{name:'Run template'}).click();
    await page.getByText(/No qualifying records with comparable measurements/).first().waitFor();
    await page.locator('[data-new]').click();await page.locator('[data-question]').first().click();
    await page.locator('[data-turns] a').first().waitFor();
    assert.equal(await page.locator('[data-turns] article').count(),1);
    let posts=0;
    page.on('request',r=>{if(r.url().endsWith('/api/assistant/ask'))posts++;});
    await page.setViewportSize({width:390,height:844});
    for(const [link,skill] of [['creators','creator_fit'],['research','opportunity'],['script','video_script']]){
      await page.goto(base+'/#detail?kind=products&id=p01&market=GB&source=demo&days=7&date=2026-11-15');
      const action=page.locator('[data-product-'+link+']');
      await action.scrollIntoViewIfNeeded();
      if(process.env.QA_SHOTS)await page.screenshot({path:path.join(process.env.QA_SHOTS,'product.png')});
      await action.click();
      await page.locator('[data-skill="'+skill+'"][aria-pressed=true]').waitFor();
      assert.equal(await page.locator('[name=focus]').inputValue(),skill==='creator_fit'?'':'p01');
      if(skill==='creator_fit')assert.equal(await page.locator('[name=product_id]').inputValue(),'p01');
      assert.equal(posts,0);
      assert.equal(await page.locator('[name=comments]').isVisible(),skill!=='creator_fit');
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
    await page.locator('[name=comments]').fill('Can I use this offline?');
    const sent=page.waitForRequest(r=>r.url().endsWith('/api/assistant/ask'));
    await page.getByRole('button',{name:'Run template'}).click();
    const body=(await sent).postDataJSON();
    for(const [key,value] of Object.entries({market:'GB',source:'demo',date:'2026-11-15',days:7,focus:'p01',exact:true}))
      assert.equal(String(body[key]),String(value));
    await page.getByText(/Check whether offline use applies/).first().waitFor();
    assert.equal(await page.locator('[data-draft]').count(),0);
    assert.equal(await page.locator('[name=focus]').inputValue(),'p01');
    await page.locator('[name=comments]').fill('Will it arrive by Friday?');
    await page.getByRole('button',{name:'Run template'}).click();
    await page.locator('[data-turns] summary').click();
    assert.match(await page.locator('[data-draft]').inputValue(),/delivery estimate/);
    if(process.env.QA_SHOTS)await page.screenshot({path:path.join(process.env.QA_SHOTS,'script.png')});
    await page.locator('[data-skill=creator_fit]').click();
    assert.equal(await page.locator('[name=focus]').inputValue(),'');
    assert.equal(await page.locator('[name=product_id]').inputValue(),'p01');
    const creator=page.waitForRequest(r=>r.url().endsWith('/api/assistant/ask'));
    await page.getByRole('button',{name:'Run template'}).click();
    const creatorInput=(await creator).postDataJSON();
    assert.equal(creatorInput.product_id,'p01');
    assert.equal(creatorInput.focus,'');
    await page.locator('[data-turns] article').nth(2).waitFor();
    await page.locator('[data-skill=opportunity]').click();
    await page.locator('[name=comments]').fill('What size should I choose?\nWill it arrive by Friday? private-QA');

    await page.getByRole('button',{name:'Run template'}).click();
    await page.locator('[data-cue-choice]').selectOption('1');
    await page.locator('[data-use-cue]').click();
    assert.match(await page.locator('[data-selected-cue]').innerText(),/private-QA/);
    assert.ok(await page.locator('[name=comments]').isHidden());
    const follow=page.waitForRequest(r=>r.url().endsWith('/api/assistant/ask'));
    await page.getByRole('button',{name:'Run template'}).click();
    const followInput=(await follow).postDataJSON();
    assert.equal(followInput.focus,'p01');
    assert.ok(followInput.cue_turn);
    assert.equal(followInput.cue_index,1);
    assert.doesNotMatch(JSON.stringify(followInput),/private-QA/);
    const script=page.locator('[data-turns] article').nth(4);
    await script.locator('summary').click();
    const scriptText=await script.locator('[data-draft]').inputValue();
    assert.match(scriptText,/delivery estimate/);
    assert.doesNotMatch(scriptText,/private-QA/);
    const finalScript=scriptText.replace('Show ', 'Final take. Show ');
    assert.match(finalScript,/Final take/);
    await script.locator('[data-draft]').fill(finalScript);
    const handoff=page.waitForURL(/#creative\?tool=content&/);
    await script.locator('[data-produce]').click();
    await handoff;
    const href=page.url();
    assert.doesNotMatch(href,/private-QA|Final|Friday/);
    const ref=new URLSearchParams(href.split('?')[1]);
    for(const [key,value] of Object.entries({market:'GB',source:'demo',date:'2026-11-15',days:7,product_id:'p01',revision:1}))
      assert.equal(ref.get(key),String(value));
    const handoffBody=await (await page.request.get(base+'/api/assistant/draft?'+ref)).json();
    assert.equal(handoffBody.draft,finalScript);
    assert.doesNotMatch(JSON.stringify(handoffBody),/private-QA|Friday/);
    await page.locator('[data-resume-content]').click();
    const register=page.locator('[data-action=register]');
    await register.locator('[name=name]').fill('Script QA');
    await register.locator('[name=email]').fill('script-qa@example.test');
    await register.locator('[name=password]').fill('test-qa-script-1234');
    await register.locator('button[type=submit]').click();
    const confirmed=page.locator('[data-confirmed-script]');
    await confirmed.waitFor();
    assert.match(await confirmed.textContent(),/Final take/);
    assert.doesNotMatch(await confirmed.textContent(),/private-QA|Friday/);
    const prompt=page.locator('.ct [name=prompt]');
    assert.equal(await prompt.inputValue(),'');
    await page.locator('[data-use-shot]').nth(1).click();
    assert.match(await prompt.inputValue(),/Final take/);
    assert.doesNotMatch(await prompt.inputValue(),/private-QA|Friday/);
    await page.locator('[data-locale-toggle]').click();
    for(const [tool,brief,expected] of [
      ['promotion','通勤衬衫，尺码怎么选？限时五折','量尺起止点'],
      ['title','大容量通勤包，想强调全网第一','好拿吗'],
      ['product_title','陶瓷杯，350 ml，限时五折','350 ml'],
      ['outreach','陶瓷杯，搬家礼物主题，佣金未定','常用杯'],
    ]){
      await page.goto(base+'/#creative?tool='+tool);
      await page.locator('.tf-back').waitFor();
      await input.fill(brief);
      const form=page.locator('[data-action=gen]');
      await form.locator('button[type=submit]').click();
      await form.locator('output').filter({hasText:expected}).waitFor();
      assert.doesNotMatch(await form.locator('output').innerText(),/限时|全网|佣金未定/);
    }
    assert.deepEqual(errors,[]);
    console.log('PASS 12 templates, saved revisions, cue to script, mobile registration, approved shot handoff, two languages and creator scope');
  }finally{await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{server.kill();fs.rmSync(dir,{recursive:true,force:true});});
