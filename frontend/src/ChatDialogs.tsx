import {useState,useEffect,useRef} from 'react'
import {BrainCircuit, Check, FileUp, GitFork, MessageSquare, Search, Trash2, X, PencilLine, Download, Boxes} from 'lucide-react'
import {allModels,api,applyModel,date,exportFile,msg,names,nodeStatus,preset,type Boot,type Chat,type Detail,type NodeAction,type Save,type Trace,elapsed} from './core'
import {NodeActions} from './Replay'
import {CopyButton,ErrorLine,Glyph,Modal,SaveButton,Status} from './ui'
import {Markdown} from './Markdown'

type Close={close:()=>void}
export function SearchChats({close,choose,boot}:Close & {choose:(cid:string)=>void,boot:Boot}){
  const [q,change]=useState('')
  const [list,set]=useState(boot.chats)
  const [error,fail]=useState('')
  const file=useRef<HTMLInputElement>(null)
  useEffect(()=>{
    let live=true
    const timer=setTimeout(async()=>{
      try{const rows=await api('/chats?q='+encodeURIComponent(q));if(live)set(rows)}
      catch(e){fail(msg(e))}
    },150)
    return ()=>{clearTimeout(timer);live=false}
  },[q])
  return <Modal title="搜索对话" icon={<Search/>} close={close} width={550}
    footer={<><button className="textBtn" onClick={()=>file.current?.click()}><FileUp size={15}/>导入旧版会话 JSON</button>
      <input type="file" ref={file} hidden accept=".json" onChange={async e=>{
        const f=e.target.files?.[0];if(!f)return
        try{choose((await api('/import',JSON.parse(await f.text()))).chat)}
        catch(e){fail(msg(e))}
      }}/></>}>
    <div className="form"><input autoFocus value={q} placeholder="搜索标题、消息内容或附件名" onChange={e=>change(e.target.value)}/>
      <ErrorLine error={error}/>
      {list.length?<div className="searchList">{list.map(c=>
        <button className="row" key={c.id} onClick={()=>choose(c.id)}><MessageSquare size={16}/><span>{c.title}</span><small>{date(c.updated)}</small></button>)}</div>:
        <p className="muted">没有找到对话。</p>}
    </div>
  </Modal>
}

export function EditChat({close,target,remove,update}:Close & {target:Chat,remove:boolean,update:(title:string)=>Promise<void>}){
  const [title,set]=useState(target.title)
  const [error,fail]=useState('')
  const [busy,loading]=useState(false)
  async function commit(){loading(true);try{await update(title);close()}catch(e){fail(msg(e))}finally{loading(false)}}
  return <Modal title={remove?'删除对话':'重命名'} icon={remove?<Trash2/>:<PencilLine/>} close={close} width={405}
    footer={<><button className="outline" onClick={close}>取消</button>
      <SaveButton busy={busy} disabled={!title.trim()} text={remove?'确认删除':'保存'} onClick={commit}/></>}>
    <div className="form">{remove?<p>将删除「{title}」的全部消息、记忆、执行记录及不再被其他对话使用的附件，此操作不可撤销。</p>:
      <input autoFocus maxLength={80} value={title} onChange={e=>set(e.target.value)}
        onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing&&title.trim())commit()}}/>}
      <ErrorLine error={error}/></div>
  </Modal>
}

export function Memory({close,chat,refresh}:Close & {chat:Detail,refresh:()=>void}){
  const [busy,loading]=useState(false)
  const [error,fail]=useState('')
  return <Modal title="工作记忆" icon={<BrainCircuit/>} close={close}
    footer={<SaveButton busy={busy} text="压缩旧对话" onClick={async()=>{
      loading(true);try{await api('/chats/'+chat.id+'/compact',{});refresh()}catch(e){fail(msg(e))}finally{loading(false)}
    }}/>}>
    <div className="form"><p className="muted">已压缩 {chat.compressed} 轮。压缩会调用 memory 角色整理早期对话，保留完整历史记录。</p>
      {chat.memory?<Markdown text={chat.memory}/>:'还没有工作记忆。'}<ErrorLine error={error}/></div>
  </Modal>
}

export function Inspect({close,t,id,act}:Close & {t:Trace,id:string,act?:NodeAction}){
  const [key,change]=useState(id)
  const node=t.nodes[key]
  return <Modal title="节点详情" icon={<GitFork/>} close={close} width={720}
    footer={<><NodeActions t={t} n={node} act={act}/><span className="spacer"/>
      <button className="outline" onClick={()=>exportFile('trace.json',t)}><Download size={15}/>导出轨迹</button>
      <CopyButton text={node.answer} label/></>}>
    <div className="form">
      <select value={key} onChange={e=>change(e.target.value)}>{Object.values(t.nodes).map(n=>
        <option key={n.node} value={n.node}>{n.stage} · {n.node}</option>)}</select>
      <div className="row"><b>{node.model}</b><Status value={nodeStatus(node)}/></div>
      <div className="muted">连接 {node.provider}　角色 {node.role}　尝试 {node.attempts} 次　{elapsed(node.started_at,node.finished_at)}
        <br/>上游 {node.depends.join('、')||'无'}</div>
      {!!t.attachments?.length&&<div className="nodeAttachmentNote">{node.reused?'复用历史结果，本轮没有发送附件':node.file_count?
        '本节点配置了 '+node.file_count+' 个原件 · '+t.attachments.map(f=>f.name).join('、'):'此节点不接收附件原件'}</div>}
      {node.usage?.total_tokens!==undefined&&<div className="tokensLine">输入 {node.usage.input_tokens?.toLocaleString()} · 输出 {node.usage.output_tokens?.toLocaleString()} · 共 {node.usage.total_tokens.toLocaleString()} tokens</div>}
      {t.action?.node===key&&t.action.instruction&&<div className="replayQuestion">本次补充要求 · {t.action.instruction}</div>}
      <ErrorLine error={node.error}/>
      {node.answer?<Markdown text={node.answer}/>:<span className="muted">暂无输出</span>}
    </div>
  </Modal>
}

export function Choose({close,boot,save,models,more}:Close & {boot:Boot,save:Save,models:boolean,more:()=>void}){
  const [error,fail]=useState('')
  const [busy,loading]=useState(false)
  const c=boot.config
  const [index,select]=useState(-1)
  const all=allModels(c)
  async function apply(k:string){
    loading(true)
    try{
      await save(models?applyModel(c,all[index].p,all[index].m):preset(c,k));close()
    }catch(e){fail(msg(e))}finally{loading(false)}
  }
  return <Modal title={models?'统一选择模型':'切换架构'} icon={models?<Boxes/>:<GitFork/>} close={close} width={models?530:670}
    footer={<><button className="textBtn" onClick={more}>{models?'管理模型连接':'打开架构工作室'}</button>
      {models&&<SaveButton text="应用到全部角色与节点" busy={busy} disabled={index<0} onClick={()=>apply('')}/>}</>}>
    <div className="form"><ErrorLine error={error}/>
      <p className="muted">{models?'统一选型将覆盖每个角色和节点的模型设置。需要混用模型时请到架构工作室配置。':'切换预设会重新生成节点。原架构和节点覆盖可在设置的配置版本中恢复。'}</p>
      {models?<div className="searchList">{all.map(({p,m,label},i)=><button className={'row '+(index===i?'active':'')} key={i} onClick={()=>select(i)}>
        <Glyph index={i}/><span>{m}</span><small>{label}</small>{index===i&&<Check size={14}/>}</button>)}</div>:
        <div className="presets">{Object.entries(names).map(([k,label],i)=>
          <button key={k} className={c.workflow.preset===k?'active':''} disabled={busy} onClick={()=>apply(k)}>
            <Glyph index={i}/><span><b>{label}</b><small>{boot.presets[k].split('：').at(-1)}</small></span></button>)}</div>}
    </div>
  </Modal>
}

