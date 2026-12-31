import {useEffect,useRef,useState} from 'react'
import {api, effective, type Attachment,type Boot,type Dict,type FileKind,type FileScope,type Notify,type UploadOptions} from './core'

export type PendingFile={key:string,name:string,size:number,kind:FileKind,progress:number,
  file?:File,ready?:Attachment,error?:string}
type Draft={text:string,files:PendingFile[],scope:FileScope}
const empty=():Draft=>({text:'',files:[],scope:'all'})
const staged=(f:Attachment):PendingFile=>({key:f.id,name:f.name,size:f.size,kind:f.kind,ready:f,progress:100})
export const fileUrl=(f:Attachment)=>'/api/files/'+encodeURIComponent(f.id)
export const fileSize=(n:number)=>n>=1048576?(n/1048576).toFixed(1)+' MiB':n>=1024?Math.ceil(n/1024)+' KiB':n+' B'
export const acceptFiles=(o:UploadOptions)=>[...o.text_extensions,...o.image_extensions,...o.office_extensions,'pdf'].map(e=>'.'+e).join(',')

function fileKind(name:string,o:UploadOptions):FileKind|undefined{
  const ext=name.split('.').at(-1)!.toLowerCase()
  if(ext==='pdf')return 'pdf'
  if(o.image_extensions.includes(ext))return 'image'
  if(o.office_extensions.includes(ext))return 'office'
  if(o.text_extensions.includes(ext)||['readme','license','makefile'].includes(name.toLowerCase()))return 'text'
}

function sizeError(files:PendingFile[],o:UploadOptions){
  if(files.length>o.count)return '每次最多附加 '+o.count+' 个文件。'
  if(files.some(f=>!f.size))return '不能附加空文件。'
  if(files.some(f=>f.size>o.file))return '单个文件不能超过 '+fileSize(o.file)+'。'
  const text=files.filter(f=>f.kind==='text')
  if(text.some(f=>f.size>o.text))return '单个文本文件不能超过 '+fileSize(o.text)+'。'
  if(text.reduce((n,f)=>n+f.size,0)>o.text_total)return '文本文件合计不能超过 '+fileSize(o.text_total)+'。'
  if(files.reduce((n,f)=>n+f.size,0)>o.total)return '本轮附件合计不能超过 '+fileSize(o.total)+'。'
  return ''
}

export function fileRoutes(b:Boot,files:{kind:FileKind,name:string}[],scope:FileScope){
  const {config:c,uploads}=b
  const targets=c.nodes.filter(n=>scope==='all'||!n.depends?.length).map(n=>{
    const role=effective(c,n), provider=c.providers[role.provider], protocol=provider.kind||'openai'
    const issue=files.find(f=>!uploads.protocols[protocol]?.includes(f.kind))
    return {id:n.id,label:provider.label||role.provider,url:provider.url,model:role.model,protocol,issue}
  }).filter(n=>n.protocol!=='demo')
  const incompatible=targets.find(n=>n.issue)
  const problem=!files.length?'':b.warning?'请先修复配置，确认接收附件的模型。':incompatible?
    incompatible.id+'（'+incompatible.model+'）无法接收「'+incompatible.issue!.name+'」。请切换连接、调整范围或移除文件。':''
  return {targets,problem}
}

// Persist only draft text and local metadata for this tab. Never cache File objects or data URLs.
function readDrafts(key:string,boot:Boot):Dict<Draft>{
  try{
    const raw=JSON.parse(sessionStorage.getItem(key)||'{}')
    const saved:Dict<Draft>={}
    for(const id of ['new',...boot.chats.map(c=>c.id)]){
      const item=raw[id]
      if(!item||typeof item.text!=='string'||!Array.isArray(item.files))continue
      const files=item.files.map((f:PendingFile)=>f.ready?staged(f.ready):{...f,progress:0,error:'上传中断，请移除后重新选择。'})
      saved[id]={text:item.text,scope:item.scope==='roots'?'roots':'all',files}
    }
    return saved
  }catch{return {}}
}

export function useDrafts(boot:Boot,id:string,notify:Notify,seed?:{files:Attachment[],scope:FileScope}){
  const {uploads:opts}=boot
  const cache=seed?'':'star-chat-drafts:'+boot.user.id
  const [all,set]=useState<Dict<Draft>>(()=>seed?{[id]:{text:'',scope:seed.scope,files:seed.files.map(staged)}}:readDrafts(cache,boot))
  const drafts=useRef(all)
  const jobs=useRef(new Map<string,XMLHttpRequest>())
  const warned=useRef(false)
  const draft=all[id]||empty()
  function update(key:string,fn:(v:Draft)=>Draft){
    const next=fn(drafts.current[key]||empty())
    const values={...drafts.current}
    if(!next.text&&!next.files.length)delete values[key]
    else values[key]=next
    drafts.current=values
    set(values)
  }
  useEffect(()=>{
    if(!cache)return
    try{
      if(Object.keys(all).length)sessionStorage.setItem(cache,JSON.stringify(all,(k,v)=>k==='file'?undefined:v))
      else sessionStorage.removeItem(cache)
    }catch{
      if(!warned.current){warned.current=true;notify('浏览器暂时无法保存草稿，刷新前请先备份输入。')}
    }
  },[all,cache,notify])
  useEffect(()=>()=>{jobs.current.forEach(x=>x.abort())},[])
  useEffect(()=>{
    const ids=drafts.current[id]?.files.flatMap(f=>f.ready?[f.ready.id]:[])||[]
    if(!ids.length||!cache)return
    let active=true
    api<Attachment[]>('/files/check',{ids}).then(files=>{
      if(!active)return
      const saved=new Map(files.map(f=>[f.id,f]))
      update(id,d=>({...d,files:d.files.map(f=>{
        if(!f.ready||!ids.includes(f.ready.id))return f
        const found=saved.get(f.ready.id)
        return found?{...staged(found),key:f.key}:{...f,ready:undefined,error:'附件已过期或被删除，请移除后重新选择。'}
      })}))
    }).catch(()=>{if(active)notify('暂时无法检查本地附件，已保留草稿')})
    return ()=>{active=false}
  },[cache,id,notify])
  function transfer(key:string,f:PendingFile){
    if(!f.file)return
    const xhr=new XMLHttpRequest()
    jobs.current.set(f.key,xhr)
    const change=(patch:Partial<PendingFile>)=>update(key,d=>({...d,files:d.files.map(a=>a.key===f.key?{...a,...patch}:a)}))
    change({progress:0,error:''})
    xhr.open('POST','/api/files?name='+encodeURIComponent(f.name))
    xhr.setRequestHeader('Content-Type','application/octet-stream')
    xhr.setRequestHeader('X-Star-Chat','1')
    xhr.setRequestHeader('X-Star-Owner',boot.user.id)
    xhr.responseType='json'
    xhr.timeout=60000
    xhr.upload.onprogress=e=>{if(e.lengthComputable)change({progress:Math.min(99,Math.round(100*e.loaded/e.total))})}
    xhr.onload=()=>{
      if(xhr.status===200&&xhr.response?.id)change({progress:100,ready:xhr.response,file:undefined})
      else change({error:typeof xhr.response?.detail==='string'?xhr.response.detail:'上传失败，请重试。'})
    }
    xhr.onerror=xhr.ontimeout=()=>change({error:'未连接到本地服务，请重试。'})
    xhr.onloadend=()=>jobs.current.delete(f.key)
    xhr.send(f.file)
  }
  function add(files:File[]){
    if(!files.length)return
    const list=[...(drafts.current[id]?.files||[])]
    const incoming:PendingFile[]=[]
    for(const file of files){
      const kind=fileKind(file.name,opts)
      if(!kind){notify('不支持「'+file.name+'」，请选文本、代码、图片、PDF 或 Office 文档。');return}
      let name=file.name
      if(kind==='image'&&/^image\.(png|jpe?g|webp)$/i.test(name)){
        let n=1
        while(list.some(f=>f.name===name))name=file.name.replace('.', '-'+(++n)+'.')
      }else if(list.some(f=>f.name===file.name&&f.size===file.size)){
        notify('已添加同名同大小的文件，请先移除或改名。');return
      }
      const item={key:crypto.randomUUID(),name,size:file.size,kind,file,progress:0}
      list.push(item);incoming.push(item)
    }
    const issue=sizeError(list,opts)
    if(issue){notify(issue);return}
    update(id,d=>({...d,files:list}))
    for(const f of incoming)transfer(id,f)
  }
  function reuse(files:Attachment[],scope:FileScope='all'){
    const current=drafts.current[id]||empty()
    const list=[...current.files,...files.filter(f=>!current.files.some(a=>a.ready?.id===f.id)).map(staged)]
    if(list.length===current.files.length){notify('附件已在输入框中');return false}
    const issue=sizeError(list,opts)
    if(issue){notify(issue);return false}
    update(id,d=>({...d,files:list,scope:d.files.length?d.scope:scope}))
    notify('已添加到输入框，发送前可调整接收范围')
    return true
  }
  function remove(key:string,f:PendingFile){
    jobs.current.get(f.key)?.abort()
    update(key,d=>({...d,files:d.files.filter(v=>v.key!==f.key)}))
    if(f.ready)void api(fileUrl(f.ready).slice(4),undefined,'DELETE').catch(()=>notify('已移除，未发送的暂存文件会自动过期'))
  }
  function discard(key:string){
    for(const f of drafts.current[key]?.files||[])remove(key,f)
    update(key,empty)
  }
  function sent(){
    // Clear the submitted snapshot only. Edits made while a request was in
    // flight or while looking at another chat belong to a different draft.
    const submitted=new Set(draft.files.map(f=>f.key))
    update(id,d=>({text:d.text===draft.text?'':d.text,files:d.files.filter(f=>!submitted.has(f.key)),scope:d.scope}))
  }
  return {...draft,add,reuse,discard,sent,remove:(f:PendingFile)=>remove(id,f),retry:(f:PendingFile)=>transfer(id,f),
    edit:(text:string)=>update(id,d=>({...d,text})),changeScope:(scope:FileScope)=>update(id,d=>({...d,scope}))}
}
export type DraftControls=ReturnType<typeof useDrafts>
