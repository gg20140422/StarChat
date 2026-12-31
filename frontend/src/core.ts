export type Dict<T> = Record<string,T>
export type Provider = {
  kind?: 'demo'|'openai'|'responses'|'anthropic'|'ollama', label?: string, models?: string[],
  url?: string, key_env?: string, allow_http?: boolean, stream?: boolean,
  retries?: number, timeout?: number, concurrency?: number
}
export type Role = {
  provider: string, model: string, system: string, prompt: string,
  skills?: string[], params?: Dict<unknown>
  response_options?: {effort?:string,max_output_tokens?:number}
}
export type Step = Partial<Role> & {
  id: string, role: string, stage?: string, depends?: string[], own_from?: string, round?: number
}
export type Workflow = {
  preset: string, width?: number, layers?: number, rounds?: number, reviewers?: number,
  node_overrides?: Dict<Partial<Step>>, chain_roles?: string[]
}
export type Config = {
  workflow: Workflow, nodes: Step[], outputs: string[], providers: Dict<Provider>, roles: Dict<Role>,
  runtime: Dict<any>, memory_role?: string, positions?: Dict<{x:number,y:number}>
}
export type Secrets = Dict<{key:string,remember:boolean}>
export type Workspace = {
  config: Config, keys: Dict<string>, versions: string[], warning: string, path: string,
  revision: string, skills: string[], remember: boolean
}
export type User = {name:string,id:string}
export type Origin = {parent:string,parent_turn:number,position:number,kind:'edit'|'rerun'|'retry'|'adopt',node:string}
export type Chat = {id:string,title:string,updated:number,pinned:number,running:boolean,origin?:Origin}
export type FileKind='text'|'image'|'pdf'|'office'
export type Attachment={id:string,name:string,kind:FileKind,mime:string,size:number}
export type FileScope='all'|'roots'
export type UploadOptions={count:number,file:number,total:number,text:number,text_total:number,
  text_extensions:string[],image_extensions:string[],office_extensions:string[],protocols:Dict<FileKind[]>}
export type Boot = Workspace & {presets:Dict<string>,user:User,chats:Chat[],version:string,history_tag:string,uploads:UploadOptions}
export type Usage={input_tokens?:number,output_tokens?:number,total_tokens?:number}
export type Result = {
  node:string,status:string, answer:string, error?:string,attempts:number,
  started_at?:number,finished_at?:number,provider:string,model:string,
  stage?:string,depends:string[],role:string,reused?:boolean,file_count?:number,usage?:Usage
}
export type Trace = {
  nodes:Dict<Result>, question:string, preset:string, outputs:string[], error?:string,
  attachments?:Attachment[],file_scope?:FileScope,
  started_at:number,finished_at?:number,action?:{kind:'adopt'|'rerun'|'retry',node:string,instruction?:string}
}
export type NodeAction = (t:Trace,node:string,kind:'adopt'|'rerun')=>void
export type Turn = {id:number, question:string,answer:string,status:string,trace:Trace,created:number}
export type Detail = Chat & {turns:Turn[],memory:string,compressed:number}
export type Save = (config:Config, secrets?:Secrets, revision?:string)=>Promise<void>
export type Dialog = ''|'studio'|'connections'|'settings'|'account'|'search'|'history'|'rename'|'delete'|'memory'|'trace'|'compare'|'presets'|'branches'
export type Notify = (text:string)=>void

export function tokenStats(t?:Trace){
  const nodes=Object.values(t?.nodes||{}).filter(n=>!n.reused&&n.status==='ok')
  const used=nodes.filter(n=>n.usage?.total_tokens!==undefined)
  if(!used.length)return
  return {input:used.reduce((s,n)=>s+(n.usage?.input_tokens??0),0),
    output:used.reduce((s,n)=>s+(n.usage?.output_tokens??0),0),
    total:used.reduce((s,n)=>s+n.usage!.total_tokens!,0),count:used.length,nodes:nodes.length}
}

let expectedOwner=''
export function bindAccount(owner:string){expectedOwner=owner}

export async function api<T=any>(path:string, data?:unknown, method?:string):Promise<T> {
  const r=await fetch('/api'+path, {
    method:method||(data===undefined?'GET':'POST'),
    headers:{'Content-Type':'application/json','X-Star-Chat':'1',
      ...((data!==undefined||method)&&expectedOwner?{'X-Star-Owner':expectedOwner}:{})},
    body: data===undefined?undefined:JSON.stringify(data)
  })
  if(!r.ok) {
    const e=await r.json().catch(()=>null)
    throw new Error(typeof e?.detail==='string'?e.detail:'请求失败，请检查输入和本地服务 ('+r.status+')')
  }
  return await r.json()
}
export const names:Dict<string>={
  n1:'N-1 集成',direct:'单模型',layers:'多层集成',team:'多轮团队',plan:'拆解协作',
  tree:'树状汇总',refine:'迭代优化',debate:'多轮辩论',review:'审稿流程',
  branches:'分支审查',chain:'串行工作流',custom:'自定义 DAG'
}
export const statusLabel:Dict<string>={waiting:'等待中', running:'生成中', retrying:'重试中', ok:'已完成',error:'失败',cancelled:'已停止',reused:'已复用'}
export const nodeStatus=(n:Result)=>n.reused&&n.status==='ok'?'reused':n.status
export const usable=(n:Result)=>n.status==='ok'&&!!n.answer?.trim()
export const roleLabels:Dict<string>={member:'回答者',reviewer:'审稿人',integrator:'整合者',reviser:'修订者',synthesizer:'总结者',debate_critic:'质询者',debate_replier:'回应者',memory:'记忆整理'}
export const clone=<T,>(obj:T):T=>structuredClone(obj)
export const preview=(config:Config)=>api<Config>('/preview',{config})
export const effective=(c:Config,n:Step)=>({...c.roles[n.role],...n})
export const demoMode=(c:Config)=>c.nodes.every(n=>c.providers[effective(c,n).provider]?.kind==='demo')
export const modelList=(c:Config,p:string)=>Array.from(new Set([...(c.providers[p].models||[]),
  ...Object.values(c.roles).filter(r=>r.provider===p).map(r=>r.model),
  ...c.nodes.filter(n=>effective(c,n).provider===p).map(n=>effective(c,n).model)
])).filter(Boolean)
export function allModels(c:Config){
  return Object.entries(c.providers).flatMap(([p,v])=>modelList(c,p).map(m=>({p,m,label:v.label||p})))
}
export function applyModel(c:Config,p:string,m:string){
  const out=clone(c)
  for(const role of Object.values(out.roles)) Object.assign(role,{provider:p,model:m})
  for(const n of [...out.nodes,...Object.values(out.workflow.node_overrides||{})]){
    delete n.model;delete n.provider
  }
  return out
}
export function preset(c:Config,key:string){
  const out=clone(c)
  if(key!==out.workflow.preset){
    out.workflow={...out.workflow,preset:key,node_overrides:{}}
    if(key!=='custom')delete out.positions
  }
  return out
}
export function setNode(c:Config,id:string,fields:Partial<Step>){
  let dest:Partial<Step>
  if(c.workflow.preset==='custom') dest=c.nodes.find(n=>n.id===id)!
  else{
    const ov=c.workflow.node_overrides??={}
    dest=ov[id]??={}
  }
  Object.assign(dest,fields)
  Object.assign(c.nodes.find(n=>n.id===id)!,fields)
}
export function stepTitle(n:Step,nodes:Step[]){
  const stage=n.stage||n.id
  const same=nodes.filter(x=>x.stage===n.stage)
  return same.length>1&&n.stage?stage+' '+(same.findIndex(x=>x.id===n.id)+1):stage
}
export function levels(nodes:Step[]){
  const map=new Map<string,number>()
  const groups:Step[][]=[]
  while(map.size<nodes.length){
    const ready=nodes.filter(n=>!map.has(n.id)&&(n.depends||[]).every(id=>map.has(id)))
    if(!ready.length)break
    ready.forEach(n=>map.set(n.id,groups.length))
    groups.push(ready)
  }
  return groups
}
export function traceSteps(t:Trace):Step[]{
  return Object.values(t.nodes).map(n=>({...n,id:n.node}))
}
export function exportFile(name:string,data:any){
  const a=document.createElement('a')
  const text=typeof data==='string'?data:JSON.stringify(data,null,2)
  a.href=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}))
  a.download=name
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
export function elapsed(start?:number,end?:number){
  if(!start)return ''
  return Math.max(0,(end??Date.now()/1000)-start).toFixed(1)+'s'
}
export const date=(time:number)=>new Date(time*1000).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})
export const msg=(e:any)=>e?.message||'操作失败，请检查本地服务'

