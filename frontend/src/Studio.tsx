import {useMemo,useState,useEffect,useRef} from 'react'
import {ReactFlow, Background, Controls, Handle, Position, getViewportForBounds, useReactFlow, useStore, type NodeProps} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {Bot,Check,ChevronLeft,ChevronRight,ClipboardCheck,Download,Eye,GitBranch,Plus,RefreshCw,SlidersHorizontal,Library,Trash2,Undo2,Upload,WandSparkles,X} from 'lucide-react'
import {api, names,stepTitle,levels,allModels,clone,effective,exportFile,modelList,msg,preset,preview,roleLabels,setNode,
  type Boot,type Config,type Dict,type Role,type Save,type Step} from './core'
import {CopyButton,ErrorLine,Glyph,Modal,SaveButton,Switch} from './ui'

function Block({data,selected}:NodeProps){
  return <div className={'block '+(selected?'selected ':'')+(data.out?'out':'')}>
    <Handle type="target" position={Position.Left}/>
    <Glyph final={!!data.out} index={data.i as number} size={30}/>
    <div><strong>{String(data.title)}</strong><small>{String(data.model)}</small></div>
    <Handle type="source" position={Position.Right}/>
  </div>
}
const nodeTypes={block:Block}
type Action=(data:Config,focus?:string)=>Promise<void>

// A dialog is initially hidden. Fit only after both React Flow and its nodes
// have real dimensions, then refit on layout changes without resetting user zoom on edits.
function FitCanvas({reset}:{reset:number}){
  const width=useStore(s=>s.width)
  const height=useStore(s=>s.height)
  const {viewportInitialized,getNodes,getNodesBounds,setViewport}=useReactFlow()
  useEffect(()=>{
    if(!viewportInitialized||!width||!height)return
    const frame=requestAnimationFrame(()=>{
      const bounds=getNodesBounds(getNodes())
      void setViewport(getViewportForBounds(bounds,width,height,.04,1.15,.2))
    })
    return ()=>cancelAnimationFrame(frame)
  },[width,height,viewportInitialized,getNodes,getNodesBounds,setViewport,reset])
  return null
}

function availableInputs(nodes:Step[],target:Step){
  // Adding a descendant as an input would form a cycle.
  const downstream=new Set([target.id])
  for(const layer of levels(nodes)){
    for(const n of layer)if(n.depends?.some(id=>downstream.has(id)))downstream.add(n.id)
  }
  return nodes.filter(n=>!downstream.has(n.id)&&!target.depends?.includes(n.id))
}

function ControlsForm({c,replace,boot}:{c:Config,replace:Action,boot:Boot}){
  const key=c.workflow.preset
  const fields=[
    ['width','并行成员数',['n1','layers','team','debate','plan','tree'],20,3],
    ['layers','总层数',['layers'],10,3],
    ['rounds','修订轮数',['team','debate','refine'],20,2],
    ['reviewers','审稿人数',['review','branches'],20,3]
  ] as const
  const [roles,edit]=useState(c.workflow.chain_roles?.join(', ')||'member, reviewer, synthesizer')
  return <>
    <label>架构预设<select value={key} onChange={e=>replace(preset(c,e.target.value),'')}>
      {Object.entries(names).map(([k,title])=><option value={k} key={k}>{title}</option>)}</select></label>
    <div className="muted">{boot.presets[key]?.split('：').at(-1)}</div>
    {fields.map(([k,title,list,max,initial])=>(list as readonly string[]).includes(key)&&
      <label key={k}>{title}<select value={c.workflow[k]??initial} onChange={e=>{
        const out=clone(c);out.workflow[k]=+e.target.value;delete out.positions;replace(out,'')
      }}>{Array.from({length:max},(_,i)=><option key={i} value={i+1}>{i+1}</option>)}</select></label>)}
    {key==='chain'&&<><label>按顺序输入角色 ID<textarea value={roles} onChange={e=>edit(e.target.value)}/></label>
      <button className="outline" onClick={()=>replace({...c,workflow:{...c.workflow,chain_roles:roles.split(/[,，]/).map(s=>s.trim())}})}>更新步骤</button></>}
    <div className="box"><b>角色默认值</b><p className="muted">修改角色会影响所有继承该角色的节点。</p>
      <div className="roleTags">{Object.keys(c.roles).map(k=>
        <button key={k} onClick={()=>replace(c,'role:'+k)} title={k}>{roleLabels[k]||k}</button>)}</div>
    </div>
    <div className="muted">点选节点来修改模型和提示词。在画布上拖动端口连线，或添加节点，即可转为自定义架构。</div>
  </>
}

type Rendered={messages:{role:string,content:string}[],provider:string,model:string,warning:string}
type Report={
  nodes:number, requests:number, max_requests:number,
  groups:{provider:string,model:string,nodes:number,requests:number,max_requests:number,demo:boolean}[],
  warnings:{node:string,message:string}[]
}

function CheckSummary({report,edit}:{report:Report,edit?:(id:string)=>void}){
  return <>
    <div className="checkStats">
      <div><b>{report.nodes}</b><small>运行节点</small></div>
      <div><b>{report.requests}</b><small>正常请求</small></div>
      <div><b>{report.max_requests}</b><small>含重试上限</small></div>
    </div>
    <p className="muted">按一轮聊天估算，离线演示不计入请求次数。此检查不会调用模型。</p>
    {edit&&<div className="box">{report.groups.map(({provider,model,nodes,max_requests,demo},i)=>
      <div key={i} className="row checkGroup"><div><b>{model}</b><small>{provider}</small></div>
        <small>{nodes} 个节点 · {demo?'离线演示':'最多 '+max_requests+' 次请求'}</small></div>)}</div>}
    {report.warnings.length?<div className="checkWarnings">
      <b>有 {report.warnings.length} 个节点值得检查</b>
      {report.warnings.map(w=>edit?<button key={w.node} className="previewWarning" onClick={()=>edit(w.node)}>
        <span><b>{w.node}</b>{w.message}</span><ChevronRight size={16}/></button>:
        <div key={w.node} className="previewWarning"><b>{w.node}</b>{w.message}</div>)}
    </div>:edit&&<div className="success"><Check size={16}/>节点均通向输出，未发现遗漏的上游引用。</div>}
  </>
}

function PromptPreview({c,node,close}:{c:Config,node:string,close:()=>void}){
  const [question,edit]=useState('如何选择适合小团队的项目管理工具？')
  const [rendered,show]=useState<Rendered>()
  const [error,fail]=useState('')
  useEffect(()=>{
    let valid=true
    const timer=setTimeout(async()=>{
      if(!question.trim())return
      try{
        const result=await api<Rendered>('/preview/messages',{config:c,node,question:question.trim()})
        if(valid)show(result)
      }catch(e){if(valid)fail(msg(e))}
    },180)
    return ()=>{valid=false;clearTimeout(timer)}
  },[c,node,question])
  return <Modal title="提示词预览" icon={<Eye/>} close={close} width={690}>
    <div className="form">
      <p className="muted">本地渲染草稿，使用示例上游回答和当前文本技能。不会调用模型，也不读取对话历史或记忆。</p>
      <label>示例问题<textarea rows={2} maxLength={12000} value={question}
        onChange={e=>{edit(e.target.value);show(undefined);fail('')}}/></label>
      <ErrorLine error={error}/>
      {rendered&&<>
        <b>{node} · {rendered.provider} / {rendered.model}</b>
        {rendered.warning&&<p className="previewWarning">{rendered.warning}</p>}
        {rendered.messages.map(m=><div className="box" key={m.role}>
          <div className="row"><b>{m.role==='system'?'系统消息':'用户消息'} · {m.content.length} 字符</b>
            <CopyButton text={m.content} label/></div>
          <pre className="renderedText">{m.content}</pre>
        </div>)}
      </>}
    </div>
  </Modal>
}

function NodeForm({c,focus,change,replace,skills}:{c:Config,focus:string,change:(v:Config)=>void,replace:Action,skills:string[]}){
  const byRole=focus.startsWith('role:')
  const n=c.nodes.find(x=>x.id===focus)
  const name=byRole?focus.slice(5):n!.role
  const value=byRole?c.roles[name]:effective(c,n!)
  const responseOptions=(byRole?value:n)?.response_options||{}
  const inherited=byRole?undefined:c.roles[name].response_options
  const [params,edit]=useState(JSON.stringify((byRole?value:n)?.params||{},null,2))
  const [err,fail]=useState('')
  const [notice,info]=useState('')
  const [previewing,showPreview]=useState(false)
  const custom=c.workflow.preset==='custom'
  const candidates=useMemo(()=>n?availableInputs(c.nodes,n):[],[c.nodes,n])
  const stage=n&&n.stage?c.nodes.filter(x=>x.stage===n.stage):[]
  const member=n?.id.match(/^(?:round_\d+_member|position|response_\d+)_(\d+)$/)?.[1]
  const sequence=member&&['team','debate'].includes(c.workflow.preset)?
    c.nodes.filter(x=>x.id.match(/^(?:round_\d+_member|position|response_\d+)_(\d+)$/)?.[1]===member):[]
  function copyTo(nodes:Step[],prompts=false){
    const out=clone(c)
    for(const node of nodes)setNode(out,node.id,prompts?{prompt:value.prompt,system:value.system}:
      {provider:value.provider,model:value.model})
    change(out)
    info('已将'+(prompts?'提示词':'模型')+'应用到 '+nodes.length+' 个节点')
  }
  function patch(fields:Partial<Step>){
    const out=clone(c)
    if(byRole) Object.assign(out.roles[name],fields)
    else setNode(out,focus,fields)
    change(out)
  }
  function reset(){
    const out=clone(c)
    const target=out.nodes.find(x=>x.id===focus)!
    for(const k of ['model','provider','system','prompt','skills','params','response_options'] as const) delete target[k]
    if(out.workflow.node_overrides)delete out.workflow.node_overrides[focus]
    edit('{}');replace(out)
  }
  function remove(){
    const out=preset(c,'custom')
    out.nodes=out.nodes.filter(x=>x.id!==focus)
    for(const x of out.nodes){
      x.depends=x.depends?.filter(id=>id!==focus)
      if(x.own_from===focus) delete x.own_from
    }
    out.outputs=out.outputs.filter(id=>id!==focus)
    if(!out.outputs.length)out.outputs.push(out.nodes.at(-1)!.id)
    replace(out,'')
  }
  function validateParams(text:string){
    edit(text)
    try{
      const v=JSON.parse(text||'{}')
      if(!v||Array.isArray(v)||typeof v!=='object')throw Error('需要 JSON 对象')
      fail('');patch({params:v})
    }catch{fail('参数不是有效 JSON 对象，未应用这项修改。')}
  }
  return <>
    <div className="row"><b>{byRole?'角色 · '+(roleLabels[name]||name):n?.id}</b>
      {n&&<button className="textBtn" title="清除节点覆盖" onClick={reset}><RefreshCw size={13}/>继承角色</button>}</div>
    {n&&<>
      <label>节点名称<input value={n.stage??n.id} onChange={e=>patch({stage:e.target.value})}/></label>
      <label>角色<select value={n.role} onChange={e=>patch({role:e.target.value})}>
        {Object.keys(c.roles).map(r=><option key={r} value={r}>{roleLabels[r]||r} · {r}</option>)}</select></label></>}
    <label>模型连接<select value={value.provider} onChange={e=>{
      const provider=e.target.value;patch({provider,model:modelList(c,provider)[0]||''})}}>
      {Object.entries(c.providers).map(([k,v])=><option key={k} value={k}>{v.label||k}</option>)}</select></label>
    <label>模型 ID<input list="studioModels" value={value.model} onChange={e=>patch({model:e.target.value})}/>
      <datalist id="studioModels">{modelList(c,value.provider).map(m=><option key={m}>{m}</option>)}</datalist></label>
    {c.providers[value.provider]?.kind==='responses'&&<div className="box responseOptions">
      <b>OpenAI Responses</b>
      <div className="grid2">
        <label>推理强度<select value={responseOptions.effort??''} onChange={e=>patch({response_options:{...responseOptions,effort:e.target.value||undefined}})}>
          <option value="">{inherited?.effort?'继承 '+inherited.effort:'默认'}</option>
          {Object.entries({none:'关闭',minimal:'极低',low:'低',medium:'中',high:'高',xhigh:'极高'}).map(([k,v])=><option key={k} value={k}>{v} · {k}</option>)}
        </select></label>
        <label>输出上限<input type="number" min="1" step="1" placeholder={inherited?.max_output_tokens?'继承 '+inherited.max_output_tokens:'tokens'}
          value={responseOptions.max_output_tokens??''} onChange={e=>patch({response_options:{...responseOptions,
            max_output_tokens:e.target.value===''?undefined:Number(e.target.value)}})}/></label>
      </div>
      <small>按模型支持的档位选择。输出上限包含推理用量。这里的设置优先于下方同名请求参数，仅用于 Responses。</small>
    </div>}
    {stage.length>1&&<button className="outline" onClick={()=>copyTo(stage)}>此阶段 {stage.length} 个节点使用同一模型</button>}
    {sequence.length>1&&<button className="outline" onClick={()=>copyTo(sequence)}>成员 {member} 各轮沿用此模型</button>}
    {!!notice&&<div className="success">{notice}</div>}
    <label>系统提示词<textarea aria-label="系统提示词" rows={5} value={value.system??''} onChange={e=>patch({system:e.target.value})}/></label>
    <label>任务提示词<textarea aria-label="任务提示词" rows={6} value={value.prompt??''} onChange={e=>patch({prompt:e.target.value})}/></label>
    {n&&<button className="outline" onClick={()=>showPreview(true)}><Eye size={15}/>预览提示词</button>}
    {previewing&&<PromptPreview c={c} node={focus} close={()=>showPreview(false)}/>}
    {stage.length>1&&<button className="outline" onClick={()=>copyTo(stage,true)}>此阶段 {stage.length} 个节点使用同一套提示词</button>}
    <div className="muted varHint">可用变量 $question、$previous、$peers、$own、$node、$role、$round、$stage。字面量 $ 写作 $$。</div>
    {n&&<>
      <Switch label="设为最终输出" on={c.outputs.includes(n.id)} change={on=>{
        const out=preset(c,'custom')
        out.outputs=on?[...out.outputs,n.id]:out.outputs.filter(id=>id!==n.id);replace(out)
      }}/>
      {!!candidates.length&&<label>添加上游依赖<select value="" onChange={e=>{
        const out=preset(c,'custom')
        setNode(out,focus,{depends:[...(n.depends||[]),e.target.value]})
        replace(out)
      }}><option value="" disabled>选择节点以连线</option>{candidates.map(x=>
        <option key={x.id} value={x.id}>{stepTitle(x,c.nodes)} · {x.id}</option>)}</select></label>}
      {!!n.depends?.length&&<>
        <div className="box"><b>上游依赖</b>{n.depends.map(id=><div className="row" key={id}><code>{id}</code>
          <button className="icon" title="断开" onClick={()=>{
            const out=preset(c,'custom');const node=out.nodes.find(x=>x.id===focus)!
            node.depends=node.depends?.filter(k=>k!==id);if(node.own_from===id)delete node.own_from;replace(out)
          }}><X size={13}/></button></div>)}</div>
        <label>自己的上一版（$own）<select value={n.own_from||''} onChange={e=>{
          const out=preset(c,'custom');setNode(out,focus,{own_from:e.target.value||undefined});replace(out)
        }}><option value="">无</option>{n.depends.map(k=><option key={k}>{k}</option>)}</select></label>
      </>}
    </>}
    {skills.length>0&&<div className="box"><b>文本技能</b>{skills.map(s=>
      <Switch key={s} label={s} on={!!value.skills?.includes(s)} change={on=>patch({skills:on?[...(value.skills||[]),s]:value.skills?.filter(x=>x!==s)})}/>)}</div>}
    <label>请求参数 JSON<textarea spellCheck={false} value={params} rows={3} onChange={e=>validateParams(e.target.value)}/></label>
    <ErrorLine error={err}/>
    {n&&c.nodes.length>1&&<button className="outline danger" onClick={remove}><Trash2 size={15}/>{custom?'删除节点':'转自定义并删除'}</button>}
  </>
}

function LibraryDialog({c,close,apply}:{c:Config,close:()=>void,apply:(data:Config)=>void}){
  const upload=useRef<HTMLInputElement>(null)
  const [list,update]=useState<string[]>([])
  const [name,edit]=useState('')
  const [deleting,confirm]=useState('')
  const [error,fail]=useState('')
  const [info,success]=useState('')
  useEffect(()=>{api('/designs').then(update).catch(e=>fail(msg(e)))},[])
  const path=(s:string)=>'/designs/'+encodeURIComponent(s)
  const exists=list.includes(name)
  async function store(){
    fail('');success('')
    try{
      update(await api(path(name)+'?overwrite='+exists,{config:c},'PUT'))
      success('已保存「'+name+'」');edit('')
    }catch(e){fail(msg(e))}
  }
  async function load(s:string){
    try{apply(await api(path(s),{config:c}))}catch(e){fail(msg(e))}
  }
  async function download(){
    try{
      const {workflow,nodes,outputs,positions,roles,memory_role}=await preview(c)
      exportFile('StarChat-'+workflow.preset+'.json',{workflow,nodes,outputs,positions,roles,memory_role})
    }catch(e){fail(msg(e))}
  }
  async function remove(s:string){
    if(deleting!==s){confirm(s);return}
    try{update(await api(path(s),undefined,'DELETE'));confirm('')}catch(e){fail(msg(e))}
  }
  return <Modal title="我的架构" icon={<Library/>} close={close} width={540}>
    <div className="form">
      <p className="muted">保存当前草稿的节点、角色、提示词和画布位置。不包含连接地址和密钥。点击名称载入草稿，再保存应用。</p>
      <div className="row">
        <button className="outline" onClick={()=>upload.current?.click()}><Upload size={15}/>导入架构</button>
        <input type="file" hidden ref={upload} accept=".json" onChange={async e=>{
          const file=e.target.files?.[0];e.target.value=''
          if(!file)return
          try{
            const design=JSON.parse(await file.text())
            apply(await api('/preview/design',{config:c,design}))
          }catch(e){fail(msg(e))}
        }}/>
        <button className="outline" onClick={download}><Download size={15}/>导出当前草稿</button>
      </div>
      <div className="row"><input value={name} maxLength={48} onChange={e=>{edit(e.target.value);success('')}} placeholder="为当前架构命名"/>
        <button className="primary" disabled={!name.trim()} onClick={store}>{exists?'确认覆盖':'存入架构库'}</button></div>
      <ErrorLine error={error}/>{info&&<div className="success">{info}</div>}
      {list.map(s=><div className="row" key={s}>
        <button className="textBtn" onClick={()=>load(s)}><GitBranch size={14}/>{s}</button>
        <button className="textBtn danger" onClick={()=>remove(s)}><Trash2 size={14}/>{deleting===s?'确认删除':'删除'}</button>
      </div>)}
    </div>
  </Modal>
}

function Design({c,close,apply}:{c:Config,close:()=>void,apply:(data:Config)=>void}){
  const models=allModels(c)
  const [index,choose]=useState(0)
  const [request,set]=useState('')
  const [busy,loading]=useState(false)
  const [error,fail]=useState('')
  const [proposal,show]=useState<{diff:string,config:Config,offline:boolean,check:Report}>()
  const model=models[index]
  const local=model&&c.providers[model.p].kind==='demo'
  async function generate(){
    loading(true);fail('')
    try{show(await api('/propose',{config:c,request,provider:model.p,model:model.m}))}
    catch(e){fail(msg(e))}finally{loading(false)}
  }
  return <Modal title="AI 修改架构" icon={<Bot/>} close={close} width={680}
    footer={<><button className="outline" onClick={()=>proposal?show(undefined):close()}>{proposal?'重新描述':'取消'}</button>
      {proposal?<button className="primary" onClick={()=>apply(proposal.config)}><Check size={16}/>应用到草稿</button>:
        <SaveButton text="生成修改预览" onClick={generate} busy={busy} disabled={!request.trim()||!model}/>}</>}>
    <div className="form">{proposal?<><b>{proposal.offline?'本地规则':'AI'} · {names[proposal.config.workflow.preset]}，每轮 {proposal.config.nodes.length} 个节点</b>
      <CheckSummary report={proposal.check}/>
      <p className="muted">请检查提示词、调用数量与模型选型。应用到草稿后，仍需点击「保存并应用」。</p>
      <pre className="diff">{proposal.diff.split('\n').map((l,i)=><div key={i} className={l.startsWith('+')?'add':l.startsWith('-')?'del':''}>{l}</div>)}</pre></>:
      <><label>设计模型<select value={index} onChange={e=>choose(+e.target.value)}>
        {models.map(({label,m},i)=><option key={i} value={i}>{label} · {m}</option>)}</select></label>
        <p className="muted">{local?'本地规则支持架构、人数、轮数、并发和提示词。可按 ID 指定节点，例如“把节点 '+c.nodes[0].id+' 的任务提示词改为：先列出关键假设”。自由描述请先添加真实模型。':'将架构、角色提示词和模型名发送给选定的模型。连接密钥和对话历史不会放入设计提示词。'}</p>
        <textarea rows={5} autoFocus placeholder="例如，改成 3 人团队，讨论 2 轮，最终提示词改为：先给结论，再列出分歧。" value={request} onChange={e=>set(e.target.value)}/></>}
      <ErrorLine error={error}/>
    </div>
  </Modal>
}

export default function Studio({boot,save,close,initial}:{boot:Boot,save:Save,close:()=>void,initial:string}){
  const [c,update]=useState(()=>clone(boot.config))
  const [revision]=useState(boot.revision)
  const [focus,select]=useState(initial)
  const [err,fail]=useState('')
  const [busy,loading]=useState(false)
  const [ai,design]=useState(false)
  const [library,browse]=useState(false)
  const [report,showReport]=useState<Report>()
  const [dirty,mark]=useState(false)
  const [confirm,ask]=useState(false)
  const [undo,backup]=useState<Config[]>([])
  const [fitRequest,refit]=useState(0)
  const panel=useRef<HTMLDivElement>(null)
  const layout=useMemo(()=>{
    const result:Dict<{x:number,y:number}>={}
    levels(c.nodes).forEach((g,x)=>g.forEach((n,y)=>result[n.id]=c.positions?.[n.id]||{x:x*265,y:110*(y-(g.length-1)/2)}))
    return result
  },[c])
  function change(out:Config){
    mark(true);update(out);fail('')
  }
  async function replace(out:Config,id=focus){
    if(out===c){select(id);return}
    loading(true)
    try{
      const config=await preview(out)
      backup([...undo.slice(-9),c])
      change(config);select(id)
    }catch(e){fail(msg(e))}finally{loading(false)}
  }
  const structure=c.nodes.map(n=>n.id+':'+(n.depends||[]).join(',')).join('|')
  useEffect(()=>{panel.current?.scrollTo(0,0)},[focus])
  function addNode(){
    const v=preset(c,'custom')
    let i=1
    while(v.nodes.some(n=>n.id==='node_'+i))i++
    const id='node_'+i
    const dep=v.nodes.find(n=>n.id===focus)
    const def=dep?'integrator':'member'
    v.nodes.push({id,role:v.roles[def]?def:Object.keys(v.roles)[0],stage:'新节点 '+i,depends:dep?[dep.id]:[]})
    delete v.positions
    replace(v,id)
  }
  function connect(src:string,target:string){
    const v=preset(c,'custom')
    const dest=v.nodes.find(n=>n.id===target)!
    dest.depends=[...(dest.depends||[]),src];replace(v,target)
  }
  function cancel(){if(dirty)ask(true);else close()}
  async function inspect(){
    loading(true);fail('')
    try{showReport(await api<Report>('/preview/inspect',{config:c}))}
    catch(e){fail(msg(e))}finally{loading(false)}
  }
  return <Modal title="架构工作室" icon={<GitBranch/>} close={cancel} width="min(1440px,96vw)" styleName="studio"
    extra={<><button className="outline" onClick={()=>browse(true)}><Library size={15}/>我的架构</button>
      <button className="soft" onClick={()=>design(true)}><WandSparkles size={16}/>AI 修改</button></>}
    footer={<><span className="muted">{c.nodes.length} 个节点 · {c.outputs.length} 个输出</span>
      <span className="spacer"/><button className="outline" onClick={cancel}>取消</button>
      <SaveButton text="保存并应用" busy={busy} onClick={async()=>{
        loading(true);try{await save(c,{},revision);close()}catch(e){fail(msg(e))}finally{loading(false)}
      }}/></>}>
    <div className="studioLayout">
      <div className="canvas">
        <div className="canvasBar"><button className="outline" onClick={()=>select('')}><SlidersHorizontal size={14}/>{names[c.workflow.preset]}</button>
          <button className="outline" disabled={busy} onClick={addNode}><Plus size={15}/>添加节点</button>
          <button className="outline" title="检查架构" aria-label="检查架构" disabled={busy} onClick={inspect}><ClipboardCheck size={15}/><span>检查架构</span></button>
          <button className="outline" title="重排画布" onClick={()=>{change({...c,positions:{}});refit(i=>i+1)}}><RefreshCw size={14}/></button>
          {!!undo.length&&<button className="outline" title="撤销结构修改" onClick={()=>{change(undo.at(-1)!);backup(undo.slice(0,-1));select('');refit(i=>i+1)}}><Undo2 size={14}/><span>撤销结构修改</span></button>}
        </div>
        <ReactFlow nodeTypes={nodeTypes} key={structure}
          nodes={c.nodes.map((n,i)=>({id:n.id,type:'block',width:185,height:66,position:layout[n.id],selected:focus===n.id,
            data:{title:stepTitle(n,c.nodes),model:effective(c,n).model,i,out:c.outputs.includes(n.id)}}))}
          edges={c.nodes.flatMap(n=>(n.depends||[]).map(k=>({id:k+':'+n.id,source:k,target:n.id,style:{stroke:'#9885e8',strokeWidth:1.6}})))}
          onNodeClick={(_,n)=>select(n.id)} onPaneClick={()=>select('')}
          onNodeDrag={(_,n)=>change({...c,positions:{...c.positions,[n.id]:n.position}})}
          onNodeDragStop={(_,n)=>change({...c,positions:{...c.positions,[n.id]:n.position}})}
          onConnect={v=>connect(v.source,v.target)} deleteKeyCode={null}
          minZoom={.04} maxZoom={1.8}>
          <FitCanvas reset={fitRequest}/>
          <Controls showInteractive={false} fitViewOptions={{padding:.2,maxZoom:1.15}}/><Background gap={19} color="#cfcfe2"/>
        </ReactFlow>
      </div>
      <div ref={panel} className="form nodeEditor">
        <div className="row">{focus?<button className="textBtn" onClick={()=>select('')}><ChevronLeft size={16}/>架构设置</button>:<b>架构设置</b>}
          <span className="muted">{focus?(focus.startsWith('role:')?'编辑角色':'编辑节点'):'实时预览'}</span></div>
        <select aria-label="定位并编辑节点" value={focus.startsWith('role:')?'':focus} onChange={e=>select(e.target.value)}>
          <option value="">选择要编辑的节点（{c.nodes.length}）</option>
          {c.nodes.map(n=><option key={n.id} value={n.id}>{stepTitle(n,c.nodes)} · {n.id}</option>)}
        </select>
        {focus?<NodeForm key={focus} focus={focus} c={c} change={change} replace={replace} skills={boot.skills}/>:
          <ControlsForm key={c.workflow.preset} c={c} replace={replace} boot={boot}/>}
      </div>
    </div>
    <ErrorLine error={err}/>
    {ai&&<Design c={c} close={()=>design(false)} apply={v=>{design(false);replace(v,'')}}/>}
    {library&&<LibraryDialog c={c} close={()=>browse(false)} apply={v=>{browse(false);replace(v,'')}}/>}
    {report&&<Modal title="检查架构" icon={<ClipboardCheck/>} close={()=>showReport(undefined)} width={555}>
      <div className="form"><CheckSummary report={report} edit={id=>{select(id);showReport(undefined)}}/></div>
    </Modal>}
    {confirm&&<Modal title="放弃未保存的修改？" close={()=>ask(false)} width={380}
      footer={<><button className="outline" onClick={()=>ask(false)}>继续编辑</button><button className="primary" onClick={close}>放弃修改</button></>}>
      <p className="form">关闭后将保留上次保存的架构。</p></Modal>}
  </Modal>
}

