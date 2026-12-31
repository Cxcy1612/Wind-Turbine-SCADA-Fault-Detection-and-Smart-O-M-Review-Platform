// 生产包、本机隔离服务和真实 SCADA。禁止拦截替换 API。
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
 p.setDefaultTimeout(30000)
 const hit=name=>p.getByRole('button',{name,exact:true}).click()
 const res=term=>p.waitForResponse(r=>r.url().endsWith('/'+term)).then(r=>r.json())
 async function shot(id){
    await p.waitForTimeout(400)
    await p.mouse.move(0,0)
    await p.evaluate(()=>scrollTo(0,0))
    await p.screenshot({path:path.join(out,key+'-'+id+'.png'),fullPage:true})
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'overflow')
 }
 try{
    await p.goto(url)
    await hit('相似历史检索')
    await p.locator('.brush').waitFor()
    const search=async()=>{
      const done=res('result')
      await hit('检索历史')
      const data=await done
      await p.locator('#m4-Q').waitFor()
      return data
    }
    const a=await search()
    assert.equal(a.matches.length,5)
    assert.equal(a.scope.channels,'both')
    assert.deepEqual(a.following,[])
    await p.locator('#m4-W3').click()
    await hit('标准化形态')
    await p.getByText('· 每段独立标准化').first().waitFor()
    await hit('原始尺度')
    await p.locator('#m4-W1').click()
    let why
    for(const q of ['历史上出现过类似走势吗？','有哪些不同？','为什么相似？']){
      const next=res('ask')
      await hit(q); why=await next
      assert.ok(why.refs.includes('W1'))
      assert.equal(why.following.length,0)
    }
    await hit('D1')
    await p.locator('summary').click()
    await shot('overlay')
    const after=res('ask')
    await hit('查看历史后续一小时')
    const f=await after
    await p.locator('#m4-F1').waitFor()
    assert.equal(f.following.length,5)
    assert.deepEqual(f.actions.map(v=>v.tool),['search_similar_windows','get_window_followup'])
    await shot('follow')
    const dl=p.waitForEvent('download')
    await hit('导出 CSV')
    const download=await dl
    const dest=path.join(out,key+'-export.csv')
    await download.saveAs(dest)
    assert.equal(fs.readFileSync(dest,'utf8').trim().split('\n').length,247)
    const saved=res('result')
    await p.reload()
    assert.equal((await saved).frozen,a.frozen)
    await p.locator('#m4-F1').waitFor()
    await p.getByLabel('圈选长度').selectOption('24')
    await p.getByLabel('匹配信号').selectOption('power')
    const box=await p.locator('.brush').boundingBox()
    await p.mouse.move(box.x+.75*box.width,box.y+28);await p.mouse.down()
    await p.mouse.move(box.x+.48*box.width,box.y+28,{steps:8});await p.mouse.up()
    const changed=await search()
    assert.equal(changed.scope.hours,24)
    assert.equal(changed.scope.channels,'power')
    assert.ok(changed.scope.t<a.scope.t)
    assert.equal(changed.following.length,0)
    await shot('shape')
    assert.deepEqual(issues,[])
    proof[key]={width,height,first:a,why,follow:f,second:changed.scope,issues,sse:calls.filter(c=>c.endsWith('/events')).length}
    console.log(key,'pass',proof[key].sse)
 }catch(e){
    console.error(issues,(await p.locator('body').innerText()).slice(0,600))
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
