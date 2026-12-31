import {useRef,useState} from 'react'
import {CircleUserRound, FileJson, History, Settings2, Upload, Download, LogOut, FolderOpen, ChevronRight} from 'lucide-react'
import {api, clone, date, exportFile, msg, names, preview, type Boot, type Config, type Save, type Dialog} from './core'
import {CopyButton, ErrorLine, Modal, SaveButton} from './ui'

type Props={boot:Boot,save:Save,close:()=>void,open:(d:Dialog)=>void}

export function Account({boot,close}:{boot:Boot,close:()=>void}){
  const guest=boot.user.id==='guest'
  const [action,set]=useState(guest?'login':'change')
  const [busy,loading]=useState(false)
  const [error,fail]=useState('')
  const [name,rename]=useState(guest?'':boot.user.name)
  const [password,pass]=useState('')
  const [previous,old]=useState('')
  const [repeat,again]=useState('')
  async function send(act:string){
    if(busy)return
    loading(true);fail('')
    try{
      if(['change','register'].includes(act)&&password!==repeat)throw Error('两次输入的密码不一致。')
      await api('/account',{action:act,name,password,previous})
      location.reload()
    }catch(e){fail(msg(e));loading(false)}
  }
  return <Modal title="本地账号" icon={<CircleUserRound/>} close={close} width={406}>
    <form className="form" onSubmit={e=>{e.preventDefault();send(action)}}>
      {guest?<div className="seg">{['login','register'].map((a,i)=><button type="button" key={a} className={a===action?'on':''}
        onClick={()=>{set(a);fail('')}}>{['登录','创建账号'][i]}</button>)}</div>:
        <div className="row"><b>修改账号资料</b><button type="button" className="textBtn" onClick={()=>send('logout')}><LogOut size={15}/>退出登录</button></div>}
      <p className="muted">账号、模型配置和对话保存在本机。访客空间对本机所有使用者开放，独立账号拥有自己的工作区。</p>
      <label>用户名<input autoFocus required value={name} autoComplete="username" onChange={e=>rename(e.target.value)}/></label>
      {!guest&&<label>当前密码<input type="password" required autoComplete="current-password" value={previous} onChange={e=>old(e.target.value)}/></label>}
      <label>{action==='change'?'新密码':'密码'}<input type="password" required autoComplete={action==='login'?'current-password':'new-password'}
        placeholder="至少 8 位" value={password} onChange={e=>pass(e.target.value)}/></label>
      {action!=='login'&&<label>确认密码<input required type="password" autoComplete="new-password" value={repeat} onChange={e=>again(e.target.value)}/></label>}
      <ErrorLine error={error}/><button disabled={busy} className="primary">{guest?action==='login'?'登录':'创建并登录':'更新资料'}</button>
    </form>
  </Modal>
}

export function Settings({boot,save,close,open}:Props){
  const [c,set]=useState(clone(boot.config))
  const [revision]=useState(boot.revision)
  const [error,fail]=useState('')
  const [busy,loading]=useState(false)
  const [tab,select]=useState(0)
  const [code,edit]=useState(JSON.stringify(c,null,2))
  const file=useRef<HTMLInputElement>(null)
  const patch=(k:string,v:any)=>set({...c,runtime:{...c.runtime,[k]:v}})
  async function read(){
    return tab===1?await preview(JSON.parse(code)):c
  }
  async function changeTab(i:number){
    try{
      const data=await read();set(data);edit(JSON.stringify(data,null,2));fail('');select(i)
    }catch(e){fail(msg(e))}
  }
  async function commit(){
    loading(true)
    try{await save(await read(),{},revision);close()}catch(e){fail(msg(e))}finally{loading(false)}
  }
  const nums=[['concurrency','最大并发',4,1,32],['timeout','请求超时（秒）',120,5,3600],
    ['retries','失败重试次数',1,0,5],['history_turns','最近对话轮数',6,0,100]] as const
  return <Modal title="工作台设置" icon={<Settings2/>} close={close} width={640}
    footer={<><button className="textBtn" onClick={()=>open('history')}><History size={15}/>配置版本</button><span className="spacer"/>
      <button className="outline" onClick={close}>取消</button><SaveButton busy={busy} text="保存并应用" onClick={commit}/></>}>
    <div className="form">
      <div className="seg">{['运行参数','配置 JSON'].map((s,i)=><button key={s} className={tab===i?'on':''} onClick={()=>changeTab(i)}>{s}</button>)}</div>
      <ErrorLine error={error||boot.warning}/>
      {!tab?<><div className="grid2">{nums.map(([k,title,d,min,max])=>
        <label key={k}>{title}<input type="number" min={min} max={max} value={c.runtime[k]??d} onChange={e=>patch(k,Number(e.target.value))}/></label>)}
        <label>上下文策略<select value={c.runtime.context_mode||'memory'} onChange={e=>patch('context_mode',e.target.value)}>
          <option value="memory">最近消息与工作记忆</option><option value="recent">仅最近消息</option><option value="off">无上下文</option></select></label>
        <label>节点失败时<select value={c.runtime.failure_policy||'abort'} onChange={e=>patch('failure_policy',e.target.value)}>
          <option value="abort">停止整个流程</option><option value="continue">其他节点继续</option></select></label></div>
        <div className="box"><b><FolderOpen size={16}/>配置文件</b><div className="row"><code>{boot.path}</code><CopyButton text={boot.path}/></div>
          <p className="muted">编辑后自动读取，下一轮生效。将 Markdown 技能放入同级 skills 目录，在节点中选用。</p>
          <small>Star Chat {boot.version}</small></div>
        <button className="row outline" onClick={()=>open('connections')}>模型连接 <ChevronRight size={15}/></button>
      </>:<>
        <div className="row"><button className="outline" onClick={()=>file.current?.click()}><Upload size={15}/>导入配置</button>
          <input hidden type="file" ref={file} accept=".json" onChange={async e=>{const f=e.target.files?.[0];if(f)edit(await f.text())}}/>
          <button className="outline" onClick={()=>exportFile('config.json',code)}><Download size={15}/>导出 JSON</button>
        </div>
        <p className="muted">预设会自动生成 nodes。手写节点与连线请使用 custom。密钥在「模型连接」中单独填写。</p>
        <textarea className="json" spellCheck={false} value={code} onChange={e=>edit(e.target.value)}/>
      </>}
    </div>
  </Modal>
}

export function Versions({boot,save,close}:Props){
  const [selected,select]=useState<Config|null>(null)
  const [error,fail]=useState('')
  const [busy,loading]=useState(false)
  const [revision]=useState(boot.revision)
  return <Modal title="配置版本" icon={<History/>} close={close} width={610}
    footer={selected?<><button className="outline" onClick={()=>select(null)}>返回列表</button>
      <SaveButton text="恢复此版本" busy={busy} onClick={async()=>{
        loading(true)
        try{await save(selected,{},revision);close()}catch(e){fail(msg(e))}finally{loading(false)}
      }}/></>:undefined}>
    <div className="form"><p className="muted">自动保留最近 30 个版本。恢复只替换配置，不恢复密钥或对话。</p><ErrorLine error={error}/>
      {selected?<><b>{names[selected.workflow.preset]} · {selected.nodes.length} 个节点</b>
        <pre className="json">{JSON.stringify(selected,null,2)}</pre></>:boot.versions.length?
        boot.versions.map(v=><button className="row outline" key={v} onClick={async()=>{
          try{select(await api('/versions/'+v))}catch(e){fail(msg(e))}
        }}>{date(+v/1e9)} · {v.slice(-6)}<ChevronRight size={15}/></button>):'还没有历史版本。'}
    </div>
  </Modal>
}

