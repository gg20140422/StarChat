import {useEffect, useMemo, useState} from 'react'
import {ArrowRight, CheckCheck, CircleCheck, CopyCheck, LoaderCircle, RefreshCw, RotateCw} from 'lucide-react'
import {allModels, api, effective, msg, usable, type Boot, type NodeAction, type Result, type Trace, type Turn} from './core'
import {ErrorLine, Modal, SaveButton} from './ui'
import {Markdown} from './Markdown'

export type ReplaySelection={chat:string,turn:Turn,node:string,kind:'adopt'|'rerun'}
type Plan={
  run:{node:string,provider:string,model:string,reason:'selected'|'unfinished'|'downstream',max_requests:number}[],
  reuse:string[],requests:number,max_requests:number,tag:string,file_targets?:string[]
}
const reasons={selected:'选中',unfinished:'未完成',downstream:'下游'}

export function NodeActions({t,n,act}:{t:Trace,n:Result,act?:NodeAction}){
  if(!act)return null
  return <div className="nodeActions">
    <button className="textBtn" onClick={()=>act(t,n.node,'rerun')}><RotateCw size={14}/>重跑节点</button>
    {usable(n)&&<button className="textBtn" onClick={()=>act(t,n.node,'adopt')}><CheckCheck size={15}/>采纳回答</button>}
  </div>
}

function PlanView({plan,trace,boot}:{plan:Plan,trace:Trace,boot:Boot}){
  return <div className="runPlan" aria-live="polite">
    <div className="checkStats">
      <div><b>{plan.run.length}</b><small>重跑节点</small></div>
      <div><b>{plan.reuse.length}</b><small>复用结果</small></div>
      <div><b>{plan.requests}</b><small>预计模型请求</small></div>
    </div>
    <div className="runList" tabIndex={0} aria-label="将重跑的节点">
      {plan.run.map(r=><div className="planRow" key={r.node}>
        <span className={'why '+r.reason}>{reasons[r.reason]}</span>
        <b>{r.node}</b><ArrowRight size={13}/><span title={r.provider}>{boot.config.providers[r.provider]?.label||r.provider} / {r.model}</span>
      </div>)}
    </div>
    {!!plan.reuse.length&&<details className="reuseList">
      <summary>查看复用的 {plan.reuse.length} 个结果</summary>
      {plan.reuse.map(id=><div className="planRow" key={id}>
        <CopyCheck size={15}/><b>{id}</b><span>{trace.nodes[id].provider} / {trace.nodes[id].model}</span>
      </div>)}
    </details>}
    {plan.file_targets&&<div className="nodeAttachmentNote">{plan.file_targets.length?'原件会再次发送给 '+plan.file_targets.join('、'):'本次重跑不发送原件'}</div>}
    <p className="muted">{plan.requests?<>计入重试最多 {plan.max_requests} 次请求。原问题、上下文和相关节点回答可能发送给以上模型服务。</>:
      '本次重跑仅使用离线演示，不会调用真实模型。'}</p>
  </div>
}

export default function Replay({selection,boot,close,created}:{
  selection:ReplaySelection,boot:Boot,close:()=>void,created:(id:string)=>void
}){
  const {turn,chat,kind}=selection
  const adopt=kind==='adopt'
  const t=turn.trace
  const nodes=Object.values(t.nodes)
  const [node,choose]=useState(selection.node)
  const [override,changeModel]=useState('')
  const [instruction,edit]=useState('')
  const [refresh,reload]=useState(0)
  const [state,set]=useState<{key:string,plan?:Plan,error?:string}>()
  const [busy,loading]=useState(false)
  const [error,fail]=useState('')
  const models=useMemo(()=>allModels(boot.config),[boot.config])
  const current=boot.config.nodes.find(n=>n.id===node)
  const original=current&&effective(boot.config,current)
  const selected=models.find(m=>JSON.stringify([m.p,m.m])===override)
  const provider=selected?.p||'',model=selected?.m||''
  const url='/chats/'+chat+'/turns/'+turn.id+'/'+kind
  const key=JSON.stringify([url,node,provider,model,boot.revision,refresh])
  const plan=state?.key===key?state.plan:undefined
  const problem=state?.key===key?state.error:undefined
  useEffect(()=>{
    if(adopt)return
    let active=true
    fail('')
    api<Plan>(url+'/preview',{node,provider,model})
      .then(plan=>{if(active)set({key,plan})}).catch(e=>{if(active)set({key,error:msg(e)})})
    return ()=>{active=false}
  },[key,adopt,node,provider,model,url])
  async function commit(){
    if(busy||(!adopt&&!plan))return
    loading(true);fail('')
    try{
      const body=adopt?{node}:{node,model,provider,instruction:node?instruction:'',tag:plan!.tag}
      const result=await api<{chat:string}>(url,body)
      created(result.chat)
    }catch(e){fail(msg(e));loading(false)}
  }
  const result=t.nodes[node]
  const title=adopt?'采纳节点回答':'局部重跑'
  return <Modal title={title} icon={adopt?<CheckCheck/>:<RotateCw/>} width={620} styleName="replay"
    close={()=>{if(!busy)close()}} footer={<>
      {!!(problem||error)&&!adopt&&<button className="textBtn" disabled={busy} onClick={()=>reload(v=>v+1)}><RefreshCw size={14}/>刷新预览</button>}
      <span className="spacer"/><button className="outline" disabled={busy} onClick={close}>取消</button>
      <SaveButton text={adopt?'创建分支并采纳':node?'创建分支并重跑':'创建分支并续跑'} onClick={commit}
        disabled={adopt?!usable(result):!plan||!!error} busy={busy}/>
    </>}>
    <div className="form">
      <div className="replayQuestion">{turn.question}</div>
      {!!t.attachments?.length&&<small>随分支保留 · {t.attachments.map(f=>f.name).join('、')}</small>}
      {adopt?<>
        <div className="adoptLabel"><CircleCheck size={16}/><b>{node}</b><span>{result.provider} / {result.model}</span></div>
        <div className="adoptText"><Markdown text={result.answer}/></div>
        <p className="muted">新分支会用这份回答作为本轮回复，保留此前的记录。原对话和后续消息保持不变。采纳不会调用模型。</p>
      </>:<>
        <p className="muted">新分支沿用原问题。选中节点、未完成节点及其下游按当前架构执行，其余结果直接复用。原对话保持不变。</p>
        <div className={'runFields '+(node?'grid2':'')}>
          <label>重跑范围<select value={node} disabled={busy} onChange={e=>{choose(e.target.value);changeModel('');edit('')}}>
            {nodes.some(n=>!usable(n))&&<option value="">续跑所有未完成节点</option>}
            {nodes.map(n=><option key={n.node} value={n.node}>{n.stage||n.role} · {n.node}</option>)}
          </select></label>
          {node&&<label>本次节点模型<select value={selected?override:''} disabled={busy} onChange={e=>changeModel(e.target.value)}>
            <option value="">{original?'当前配置 · '+original.model:'当前配置'}</option>
            {models.filter(m=>m.p!==original?.provider||m.m!==original?.model).map(m=>
              <option key={JSON.stringify([m.p,m.m])} value={JSON.stringify([m.p,m.m])}>{m.label} / {m.m}</option>)}
          </select></label>}
        </div>
        {node&&<label>一次性补充要求（可选）<textarea rows={2} maxLength={6000} disabled={busy} value={instruction}
          placeholder="例如，单独列出时间和预算风险。只发给选中的节点。" onChange={e=>edit(e.target.value)}/></label>}
        {plan?<PlanView plan={plan} trace={t} boot={boot}/>:problem?<ErrorLine error={problem}/>:
          <span className="muted"><LoaderCircle size={15} className="spin"/> 正在计算重跑范围…</span>}
      </>}
      <ErrorLine error={error}/>
    </div>
  </Modal>
}
