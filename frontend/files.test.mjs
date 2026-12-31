/* End-to-end file flow with a loopback Responses server. No model account required. */
import {chromium} from 'playwright-core'
import {spawn,spawnSync} from 'node:child_process'
import {mkdtemp,readFile,mkdir} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import {join} from 'node:path'
import {createServer} from 'node:net'
import {createServer as httpServer} from 'node:http'
import {strict as assert} from 'node:assert'

const root=fileURLToPath(new URL('../',import.meta.url))
await mkdir(join(root,'.qa'),{recursive:true})
const data=await mkdtemp(join(root,'.qa','files-'))
const port=await new Promise(resolve=>{
  const s=createServer().listen(0,'127.0.0.1',()=>{const port=s.address().port;s.close(()=>resolve(port))})
})
const url='http://127.0.0.1:'+port
const child=spawn(process.env.STAR_CHAT_EXE||process.env.PYTHON||'python',
  [...(process.env.STAR_CHAT_EXE?[]:['-m','star_chat']),'--web','--port',String(port),'--data-dir',data],
  {cwd:root,windowsHide:true,stdio:['ignore','ignore','inherit'],env:{...process.env,PYTHONUTF8:'1'}})
const errors=[]
const received=[]
const short='1 月至 3 月，次日留存率从 37% 提升到 54%。'
const long='### 一季度留存复盘\n\n'+short+'3 月增幅最大，较 2 月提高 **10 个百分点**。\n\n| 月份 | 次日留存 | 环比变化 |\n| --- | ---: | ---: |\n| 1 月 | 37% | — |\n| 2 月 | 44% | +7 个百分点 |\n| 3 月 | 54% | +10 个百分点 |\n\n建议在下一轮实验中，按用户来源分别跟踪留存，检验引导流程的效果。'
let slow=false
let reject=false
const mock=httpServer(async(req,res)=>{
  if(req.headers.authorization!=='Bearer mock-local'){res.writeHead(401).end();return}
  if(req.url==='/v1/models'){
    res.writeHead(200,{'content-type':'application/json'}).end(JSON.stringify({data:[{id:'demo-vision'},{id:'demo-vision-pro'}]}))
    return
  }
  if(req.url!=='/v1/responses'){res.writeHead(404).end();return}
  const chunks=[]
  for await(const chunk of req)chunks.push(chunk)
  const payload=JSON.parse(Buffer.concat(chunks))
  received.push(payload)
  const content=payload.input.at(-1).content
  if(reject){reject=false;res.writeHead(400).end('mock error');return}
  const text=payload.instructions?.includes('架构设计助手')?'{"workflow":{"preset":"direct"}}':
    !payload.instructions?'OK':JSON.stringify(content).includes('代码演示')?'~~~python\nprint("'+('a'.repeat(145))+'")\n~~~':
    Array.isArray(content)?short:long
  const response={status:'completed',output:[{type:'reasoning',summary:[]},
    {type:'message',role:'assistant',content:[{type:'output_text',text}]}],usage:{input_tokens:326,output_tokens:81,total_tokens:407}}
  if(!payload.stream){res.writeHead(200,{'content-type':'application/json'}).end(JSON.stringify(response));return}
  res.writeHead(200,{'content-type':'text/event-stream'})
  const send=(type,body)=>res.write('event: '+type+'\ndata: '+JSON.stringify({type,...body})+'\n\n')
  send('response.created',{})
  send('response.output_text.delta',{delta:text.slice(0,5)})
  await new Promise(resolve=>setTimeout(resolve,slow?1600:150))
  if(res.destroyed)return
  send('response.output_text.delta',{delta:text.slice(5)})
  send('response.output_text.done',{text})
  send('response.completed',{response})
  res.end()
})
await new Promise(resolve=>mock.listen(0,'127.0.0.1',resolve))
const base='http://127.0.0.1:'+mock.address().port+'/v1/responses'
let browser,page
const snap=async name=>{
  await page.waitForTimeout(220)
  await page.screenshot({path:join(data,name+'.png'),animations:'disabled'})
}
const button=name=>page.getByRole('button',{name,exact:true}).first()
const click=async name=>button(name).click()
const title=name=>page.getByTitle(name,{exact:true}).first().click()
const input=()=>page.getByLabel('输入问题')
const chooser=()=>page.locator('.composer input[type=file]')
const ready=count=>page.waitForFunction(n=>document.querySelectorAll('.fileTray button.fileFace').length===n,count)
const textFile={name:'一季度复盘.md',mimeType:'text/markdown',buffer:Buffer.from('# 本季度目标\n\n将新用户次日留存率提高到 50%。\n\n- 2 月更新引导流程\n- 3 月细分新用户来源\n')}
const pdf={name:'实验记录.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-1.7\n%local-test\n%%EOF')}
const question='对照复盘记录和图表，哪一个月的次日留存提升最大？'
const send=async()=>{
  const outgoing=page.waitForResponse(r=>r.url()===url+'/api/run')
  await click('发送')
  const res=await outgoing
  assert.equal(res.status(),200,await res.text())
  await button('发送').waitFor({timeout:12000})
  return (await res.json()).chat
}
async function noOverflow(selectors){
  for(const selector of selectors){
    assert.ok(await page.locator(selector).evaluateAll(a=>a.length>0&&a.every(el=>el.scrollWidth<=el.clientWidth+1)),
      selector+' overflows at '+page.viewportSize().width)
  }
}
async function pasteChart(){
  return await page.evaluate(async()=>{
    const canvas=document.createElement('canvas');canvas.width=790;canvas.height=385
    const c=canvas.getContext('2d')
    c.fillStyle='#f7f8ff';c.fillRect(0,0,790,385);c.fillStyle='#332c58';c.font='bold 22px Microsoft YaHei'
    c.fillText('一季度 · 新用户次日留存率',42,52)
    for(const [i,y] of [37,44,54].entries()){
      const x=105+225*i
      c.fillStyle=['#bfb2f9','#8d75e8','#6749d6'][i];c.beginPath();c.roundRect(x,318-y*4,123,y*4,9);c.fill()
      c.fillStyle='#463a7a';c.fillText(y+'%',x+38,301-y*4);c.font='17px Microsoft YaHei';c.fillText((i+1)+' 月',x+47,349)
      c.font='bold 22px Microsoft YaHei'
    }
    const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'))
    const dt=new DataTransfer()
    dt.items.add(new File([blob],'月度留存.png',{type:'image/png'}))
    document.querySelector('.composer textarea').dispatchEvent(new ClipboardEvent('paste',{bubbles:true,cancelable:true,clipboardData:dt}))
    return canvas.toDataURL('image/png')
  })
}
async function dragFile(name,drop,target='main'){
  await page.evaluate(({name,drop,target})=>{
    const dt=new DataTransfer();dt.items.add(new File(['# drag and drop'],name,{type:'text/markdown'}))
    const el=document.querySelector(target)
    el.dispatchEvent(new DragEvent(drop?'drop':'dragover',{dataTransfer:dt,bubbles:true,cancelable:true}))
  },{name,drop,target})
}
try{
  for(let i=0;i<120;i++){
    if(await fetch(url+'/api/bootstrap').then(r=>r.ok).catch(()=>false))break
    await new Promise(resolve=>setTimeout(resolve,250))
  }
  browser=await chromium.launch({channel:process.env.BROWSER||'chrome',headless:true})
  page=await browser.newPage({viewport:{width:1440,height:900}})
  page.setDefaultTimeout(8000)
  page.on('pageerror',e=>errors.push(e))
  await page.goto(url)
  await input().fill(question)
  await dragFile('拖入的资料.md',false)
  await page.locator('.dropOverlay').waitFor()
  await snap('drag')
  await dragFile('拖入的资料.md',true)
  await ready(1)
  await page.getByText('不向模型发送原件',{exact:true}).waitFor()
  await title('移除附件 拖入的资料.md')
  await ready(0)
  await chooser().setInputFiles({name:'too-big.md',mimeType:'text/plain',buffer:Buffer.alloc(524289,65)})
  await page.locator('.toast').filter({hasText:'512 KiB'}).waitFor()
  assert.equal(await page.locator('.fileTray').count(),0)
  await chooser().setInputFiles({name:'invalid.pdf',mimeType:'application/pdf',buffer:Buffer.from('bad file')})
  await page.locator('.fileTray .error').filter({hasText:'PDF 文件头'}).waitFor()
  assert.ok(await button('发送').isDisabled())
  await title('移除附件 invalid.pdf')
  assert.equal(await input().inputValue(),question)
  assert.equal(received.length,0)
  console.log('OK drag and drop, offline preview and type/size rejection')
  await click('模型连接');await click('添加连接')
  await page.getByLabel('接口协议').selectOption('responses')
  await page.getByLabel('API 基础地址').fill(base)
  await page.getByLabel(/允许使用明文/).check()
  await page.locator('.connections input[type=password]').fill('mock-local')
  assert.equal(await page.locator('.endpointPreview code').innerText(),base)
  await click('获取模型');await page.getByText(/已获取 2 个模型/).waitFor()
  await click('测试连接');await page.getByText(/模型响应正常/).waitFor()
  assert.equal(received.length,1)
  assert.equal(received[0].input[0].content,'Reply OK.')
  await snap('responses')
  await page.setViewportSize({width:390,height:844})
  await noOverflow(['.connections .modalBody','.connections .form','.connections .modalFoot'])
  await snap('responses-mobile')
  await page.setViewportSize({width:1440,height:900})
  await click('保存并应用到全部节点')
  await page.locator('.selector').filter({hasText:'demo-vision'}).waitFor()
  await click('架构工作室')
  const editor=page.locator('dialog.studio')
  await editor.getByLabel('定位并编辑节点').selectOption('answer_2')
  await editor.getByLabel('推理强度').selectOption('low')
  await editor.getByLabel('输出上限').fill('2400')
  await snap('response-options')
  await click('保存并应用');await editor.waitFor({state:'hidden'})
  await page.route('**/api/files?*',route=>route.abort('failed'),{times:1})
  const fileChooser=page.waitForEvent('filechooser')
  await page.keyboard.press('Control+u')
  await (await fileChooser).setFiles([textFile])
  await page.locator('.fileTray .error').filter({hasText:'请重试'}).waitFor()
  await title('重试上传 一季度复盘.md')
  await ready(1)
  const chart=await pasteChart();await ready(2)
  await chooser().setInputFiles([pdf]);await ready(3)
  await click('仅首层')
  await page.waitForTimeout(160)
  await page.reload();await ready(3)
  assert.equal(await input().inputValue(),question)
  assert.equal(await button('仅首层').getAttribute('aria-pressed'),'true')
  assert.equal(received.length,1)
  await snap('attachments')
  await title('查看附件接收范围')
  assert.equal(await page.locator('.recipientList>div').count(),3)
  await snap('recipients');await click('知道了')
  await title('查看附件 一季度复盘.md')
  assert.equal(await page.locator('.filePreview pre').textContent(),textFile.buffer.toString())
  const downloading=page.waitForEvent('download')
  await page.getByText('下载原件').click()
  const download=await downloading
  assert.equal(download.suggestedFilename(),textFile.name)
  assert.deepEqual(await readFile(await download.path()),textFile.buffer)
  await page.keyboard.press('Escape')
  await title('查看附件 月度留存.png')
  await page.waitForFunction(()=>document.querySelector('.filePreview img')?.naturalWidth===790)
  await snap('image-preview')
  await click('原始尺寸')
  assert.equal(await page.locator('.imageCanvas img').evaluate(img=>img.clientWidth),790)
  await click('适应窗口')
  await noOverflow(['.imageCanvas'])
  await page.keyboard.press('ArrowRight')
  await page.locator('.fileHeading b').filter({hasText:'实验记录.pdf'}).waitFor()
  assert.equal(await page.locator('.filePreview a').getAttribute('download'),pdf.name)
  assert.ok(await button('下一个附件').isDisabled())
  await click('上一个附件')
  await page.getByText(/790 × 385/).waitFor()
  await page.setViewportSize({width:320,height:700})
  await noOverflow(['.filePreview .modalHead','.filePreview .modalBody','.imageCanvas','.filePreview .modalFoot'])
  await page.locator('.imageCanvas img').click()
  await page.locator('.imageCanvas.original').waitFor()
  await noOverflow(['.filePreview .modalBody'])
  await click('上一个附件')
  await page.locator('.filePreview pre').waitFor()
  assert.equal(await page.locator('.filePreview pre').textContent(),textFile.buffer.toString())
  await dragFile('预览窗口忽略拖入.md',true,'.filePreview pre')
  await page.keyboard.press('Escape');await ready(3)
  console.log('OK multi-file preview, download target, original image dimensions and 320px fit')
  for(const width of [320,390,690,1024,1440]){
    await page.setViewportSize({width,height:width<700?844:900})
    await page.waitForTimeout(240)
    await noOverflow(['body','.center','.composer','.tools','.fileRouting','.welcome'])
    if(width===390)await snap('attachments-mobile')
  }
  console.log('OK Responses URL, discovery, connection, upload retry, paste, multi-file draft, previews and download')
  await page.route('**/api/run',route=>route.fulfill({status:409,json:{detail:'请核对新的连接设置'}}),{times:1})
  await click('发送')
  await page.locator('.composerWrap>.error').waitFor()
  await ready(3)
  assert.equal(await input().inputValue(),question)
  const original=await send()
  assert.equal(received.length,5)
  const tuned=received.filter(call=>call.max_output_tokens===2400)
  assert.equal(tuned.length,1)
  assert.equal(tuned[0].reasoning.effort,'low')
  for(const call of received.slice(1)){
    assert.ok(call.instructions&&!call.messages&&call.store===false&&call.stream===true)
    assert.equal(call.input.length,1)
    assert.equal(call.input[0].role,'user')
    assert.ok(!JSON.stringify(call).includes('mock-local'))
  }
  for(const req of received.slice(1,4)){
    const blocks=req.input[0].content
    assert.deepEqual(blocks.map(b=>b.type),['input_text','input_image','input_file'])
    assert.equal(blocks[1].image_url,chart)
    assert.equal(blocks[2].file_data,'data:application/pdf;base64,'+pdf.buffer.toString('base64'))
    assert.ok(blocks[0].text.includes('2 月更新引导流程'))
  }
  assert.ok(!JSON.stringify(received.at(-1)).includes('data:'))
  const saved=await fetch(url+'/api/chats/'+original).then(r=>r.json())
  assert.equal(saved.turns[0].answer,long)
  assert.equal(saved.turns[0].question,question)
  assert.equal(saved.turns[0].trace.attachments.length,3)
  assert.doesNotMatch(JSON.stringify(saved),/2 月更新引导流程|base64/)
  await page.locator('.usageBtn').waitFor();await snap('files-answer')
  await title('查看本轮用量')
  assert.deepEqual(await page.locator('.checkStats b').allTextContents(),['1,304','324','1,628'])
  await snap('usage');await page.keyboard.press('Escape')
  await page.setViewportSize({width:390,height:844});await snap('files-answer-mobile')
  await noOverflow(['.messages','.savedFiles','.composer','.tools'])
  await page.setViewportSize({width:1440,height:900})
  await title('查看附件 一季度复盘.md');await click('下一个附件')
  await page.locator('.filePreview .primary').click();await ready(1)
  await page.locator('.composer').getByTitle('查看附件 月度留存.png').waitFor()
  await title('移除附件 月度留存.png')
  await click('再次附加全部');await ready(3)
  await input().fill('对话里保留的草稿')
  await page.locator('.new').click();await ready(0)
  assert.equal(await input().inputValue(),'')
  await click('历史附件')
  await page.locator('.libraryRow').first().waitFor()
  assert.equal(await page.locator('.libraryRow').count(),3)
  await page.getByLabel('选择附件 一季度复盘.md').check()
  await snap('file-library')
  await page.getByPlaceholder('按文件名搜索').fill('月度留存')
  await page.getByLabel('选择附件 月度留存.png').check()
  assert.equal(await page.locator('.libraryRow').count(),1)
  await click('附加所选 (2)');await ready(2)
  assert.equal(await button('仅首层').getAttribute('aria-pressed'),'true')
  await title('移除附件 月度留存.png');await title('移除附件 一季度复盘.md')
  assert.equal(received.length,5)
  await page.keyboard.press('Control+k');await page.getByPlaceholder('搜索标题、消息内容或附件名').fill('月度留存.png')
  await page.waitForTimeout(350);await page.locator('dialog .searchList button').first().click()
  await ready(3);assert.equal(await input().inputValue(),'对话里保留的草稿')
  for(const f of ['一季度复盘.md','实验记录.pdf','月度留存.png'])await title('移除附件 '+f)
  await input().fill('下一条问题');await send()
  for(const call of received.slice(-4)){
    assert.equal(call.input.length,3)
    assert.ok(!JSON.stringify(call).includes('base64'))
    assert.ok(!JSON.stringify(call).includes('2 月更新引导流程'))
  }
  await input().fill('原对话中尚未发出的内容')
  await title('在新对话中重新生成')
  await dragFile('仅附在分支.md',false,'dialog textarea')
  await dragFile('仅附在分支.md',true,'dialog textarea')
  await page.locator('dialog').getByTitle('查看附件 仅附在分支.md').waitFor()
  assert.equal(await page.locator('.composer .fileCard').count(),0,'Branch drop changed the main draft')
  await page.keyboard.press('Escape')
  await page.locator('dialog').waitFor({state:'hidden'})
  assert.equal(await input().inputValue(),'原对话中尚未发出的内容')
  await ready(0)
  console.log('OK branch drops stay in the branch and cancellation preserves the original draft')
  await title('在新对话中重新生成');await title('移除附件 实验记录.pdf')
  await page.locator('dialog input[type=file]').setInputFiles({name:'勘误.txt',mimeType:'text/plain',buffer:Buffer.from('新补充的资料')})
  await ready(3)
  await snap('edit-files')
  await click('创建分支并发送')
  await page.locator('.title').filter({hasText:'分支 ·'}).waitFor();await button('发送').waitFor()
  assert.equal(received.at(-4).input[0].content.length,2)
  assert.match(received.at(-4).input[0].content[0].text,/新补充的资料/)
  await click('分支对照')
  await page.locator('.branchFileList .removed').filter({hasText:'实验记录.pdf'}).waitFor()
  await page.locator('.branchFileList .added').filter({hasText:'勘误.txt'}).waitFor()
  await snap('branch-files');await page.keyboard.press('Escape')
  await click('重跑节点')
  await page.locator('.runPlan .nodeAttachmentNote').filter({hasText:'不发送原件'}).waitFor()
  await page.getByLabel('重跑范围').selectOption('answer_2')
  await page.locator('.runPlan .nodeAttachmentNote').filter({hasText:'answer_2'}).waitFor()
  await click('创建分支并重跑')
  await page.locator('.title').filter({hasText:'重跑 ·'}).waitFor();await button('发送').waitFor()
  assert.equal(received.at(-2).input[0].content[1].image_url,chart)
  assert.equal(await page.locator('.usageBtn').first().innerText(),'814 tokens')
  console.log('OK file routing, usage, no follow-up leakage, filename search, edited branch and selective retry')
  await page.locator('.new').click();await click('模型连接')
  await page.getByLabel('流式',{exact:true}).uncheck()
  await click('保存连接');await page.locator('.connections').waitFor({state:'hidden'})
  await chooser().setInputFiles([textFile,pdf]);await ready(2)
  await send()
  assert.equal(received.at(-1).stream,false)
  assert.equal(typeof received.at(-1).input[0].content,'object')
  await input().fill('代码演示');await send()
  const code=page.locator('.md .code').last()
  await code.getByTitle('自动换行').click()
  await code.locator('pre.wrapped').waitFor()
  assert.ok(await code.locator('pre').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  const sourceFile=page.waitForEvent('download')
  await code.getByTitle('下载代码').click()
  const source=await sourceFile
  assert.equal(source.suggestedFilename(),'StarChat-code.py')
  assert.equal(await readFile(await source.path(),'utf8'),'print("'+'a'.repeat(145)+'")')
  console.log('OK code wrapping and original source download')
  await page.locator('.new').click();await click('模型连接')
  await page.getByLabel('流式',{exact:true}).check();await click('保存连接')
  await page.locator('.connections').waitFor({state:'hidden'})
  await chooser().setInputFiles([textFile]);await ready(1)
  slow=true
  await input().fill('中途停止');await click('发送')
  await page.locator('.nodeList .running').first().waitFor();await click('停止生成');await button('发送').waitFor()
  await page.locator('.savedFiles .fileCard').waitFor();slow=false
  await click('再次附加');await ready(1);reject=true
  await input().fill('模拟服务异常');await send()
  await page.locator('article').last().locator('.error').filter({hasText:'HTTP 400'}).waitFor()
  await page.locator('article').last().getByRole('button',{name:'再次附加'}).click();await ready(1)
  await title('移除附件 一季度复盘.md')
  await page.locator('.new').click();await input().fill('保留文字')
  await chooser().setInputFiles([textFile]);await ready(1)
  const check=await page.evaluate(()=>JSON.parse(sessionStorage.getItem('star-chat-drafts:guest')).new.files[0].ready.id)
  await fetch(url+'/api/files/'+check,{method:'DELETE',headers:{'X-Star-Chat':'1'}})
  await page.reload();await page.locator('.fileTray .error').filter({hasText:'已过期'}).waitFor()
  assert.equal(await input().inputValue(),'保留文字')
  assert.ok(await button('发送').isDisabled())
  await title('移除附件 一季度复盘.md')
  assert.ok(await button('发送').isEnabled())
  await click('模型连接')
  await click('测试连接');await page.getByText(/模型响应正常/).waitFor()
  await page.getByLabel('模型 ID',{exact:true}).fill('manual-vision')
  assert.equal(await page.locator('.connections .success').count(),0,'Test status was for the previous model')
  await click('本地演示');await click('OpenAI Responses')
  assert.equal(await page.getByLabel('模型 ID',{exact:true}).inputValue(),'manual-vision')
  await click('本地演示');await click('保存连接')
  await page.locator('.connections').waitFor({state:'hidden'})
  await click('模型连接')
  assert.equal(await page.getByLabel('模型 ID',{exact:true}).inputValue(),'manual-vision')
  await page.keyboard.press('Escape')
  assert.equal(await page.locator('.selector').filter({hasText:'demo-vision'}).count(),1)
  console.log('OK model changes invalidate test status, persist across connection switches and leave active nodes alone')
  assert.deepEqual(errors,[])
  console.log('OK nonstream, file-only prompt, cancellation, failed call and file recovery')
}catch(e){
  if(page){await snap('failure');console.error((await page.locator('body').innerText()).slice(-1600))}
  console.error(errors);throw e
}finally{
  console.log('Screenshots:',data)
  if(browser)await browser.close()
  mock.close()
  if(process.platform==='win32'&&process.env.STAR_CHAT_EXE&&child.exitCode===null&&child.pid){
    spawnSync('taskkill.exe',['/PID',String(child.pid),'/T','/F'],{windowsHide:true})
  }else child.kill()
}
