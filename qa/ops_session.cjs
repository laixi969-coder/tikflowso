// Real, origin-scoped login and enrollment for the isolated operations application.
const assert=require('node:assert/strict'),fs=require('node:fs');
const origin=db=>fs.readFileSync(db.replace(/\.[^.]+$/,'.ops-url'),'utf8');
async function sign(page,base,account){
  const r=await page.request.post(base+'/api/login',{data:account});
  assert.equal(r.status(),200,await r.text());
}
async function enroll(page,db,account,product){
  const ops=origin(db);
  await sign(page,ops,account);
  const r=await page.request.post(ops+'/api/admin/claim',{data:{code:fs.readFileSync(db.replace(/\.[^.]+$/,'.admin-setup.txt'),'utf8').trim()}});
  assert.equal(r.status(),200);
  const {enrollment}=await r.json();
  assert.equal((await page.request.get(ops+'/api/admin/settings')).status(),401);
  await sign(page,ops,{...account,factor:enrollment.recovery_codes[0]});
  if(product)await sign(page,product,{...account,factor:enrollment.recovery_codes[1]});
  return ops;
}
module.exports={origin,sign,enroll};
