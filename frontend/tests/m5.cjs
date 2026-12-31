// 使用本地 Edge 访问隔离的实际后端，不替换请求。
const {chromium}=require('playwright')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const [url,out]=process.argv.slice(2)
assert.equal(new URL(url).hostname,'127.0.0.1')
const proof={}
async function run(b,key,width,height){
 const p=await b.newPage({viewport:{width,height},locale:'zh-CN'})
 const issues=[],calls=[]
 p.on('pageerror',e=>issues.push(e.message))
 p.on('response',r=>{if(r.status()>=400||new URL(r.url()).origin!==new URL(url).origin)issues.push(r.url())})
 p.on('request',r=>calls.push(new URL(r.url()).pathname))
 p.setDefaultTimeout(70000)
 const hit=name=>p.getByRole('button',{name,exact:true}).click()
 const res=id=>p.waitForResponse(r=>r.url().endsWith('/'+id)).then(r=>r.json())
 async function shot(id){
   await p.mouse.move(0,0)
   await p.evaluate(()=>scrollTo(0,0))
   await p.waitForTimeout(600)
   await p.screenshot({path:path.join(out,key+'-'+id+'.png'),fullPage:true})
   assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'overflow')
 }
 const ask=async q=>{const a=res('ask');await hit(q);return (await a).answer}
 const download=async()=>{const d=p.waitForEvent('download');await hit('导出 CSV');assert.ok(fs.statSync(await (await d).path()).size>1000)}
 try{
  await p.goto(url)
  await hit('机组对标')
  await p.locator('input[type=datetime-local]').first().waitFor()
  const pr=res('result')
  await hit('开始对标')
  const r=await pr
  assert.ok(r.comparison.common.length)
  await p.locator('#answer').waitFor()
  const stability=await ask('哪台风机的功率波动更小？')
  assert.match(stability,/标准差/)
  await p.locator('summary').last().click()
  await shot('profiles')
  await hit(r.refs[1]+' ↗')
  await download()
  await p.reload()
  await p.locator('#answer').waitFor()
  await p.getByRole('link',{name:'虚拟传感器实验'}).click()
  await p.locator('.m5row strong').waitFor()
  const vr=res('result')
  await hit('运行遮挡实验')
  const v=await vr
  await p.locator('#answer').waitFor()
  const day=await ask('连续缺失24小时后估计误差是多少？')
  assert.ok(day.includes(v.files[0].experiments.day.metrics.multi.mae.toFixed(5)))
  await p.locator('.tool-detail summary').click()
  await shot('virtual')
  for(const m of ['随机散点','连续 1 小时','整段通道','连续 24 小时'])await hit(m)
  await download()
  await p.locator('select').last().selectOption('C-36')
  const gap=res('result')
  await hit('运行遮挡实验')
  const g=await gap
  assert.ok(g.files[0].gaps.some(x=>x.missing===144))
  const text=await ask('为什么某段数据无法估计？')
  assert.match(text,/无法估计/)
  await p.locator('details:not(.tool-detail) summary').first().click()
  await shot('gap')
  assert.deepEqual(issues,[])
  const sse=calls.filter(c=>c.endsWith('/events')).length
  proof[key]={width,height,common:r.comparison.common,stability,day,gap:text,sse,issues}
  console.log(key,sse)
 }catch(e){
   console.error(issues,(await p.locator('body').innerText()).slice(0,740))
   await p.screenshot({path:path.join(out,key+'-issue.png'),fullPage:true})
   throw e
 }finally{await p.close()}
}
;(async()=>{
 const b=await chromium.launch({channel:'msedge',headless:true})
 try{await run(b,'desktop',1440,990);await run(b,'mobile',390,844)
 fs.writeFileSync(path.join(out,'browser.json'),JSON.stringify(proof,null,2))}
 finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
