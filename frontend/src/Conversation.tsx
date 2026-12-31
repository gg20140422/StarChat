import {useEffect,useRef,useState,type KeyboardEvent} from 'react'
import {ArrowUp,ArrowDown,Square,Paperclip,ChevronDown,Workflow,GitBranch,Activity,Scale,Lightbulb,CodeXml,PenLine,Box,FolderOpen,LoaderCircle,Columns3,RotateCw,Play,GitFork,ChartNoAxesColumn,FileSearch} from 'lucide-react'
import {demoMode,effective,elapsed,names,usable,tokenStats,type Attachment,type FileScope,type Boot,type Detail,type Trace,type Turn,type Dialog,type NodeAction} from './core'
import {acceptFiles,fileRoutes,useDrafts,type DraftControls} from './drafts'
import {DropZone,FileLibrary,FileTray,SavedFiles} from './Files'
import {CopyButton,ErrorLine,Mark,Modal,SaveButton,Sky} from './ui'
import {Markdown} from './Markdown'

const starters=[
  {icon:Lightbulb,name:'头脑风暴',text:'请从三个不同的角度，帮我为下面的主题构思创意：'},
  {icon:PenLine,name:'润色文案',text:'请帮我润色下面的文案，保留原意，语言自然简洁：\n'},
  {icon:CodeXml,name:'编写代码',text:'请用 Python 编写代码，说明实现思路并提供测试用例。我的需求是：'},
  {icon:Scale,name:'对比分析',text:'请比较以下方案的优势、局限和适用场景，用表格呈现并给出建议：\n'}
]

type Props={
  boot:Boot,chat?:Detail,live?:Trace,busy:boolean,open:(v:Dialog)=>void,
  send:(text:string,files:Attachment[],scope:FileScope,branchFrom?:number)=>Promise<boolean>,stop:()=>void,onTrace:(t:Trace)=>void,error:string,
  models:()=>void, draft:DraftControls,clearError:()=>void,compare:(t:Trace)=>void,act:NodeAction
}
function CompareButton({t,compare}:{t?:Trace,compare:Props['compare']}){
  if(!t?.nodes||Object.keys(t.nodes).length<2)return null
  return <button className="trace" onClick={()=>compare(t)}><Columns3 size={13}/>对比节点</button>
}
function RunNote({t}:{t:Trace}){
  const action=t.action
  if(!action)return null
  const count=Object.values(t.nodes).filter(n=>n.reused).length
  const label=action.kind==='adopt'?'已采纳 '+action.node+' · 未调用模型':
    (action.kind==='retry'?'续跑未完成节点':'重跑 '+action.node)+' · 复用 '+count+' 个结果'
  return <div className="runNote"><GitFork size={14}/>{action.instruction?
    <details><summary>{label} · 查看补充要求</summary><div>{action.instruction}</div></details>:label}</div>
}
function TokenUsage({t}:{t:Trace}){
  const [show,set]=useState(false)
  const stats=tokenStats(t)
  if(!stats)return null
  return <><button className="trace usageBtn" title="查看本轮用量" onClick={()=>set(true)}>
    <ChartNoAxesColumn size={14}/>{stats.total.toLocaleString()} tokens</button>
    {show&&<Modal title="本轮用量" icon={<ChartNoAxesColumn/>} close={()=>set(false)} width={540}>
      <div className="form">
        <div className="checkStats"><div><b>{stats.input.toLocaleString()}</b><small>输入</small></div>
          <div><b>{stats.output.toLocaleString()}</b><small>输出</small></div>
          <div><b>{stats.total.toLocaleString()}</b><small>合计 tokens</small></div></div>
        <div className="usageTable"><div><b>节点</b><b>输入</b><b>输出</b></div>
          {Object.values(t.nodes).map(n=><div key={n.node}><span>{n.node}<small>{n.model}</small></span>
            <span>{n.usage?.input_tokens?.toLocaleString()??'–'}</span><span>{n.reused?'复用':n.usage?.output_tokens?.toLocaleString()??'–'}</span></div>)}
        </div>
        <p className="muted">{stats.count} / {stats.nodes} 个新完成的节点报告了用量。只合计成功请求的输入和输出，不包含失败尝试或复用结果。实际费用请以服务商账单为准。</p>
      </div>
    </Modal>}</>
}
function Response({t,trace,again,disabled,compare,act,reuse}:{t:Turn,trace:()=>void,again:()=>void,disabled:boolean,compare:Props['compare'],act:NodeAction,reuse:(files:Attachment[],scope?:FileScope)=>void}){
  const nodes=Object.values(t.trace.nodes||{})
  const unfinished=nodes.some(n=>!usable(n))
  return <article>
    <SavedFiles t={t.trace} reuse={reuse}/>
    <div className="question"><div>{t.question}</div></div>
    <div className="response"><div className="aiLabel"><Mark size={26}/><b>Star Chat</b>
      {t.trace?.nodes&&<button className="trace" onClick={trace}><Activity size={13}/>{names[t.trace.preset]} · {elapsed(t.trace.started_at,t.trace.finished_at)}</button>}
      <CompareButton t={t.trace} compare={compare}/><TokenUsage t={t.trace}/></div>
      <RunNote t={t.trace}/>
      {t.answer?<Markdown text={t.answer}/>:<div className={t.status==='error'?'error':'muted'}>{t.trace.error||'已停止'}</div>}
      <div className="actions">{t.answer&&<CopyButton text={t.answer}/>}
        <button className="icon" title="在新对话中重新生成" onClick={again} disabled={disabled}><GitBranch size={15}/></button>
        {!!nodes.length&&<button className="replayLink" onClick={()=>act(t.trace,unfinished?'':t.trace.outputs[0],'rerun')} disabled={disabled}>
          {unfinished?<><Play size={14}/>续跑未完成</>:<><RotateCw size={14}/>重跑节点</>}
        </button>}
      </div>
    </div>
  </article>
}

type Branch={id:number,question:string,files:Attachment[],scope:FileScope}
function EditBranch({branch,close,boot,busy,waiting,send,error,clearError}:{branch:Branch,close:()=>void,boot:Boot,busy:boolean,
  waiting:boolean,send:Props['send'],error:string,clearError:()=>void}){
  const [question,edit]=useState(branch.question)
  const [issue,fail]=useState('')
  const upload=useRef<HTMLInputElement>(null)
  const d=useDrafts(boot,'branch',fail,branch)
  const blocked=d.files.some(f=>!f.ready)||fileRoutes(boot,d.files,d.scope).problem
  const cancel=()=>{if(!busy){d.discard('branch');clearError();close()}}
  function add(list:FileList){
    if(!list.length||busy)return
    fail('');clearError();d.add(Array.from(list))
  }
  return <Modal title="在新对话中重新生成" icon={<GitBranch/>} width={590} close={cancel}
    footer={<><button className="outline" disabled={busy} onClick={cancel}>取消</button>
      <SaveButton text="创建分支并发送" busy={busy} disabled={!!blocked||(!question.trim()&&!d.files.length)||waiting} onClick={async()=>{
        if(await send(question,d.files.map(f=>f.ready!),d.scope,branch.id))close()
      }}/></>}>
    <div className="form" onDragOver={e=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault()}}
      onDrop={e=>{if(e.dataTransfer.files.length){e.preventDefault();add(e.dataTransfer.files)}}}>
      <p className="muted">新对话只保留这条问题之前的记录。可以改写问题、增减附件，再按当前架构「{names[boot.config.workflow.preset]}」生成。原对话不会改变。</p>
      <label>分支问题<textarea rows={5} maxLength={250000} value={question} readOnly={busy}
        onChange={e=>{clearError();edit(e.target.value)}} onPaste={e=>{if(e.clipboardData.files.length){e.preventDefault();add(e.clipboardData.files)}}}/></label>
      <div className="branchUpload"><b>{d.files.length?'随分支发送的附件':'分支附件'}</b>
        <input type="file" hidden multiple ref={upload} accept={acceptFiles(boot.uploads)} onChange={e=>{add(e.target.files!);e.target.value=''}}/>
        <button className="textBtn" disabled={busy||d.files.length>=boot.uploads.count} onClick={()=>upload.current?.click()}><Paperclip size={15}/>添加文件</button></div>
      <FileTray boot={boot} d={d} disabled={busy}/>
      <ErrorLine error={error||issue}/>
    </div>
  </Modal>
}

export default function Conversation({boot,open,chat,live,busy,send,stop,onTrace,error,models,draft:d,clearError,compare,act}:Props){
  const c=boot.config
  const demo=demoMode(c)
  const w=c.workflow
  const waiting=!!chat?.running||!!live||busy
  const welcome=!chat?.turns.length&&!waiting
  const {text:draft,files,scope}=d
  const [drag,dragging]=useState(false)
  const [library,browse]=useState(false)
  const [branch,fork]=useState<Branch>()
  const [down,goDown]=useState(false)
  const bottom=useRef(true)
  const scroll=useRef<HTMLDivElement>(null)
  const input=useRef<HTMLTextAreaElement>(null)
  const upload=useRef<HTMLInputElement>(null)
  const current=Array.from(new Set(c.nodes.map(n=>effective(c,n).model)))
  useEffect(()=>{
    bottom.current=true;goDown(false);fork(undefined);dragging(false);browse(false)
    if(window.innerWidth>800)input.current?.focus()
  },[chat?.id])
  useEffect(()=>{
    const el=input.current
    if(el){el.style.height='0px';el.style.height=Math.min(184,el.scrollHeight)+'px'}
  },[draft,welcome])
  useEffect(()=>{
    if(scroll.current&&bottom.current)scroll.current.scrollTop=scroll.current.scrollHeight
  },[live,chat,busy,files.length,draft])
  useEffect(()=>{
    const shortcut=(e:globalThis.KeyboardEvent)=>{
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='u'&&!e.altKey&&!busy&&!document.querySelector('dialog[open]')){
        e.preventDefault();upload.current?.click()
      }
    }
    const reset=()=>dragging(false)
    const prevent=(e:DragEvent)=>{if(e.dataTransfer?.types.includes('Files'))e.preventDefault()}
    window.addEventListener('keydown',shortcut)
    window.addEventListener('dragover',prevent)
    window.addEventListener('drop',prevent)
    window.addEventListener('drop',reset)
    window.addEventListener('dragend',reset)
    window.addEventListener('blur',reset)
    return ()=>{
      window.removeEventListener('keydown',shortcut);window.removeEventListener('dragover',prevent)
      window.removeEventListener('drop',prevent);window.removeEventListener('drop',reset)
      window.removeEventListener('dragend',reset);window.removeEventListener('blur',reset)
    }
  },[busy])
  function edit(s:string){if(error)clearError();d.edit(s)}
  function add(list:FileList){
    if(!list.length||busy)return
    clearError();d.add(Array.from(list));input.current?.focus()
  }
  const blocked=files.some(f=>!f.ready)||!!(files.length&&fileRoutes(boot,files,scope).problem)
  const canSend=!blocked&&!!(draft.trim()||files.length)
  async function submit(){
    if(waiting||!canSend)return
    bottom.current=true
    await send(draft.trim(),files.map(f=>f.ready!),scope)
    if(window.innerWidth>800)input.current?.focus()
  }
  function key(e:KeyboardEvent<HTMLTextAreaElement>){
    if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing&&e.keyCode!==229){
      e.preventDefault();submit()
    }
  }
  const outputs=live?.outputs?.map(id=>{
    const answer=live.nodes[id]?.answer
    return answer&&live.outputs.length>1?'## '+id+'\n\n'+answer:answer
  }).filter(Boolean).join('\n\n')
  const pending=live&&Object.values(live.nodes||{}).filter(n=>n.status==='running').length
  const prompt=w.preset==='n1'?(w.width??3)+' 个节点独立回答，1 个节点汇总观点':boot.presets[w.preset]?.split('：').at(-1)
  const composer=<div className="composerWrap">
    {!branch&&<ErrorLine error={error}/>}
    {down&&!welcome&&<button className="scrollDown" title="回到底部" onClick={()=>{bottom.current=true;scroll.current?.scrollTo({top:scroll.current.scrollHeight,behavior:'smooth'})}}><ArrowDown size={15}/></button>}
    <div className="composer">
      <FileTray boot={boot} d={d} disabled={busy}/>
      <textarea ref={input} rows={1} maxLength={250000} readOnly={busy} value={draft} onChange={e=>edit(e.target.value)} onKeyDown={key} aria-label="输入问题"
        onPaste={e=>{if(e.clipboardData.files.length){e.preventDefault();add(e.clipboardData.files)}}}
        placeholder={files.length?'想了解文件中的什么？留空发送将自动概括重点…':waiting?'生成中，可以提前输入下一条消息…':'输入问题，拖入文件或粘贴截图…'}/>
      <div className="tools">
        <input type="file" multiple hidden ref={upload} accept={acceptFiles(boot.uploads)} onChange={e=>{add(e.target.files!);e.target.value=''}}/>
        <button className="uploadButton" aria-label="上传文件" title="上传文件 (Ctrl+U) · 最多 6 个，合计 16 MiB" disabled={busy||files.length>=boot.uploads.count} onClick={()=>upload.current?.click()}>
          <Paperclip size={17}/><span>{files.length?files.length+' / '+boot.uploads.count:'上传文件'}</span></button>
        <button className="icon libraryButton" aria-label="历史附件" title="历史附件" disabled={busy||files.length>=boot.uploads.count}
          onClick={()=>{clearError();browse(true)}}><FolderOpen size={17}/></button>
        <span className="divider"/>
        <button className="selector purple" title="切换架构" onClick={()=>open('presets')}><Workflow size={16}/><span>{names[w.preset]}</span><ChevronDown size={13}/></button>
        <button className="selector" title="统一选择模型" onClick={models}><Box size={16}/><span>{current.length===1?current[0]:current.length+' 个模型'}</span><ChevronDown size={13}/></button>
        <span className="spacer"/>
        {!waiting&&<small className="enterHint">{draft.length>2000?draft.length.toLocaleString()+' / 250,000':'Shift + Enter 换行'}</small>}
        {waiting?<button className="send stop" aria-label="停止生成" disabled={busy} onClick={stop}><Square fill="currentColor" size={15}/></button>:
          <button aria-label="发送" title="发送 (Enter)" disabled={!canSend} className="send" onClick={submit}><ArrowUp size={21} strokeWidth={2.3}/></button>}
      </div>
    </div>
  </div>
  return <main className={'conversation '+(welcome?'welcome ':'')+(files.length?'hasFiles':'')}
    onDragOver={e=>{if(e.dataTransfer.types.includes('Files')&&!busy){e.preventDefault();dragging(true);e.dataTransfer.dropEffect='copy'}}}
    onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node|null))dragging(false)}}
    onDrop={e=>{if(e.dataTransfer.files.length){e.preventDefault();dragging(false);add(e.dataTransfer.files)}}}>
    {drag&&<DropZone boot={boot}/>}
    {welcome?<div className="welcomeInner">
      <Sky/><h1>今天，想一起探索什么？</h1><p className="subtitle">{prompt}</p>
      {composer}
      <div className="starters">{(files.length?[
        {icon:FileSearch,name:'提炼重点',text:'请提炼附件的主要观点，标明依据和有待确认的内容。'},
        {icon:Scale,name:'交叉对比',text:'请对照各份资料，列出一致之处、分歧和缺失的信息。'},
        {icon:PenLine,name:'整理待办',text:'请从资料中提取具体行动项、负责人和时间，未说明的地方请标注。'}
      ]:starters).map(({name,icon:Icon,text})=>
        <button key={name} onClick={()=>{edit((draft.trim()?draft+'\n':'')+text);input.current?.focus()}}><Icon size={16}/>{name}</button>)}</div>
    </div>:<>
      <div className="timeline" ref={scroll} onScroll={e=>{
        const el=e.currentTarget
        bottom.current=el.scrollHeight-el.scrollTop-el.clientHeight<80;goDown(!bottom.current)
      }}>
        <div className="messages">
          {chat?.turns.map(t=><Response key={t.id} t={t} disabled={waiting} trace={()=>onTrace(t.trace)}
            again={()=>{clearError();fork({id:t.id,question:t.question,files:t.trace.attachments||[],scope:t.trace.file_scope||'all'})}}
            reuse={(files,scope)=>{clearError();d.reuse(files,scope);input.current?.focus()}} compare={compare} act={act}/>)}
          {waiting&&<article><SavedFiles t={live}/>{live?.question&&<div className="question"><div>{live.question}</div></div>}
            <div className="response"><div className="aiLabel"><Mark size={26}/><b>Star Chat</b>
              <span className="live"><LoaderCircle className="spin" size={14}/>{pending?pending+' 个节点生成中':'正在准备'}</span>
              <CompareButton t={live} compare={compare}/></div>
              {live&&<RunNote t={live}/>}
              {outputs&&<Markdown text={outputs}/>}
            </div></article>}
        </div>
      </div>
      {composer}
    </>}
    <div className="note">{demo?<><span className="tinyDot"/>演示模式 · 仅模拟回答<button onClick={()=>open('connections')}>连接模型</button></>:
      <>AI 生成的内容可能有误，请核实重要信息。</>}</div>
    {branch&&<EditBranch {...{branch,boot,busy,waiting,send,error,clearError}} close={()=>fork(undefined)}/>}
    {library&&<FileLibrary boot={boot} d={d} close={()=>{browse(false);input.current?.focus()}}/>}
  </main>
}

