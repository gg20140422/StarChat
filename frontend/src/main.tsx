import {lazy, Suspense,useCallback,useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Activity, BrainCircuit, Cable, Check,ChevronDown, ChevronsUpDown, CircleUserRound, Download, Ellipsis, FileJson, GitFork, History, LoaderCircle, MessageSquare, PanelLeft, PanelRight, Pencil, Pin, Plus,Search,Settings2,SquarePen,Trash2,UserRound,X} from 'lucide-react'
import {api,bindAccount,exportFile,msg,type Attachment,type Boot,type Chat,type Detail,type Dialog,type FileScope,type NodeAction,type Save,type Trace,type Workspace} from './core'
import {useDrafts} from './drafts'
import {Mark} from './ui'
import {Account,Settings,Versions} from './Settings'
import {SearchChats,EditChat,Memory,Inspect,Choose} from './ChatDialogs'
import Conversation from './Conversation'
import Connections from './Connections'
import Inspector from './Inspector'
import Compare from './Compare'
import Replay, {type ReplaySelection} from './Replay'
import Branches, {related} from './Branches'
import './styles.css'
import './replay.css'
import './attachments.css'
const Studio=lazy(()=>import('./Studio'))

function useNarrow(width:number){
  const query='(max-width:'+width+'px)'
  const [narrow,set]=useState(matchMedia(query).matches)
  useEffect(()=>{
    const media=matchMedia(query)
    const update=()=>set(media.matches)
    media.addEventListener('change',update)
    return ()=>media.removeEventListener('change',update)
  },[query])
  return narrow
}

function App({initial}:{initial:Boot}){
  const tabKey='star-chat-active:'+initial.user.id
  const [b,set]=useState(initial)
  const [chat,detail]=useState<Detail>()
  const [live,stream]=useState<Trace>()
  const [error,fail]=useState('')
  const [busy,loading]=useState(false)
  const [dialog,open]=useState<Dialog>('')
  const [node,focus]=useState('')
  const [modelChooser,models]=useState(false)
  const [target,action]=useState<Chat>()
  const [preview,setPreview]=useState<Trace|null>()
  const [comparison,chooseComparison]=useState<Trace>()
  const [replay,prepare]=useState<ReplaySelection>()
  const [left,sidebar]=useState(innerWidth>900)
  const [right,panel]=useState(innerWidth>1100)
  const [menu,toggle]=useState<{id:string,x:number,y:number}>()
  const [toast,note]=useState('')
  const [online,setOnline]=useState(true)
  const active=useRef('')
  const req=useRef(0)
  const timer=useRef(0)
  const small=useNarrow(900), slim=useNarrow(1100)
  const notify=useCallback((text:string)=>{
    clearTimeout(timer.current);note(text);timer.current=window.setTimeout(()=>note(''),3300)
  },[])
  const draft=useDrafts(b,chat?.id||'new',notify)
  useEffect(()=>{sidebar(!small)},[small])
  useEffect(()=>{panel(!slim)},[slim])
  const close=()=>{open('');models(false);chooseComparison(undefined);prepare(undefined)}
  const update=(v:Partial<Boot>)=>set(old=>({...old,...v}))
  const save:Save=async(config,secrets={},revision=b.revision)=>{
    const result=await api<Workspace>('/config',{config,secrets,revision},'PUT')
    update(result);notify('配置已保存，下一轮生效');setPreview(null)
  }
  const list=useCallback(async()=>{update({chats:await api('/chats')})},[])
  const load=useCallback(async(cid:string,refresh=false)=>{
    const id=++req.current
    try{
      const value=cid?await api<Detail>('/chats/'+cid):undefined
      if(id!==req.current)return
      const changed=active.current!==cid
      active.current=cid
      try{
        if(cid)sessionStorage.setItem(tabKey,cid)
        else sessionStorage.removeItem(tabKey)
      }catch{/* Browser storage is optional. */}
      detail(value)
      if(changed||!value?.running)stream(undefined)
      if(changed||!refresh){setPreview(undefined);fail('')}
      list().catch(e=>notify(msg(e)))
    }catch(e){notify(msg(e))}
  },[list,notify,tabKey])
  useEffect(()=>{
    try{
      const cid=sessionStorage.getItem(tabKey)
      if(cid&&initial.chats.some(c=>c.id===cid))void load(cid)
    }catch{/* Start with a new chat when tab storage is unavailable. */}
  },[initial,load,tabKey])
  const select=(cid:string)=>{if(small)sidebar(false);if(slim)panel(false);close();toggle(undefined);load(cid)}
  useEffect(()=>{
    if(!chat?.running)return
    const cid=chat.id
    const events=new EventSource('/api/chats/'+cid+'/events')
    let waiting=true
    events.onmessage=e=>{
      waiting=false
      const item=JSON.parse(e.data)
      if(active.current!==cid)return
      if(item.type==='done'){
        events.close();load(cid,true);return
      }
      if(item.type==='start'){if(item.trace?.nodes)stream(item.trace);return}
      stream(t=>{
        if(!t||!t.nodes[item.node])return t
        const n=t.nodes[item.node]
        return {...t,nodes:{...t.nodes,[item.node]:item.type==='delta'?{...n,answer:n.answer+item.text}:{...n,...item.patch}}}
      })
    }
    events.onerror=()=>{if(waiting)notify('正在重连本地服务…');waiting=true}
    return ()=>events.close()
  },[chat?.id,chat?.running,load,notify])
  useEffect(()=>{
    let valid=true
    const poll=async()=>{
      if(document.hidden)return
      try{
        const r=await api('/revision')
        if(!valid)return
        setOnline(true)
        if(r.owner!==b.user.id){location.reload();return}
        if(r.revision!==b.revision||r.warning!==b.warning||r.skills.join()!==b.skills.join()){
          const result=await api<Workspace>('/config')
          if(valid){update(result);notify(result.warning||'已读取最新配置')}
        }
        if(r.history_tag!==b.history_tag){
          const chats=await api<Chat[]>('/chats')
          if(!valid)return
          update({chats,history_tag:r.history_tag})
          if(chat&&active.current===chat.id){
            const current=chats.find(c=>c.id===chat.id)
            if(!current){
              await load('')
              notify('这段对话已在其他窗口删除')
            }else if(current.updated!==chat.updated||current.running!==chat.running||
                     current.title!==chat.title||current.pinned!==chat.pinned){
              await load(chat.id,true)
            }
          }
        }
      }catch(e){if(valid){setOnline(false);notify(msg(e))}}
    }
    const h=setInterval(poll,3000)
    return ()=>{valid=false;clearInterval(h)}
  },[b,chat,notify,load])
  useEffect(()=>{
    const onKey=(e:KeyboardEvent)=>{
      if(document.querySelector('dialog[open]'))return
      if(e.key==='Escape'){
        toggle(undefined);if(small)sidebar(false);if(slim)panel(false)
      }
      if(e.ctrlKey||e.metaKey){
        if(e.key.toLowerCase()==='k'){e.preventDefault();open('search')}
        if(e.shiftKey&&e.key.toLowerCase()==='o'){e.preventDefault();select('')}
      }
    }
    document.addEventListener('keydown',onKey)
    return ()=>document.removeEventListener('keydown',onKey)
  })
  const send=async(question:string,files:Attachment[],scope:FileScope,branchFrom?:number)=>{
    const current=active.current
    loading(true);fail('');setPreview(undefined)
    try{
      const result=await api('/run',{question,chat:current,revision:b.revision,branch_from:branchFrom,
        files:files.map(f=>f.id),file_scope:scope})
      if(!branchFrom)draft.sent()
      if(current===active.current)await load(result.chat)
      else await list()
      return true
    }catch(e){if(active.current===current)fail(msg(e));else notify(msg(e));return false}finally{loading(false)}
  }
  const stop=async()=>{
    try{if(chat)await api('/chats/'+chat.id+'/stop',{})}catch(e){notify(msg(e))}
  }
  const latest=live||chat?.turns.at(-1)?.trace
  const trace=preview||(preview===null&&!live?undefined:latest)
  const compare=(t:Trace)=>{chooseComparison(t);open('compare')}
  const act:NodeAction=(t,node,kind)=>{
    const turn=chat?.turns.find(v=>v.trace===t||v.trace.started_at===t.started_at)
    if(!chat||!turn||chat.running||busy){notify('请等待本轮保存后再操作');return}
    prepare({chat:chat.id,turn,node,kind})
  }
  const available=chat&&!chat.running&&!busy?act:undefined
  const links=related(b.chats,chat?.id||'')
  const studio=(id='')=>{focus(id);open('studio')}
  const pop=(el:HTMLElement,c:Chat)=>{
    const rect=el.getBoundingClientRect()
    action(c);toggle({id:c.id,x:Math.min(innerWidth-202,Math.max(10,rect.left-6)),y:Math.max(10,Math.min(innerHeight-258,rect.bottom+4))})
  }
  const changeChat=async(c:Chat,data?:object)=>{
    const chats=await api('/chats/'+c.id,data,data?'PATCH':'DELETE')
    if(!data)draft.discard(c.id)
    update({chats})
    if(active.current===c.id)await load(data?c.id:'',true)
  }
  const download=async(c:Chat,json:boolean)=>{
    try{
      const d=await api<Detail>('/chats/'+c.id)
      const history=d.turns.filter(t=>t.status==='ok').map(t=>({user:t.question,assistant:t.answer}))
      exportFile('StarChat-'+c.id.slice(0,8)+(json?'.json':'.md'),json?{version:1,history,memory:d.memory,compressed:d.compressed,title:d.title}:
        '# '+c.title+'\n\n'+d.turns.map(t=>'## 你\n\n'+t.question+'\n\n## Star Chat\n\n'+(t.answer||t.trace.error)).join('\n\n---\n\n'))
    }catch(e){notify(msg(e))}
  }
  const item=(c:Chat)=><div className={'chatRow '+(c.id===chat?.id?'current':'')} key={c.id}>
    <button className="chatLink" onClick={()=>select(c.id)}>
      {c.running?<LoaderCircle size={15} className="spin"/>:c.pinned?<Pin size={14}/>:<MessageSquare size={15}/>}<span>{c.title}</span>
    </button>
    <button className="icon more" aria-label={'管理 '+c.title} onClick={e=>pop(e.currentTarget,c)}><Ellipsis size={17}/></button>
  </div>
  const today=new Date().setHours(0,0,0,0)/1000
  const groups=[
    {label:'置顶',items:b.chats.filter(c=>c.pinned)},
    {label:'今天',items:b.chats.filter(c=>!c.pinned&&c.updated>=today)},
    {label:'过去 7 天',items:b.chats.filter(c=>!c.pinned&&c.updated<today&&c.updated>=today-7*86400)},
    {label:'更早',items:b.chats.filter(c=>!c.pinned&&c.updated<today-7*86400)}
  ]
  return <div className="app">
    {((small&&left)||(slim&&right))&&<div className="scrim" onClick={()=>{if(small)sidebar(false);if(slim)panel(false)}}/>}
    {left&&<aside className="sidebar">
      <div className="brand"><Mark size={34}/><strong>Star Chat</strong><span className="spacer"/>
        <button className="icon" title="收起侧栏" onClick={()=>sidebar(false)}><PanelLeft size={17}/></button></div>
      <button className="new" onClick={()=>select('')}><Plus size={19}/>新对话<span className="spacer"/><kbd>Ctrl ⇧ O</kbd></button>
      <nav>
        <button aria-label="搜索对话" aria-keyshortcuts="Control+K" onClick={()=>open('search')}><Search/>搜索对话<span className="spacer"/><kbd>Ctrl K</kbd></button>
        <button onClick={()=>studio()}><GitFork className="branch"/>架构工作室</button>
        <button onClick={()=>open('connections')}><Cable/>模型连接</button>
      </nav>
      <div className="hist">
        {!b.chats.length?<><div className="groupTitle">对话历史</div>
          <div className="emptyHist"><MessageSquare size={21} strokeWidth={1.5}/>暂无历史对话</div></>:
          groups.map(g=>!!g.items.length&&<div key={g.label}><div className="groupTitle">{g.label}</div>{g.items.map(item)}</div>)}
      </div>
      <div className="account">
        <button className="profile" onClick={()=>open('account')}><span className="avatar">{b.user.id==='guest'?<UserRound size={19}/>:b.user.name.slice(0,1)}</span>
          <span><b>{b.user.name}</b><small>{b.user.id==='guest'?'登录或创建账号':'管理账号'}</small></span></button>
        <button className="icon" title="工作台设置" onClick={()=>open('settings')}><Settings2 size={19}/></button>
      </div>
    </aside>}
    <div className="center">
      <header className="topbar">
        {!left&&<button className="icon" title="打开侧栏" onClick={()=>sidebar(true)}><PanelLeft size={18}/></button>}
        {chat?<button className="title" onClick={e=>pop(e.currentTarget,chat)}><span>{chat.title}</span><ChevronDown size={15}/></button>:<b>新对话</b>}
        {!!links.length&&<button className="trace branchLink" title="分支对照" aria-label="分支对照" onClick={()=>open('branches')}>
          <GitFork size={14}/><span>分支对照</span>{links.length}</button>}
        <span className="spacer"/>
        <span className={'online'+(online?'':' offline')}><i/>{online?'本地服务在线':'本地服务连接中断'}</span>
        {chat&&<button className="icon" title="新对话" onClick={()=>select('')}><SquarePen size={17}/></button>}
        {!right&&<button className="icon" title="运行面板" onClick={()=>panel(true)}><PanelRight size={18}/></button>}
      </header>
      {b.warning&&<button className="configAlert" onClick={()=>open('settings')}>{b.warning}</button>}
      <Conversation {...{boot:b,chat,live,busy,open,send,stop,error,draft,compare,act}} clearError={()=>fail('')} models={()=>{models(true);open('presets')}}
        onTrace={t=>{setPreview(t);panel(true)}}/>
    </div>
    {right&&<Inspector config={b.config} trace={trace} running={!!live&&trace===live} close={()=>panel(false)} edit={studio}
      inspect={id=>{focus(id);open('trace')}} compare={compare} returnToLive={!!live&&trace!==live}
      reset={()=>setPreview(live?undefined:null)}/>}
    {menu&&target&&<div className="menuCover" onClick={()=>toggle(undefined)}>
      <div className="menu" style={{left:menu.x,top:menu.y}}>
        <button onClick={()=>open('rename')}><Pencil/>重命名</button>
        <button onClick={()=>changeChat(target,{pinned:!target.pinned}).catch(e=>notify(msg(e)))}><Pin/>{target.pinned?'取消置顶':'置顶对话'}</button>
        {target.id===chat?.id&&<button onClick={()=>open('memory')}><BrainCircuit/>工作记忆</button>}
        <button onClick={()=>download(target,false)}><Download/>导出 Markdown</button>
        <button onClick={()=>download(target,true)}><FileJson/>导出 JSON</button>
        <button className="danger" onClick={()=>open('delete')}><Trash2/>删除对话</button>
      </div>
    </div>}
    {dialog==='studio'&&<Suspense fallback={<div className="loading"><LoaderCircle className="spin"/></div>}><Studio initial={node} boot={b} save={save} close={close}/></Suspense>}
    {dialog==='account'&&<Account boot={b} close={close}/>}
    {dialog==='settings'&&<Settings boot={b} {...{save,open,close}}/>}
    {dialog==='history'&&<Versions boot={b} {...{save,open,close}}/>}
    {dialog==='connections'&&<Connections boot={b} {...{save,close}}/>}
    {dialog==='search'&&<SearchChats close={close} choose={select} boot={b}/>}
    {(dialog==='rename'||dialog==='delete')&&target&&<EditChat target={target} close={close}
      remove={dialog==='delete'} update={title=>changeChat(target,dialog==='delete'?undefined:{title})}/>}
    {dialog==='presets'&&<Choose boot={b} save={save} close={close} models={modelChooser}
      more={()=>{if(modelChooser){models(false);open('connections')}else studio()}}/>}
    {dialog==='memory'&&chat&&<Memory chat={chat} close={close} refresh={()=>load(chat.id,true)}/>}
    {dialog==='trace'&&trace?.nodes?.[node]&&<Inspect t={trace} id={node} close={close} act={available}/>}
    {dialog==='compare'&&comparison&&<Compare close={close} act={available}
      t={latest&&latest.started_at===comparison.started_at?latest:comparison}/>}
    {dialog==='branches'&&chat&&<Branches links={links} current={chat.id} close={close} choose={select}/>}
    {replay&&chat?.id===replay.chat&&<Replay selection={replay} boot={b} close={()=>prepare(undefined)} created={cid=>{
      select(cid);notify(replay.kind==='adopt'?'已在新分支采纳回答':'已在新分支开始执行')
    }}/>}
    {toast&&<div className="toast" role="status">{toast}</div>}
  </div>
}

const root=createRoot(document.getElementById('root')!)
root.render(<div className="loading"><Mark/></div>)
api<Boot>('/bootstrap').then(data=>{bindAccount(data.user.id);root.render(<App initial={data}/>)}).catch(e=>root.render(
  <div className="loading">{msg(e)}<button className="outline" onClick={()=>location.reload()}>重新载入</button></div>))

