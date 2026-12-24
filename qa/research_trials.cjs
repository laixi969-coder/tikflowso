// Synthetic moderator records in a disposable product and operations pair.
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {spawn}=require('node:child_process'),{once}=require('node:events'),{createInterface}=require('node:readline');
const {chromium}=require('playwright-core');
const sessions=require('./ops_session.cjs');

async function main(){
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'tikflowso-trials-'));
  const db=path.join(dir,'trials.db');
  const env=Object.fromEntries(Object.entries(process.env).filter(([key])=>!key.startsWith('TIKFLOWSO_')&&!key.startsWith('STRIPE_')));
  env.TIKFLOWSO_ENV_FILE=path.join(dir,'empty.env');
  const service=spawn('python3',['qa/split_stack.py','--db',db],{cwd:path.resolve(__dirname,'..'),env,stdio:['ignore','pipe','inherit']});
  let browser;
  try{
    const line=createInterface({input:service.stdout});
    const [ready]=await once(line,'line');line.close();
    const product=ready.trim().split(/\s+/).at(-1),ops=sessions.origin(db);
    browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||undefined});
    const page=await browser.newPage();
    const account={name:'Moderator',email:'trials@example.test',password:'synthetic-trial-1234'};
    assert.equal((await page.request.post(product+'/api/register',{data:account})).status(),200);
    assert.equal((await page.request.post(product+'/api/admin/trials',{data:{}})).status(),404);
    assert.ok([401,403].includes((await page.request.post(ops+'/api/admin/trials',{data:{}})).status()));
    await sessions.enroll(page,db,account);
    await page.goto(ops+'/#admin');
    await page.getByRole('button',{name:'研究周报',exact:true}).click();
    await page.locator('[data-trial-panel] summary').click();
    const form=page.locator('[data-trial]');
    const submit=async(id,seconds)=>{
      await form.locator('[name=participant]').fill(String(id));
      await form.locator('[name=seconds]').fill(String(seconds));
      await form.locator('[name=outcome]').selectOption('finished');
      for(const k of ['identified','explained','delivered'])await form.locator('[name='+k+']').check();
      const sent=page.waitForResponse(r=>r.url().endsWith('/api/admin/trials'));
      await form.locator('button').click();
      const result=await sent;
      assert.equal(result.status(),200);
      await form.locator('output').filter({hasText:/已记录/}).waitFor();
      return (await result.json()).recorded;
    };
    assert.ok(await submit(1,300));
    assert.ok(!await submit(1,300));
    assert.ok(await submit(2,301));
    const table=page.locator('[data-weekly-trials]');
    assert.deepEqual(await table.locator('tbody tr td').allTextContents(),
       ['找出榜首并解释变化','A','1 / 2 · 50%','0','1','0','0']);
    console.log('PASS admin-only anonymous trials, duplicate submission, timeout and independent completion rate');
  }finally{
    if(browser)await browser.close();
    if(service.exitCode===null&&service.signalCode===null){service.kill();await once(service,'exit');}
    fs.rmSync(dir,{recursive:true,force:true});
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
