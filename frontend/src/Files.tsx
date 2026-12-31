import {useEffect,useState} from 'react'
import {AlertCircle,Check,ChevronLeft,ChevronRight,Download,FileCode2,FileSpreadsheet,FileText,FolderOpen,ImageIcon,LoaderCircle,Paperclip,Presentation,RefreshCw,Route,Search,ShieldCheck,UploadCloud,X,ZoomIn,ZoomOut} from 'lucide-react'
import {api,date,msg,type Attachment,type Boot,type FileKind,type FileScope,type Trace} from './core'
import {fileRoutes,fileSize,fileUrl,type DraftControls,type PendingFile} from './drafts'
import {CopyButton,ErrorLine,Modal} from './ui'

function FileBadge({file}:{file:{name:string,kind:FileKind}}){
  const ext=file.name.split('.').pop()?.toLowerCase()||'txt'
  const Icon=file.kind==='image'?ImageIcon:['csv','xlsx','tsv'].includes(ext)?FileSpreadsheet:
    ext==='pptx'?Presentation:file.kind==='text'&&!['txt','md','markdown','srt','log','rst'].includes(ext)?FileCode2:FileText
  return <span className={'fileBadge '+(file.kind==='office'?ext:file.kind)}><Icon size={19}/></span>
}

function FilePreview({file,files,close,again}:{file:Attachment,files:Attachment[],close:()=>void,again?:(item:Attachment)=>void}){
  const [f,select]=useState(file)
  const [text,setText]=useState('')
  const [error,fail]=useState('')
  const [original,zoom]=useState(false)
  const [dimensions,measure]=useState('')
  const index=files.findIndex(item=>item.id===f.id)
  const multiple=files.length>1&&index>=0
  const url=fileUrl(f)
  const preview=url+'?preview=true'
  function step(direction:number){
    const next=files[index+direction]
    if(!next)return
    select(next);setText('');fail('');zoom(false);measure('')
  }
  useEffect(()=>{
    if(!multiple||original)return
    const navigate=(e:KeyboardEvent)=>{
      if(e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||e.isComposing||e.defaultPrevented)return
      if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
        e.preventDefault();step(e.key==='ArrowLeft'?-1:1)
      }
    }
    document.addEventListener('keydown',navigate)
    return ()=>document.removeEventListener('keydown',navigate)
  },[files,index,multiple,original])
  useEffect(()=>{
    if(f.kind!=='text')return
    const ctrl=new AbortController()
    fetch(preview,{signal:ctrl.signal}).then(async r=>{
      if(!r.ok)throw Error()
      const content=await r.text()
      if(!ctrl.signal.aborted)setText(content)
    }).catch(()=>{if(!ctrl.signal.aborted)fail('无法读取附件，请确认文件仍在当前账号中。')})
    return ()=>ctrl.abort()
  },[preview,f.kind])
  return <Modal title="附件预览" icon={<FolderOpen/>} close={close} width={700} styleName="filePreview"
    extra={multiple&&<div className="previewSteps">
      <button className="icon" aria-label="上一个附件" title="上一个附件 (←)" disabled={!index} onClick={()=>step(-1)}><ChevronLeft size={16}/></button>
      <span aria-live="polite">{index+1} / {files.length}</span>
      <button className="icon" aria-label="下一个附件" title="下一个附件 (→)" disabled={index===files.length-1} onClick={()=>step(1)}><ChevronRight size={16}/></button>
    </div>}
    footer={<>{text&&<CopyButton text={text} label/>}<span className="spacer"/>
      <a className="outline" href={url} download={f.name}><Download size={15}/>下载原件</a>
      {again&&<button className="primary" onClick={()=>{close();again(f)}}><Paperclip size={15}/>再次附加</button>}</>}>
    <div className="form" key={f.id}>
      <div className="fileHeading"><FileBadge file={f}/><div><b aria-live="polite">{f.name}</b><small>{fileSize(f.size)}{text?' · '+text.split(/\r?\n/).length+' 行 · '+text.length.toLocaleString()+' 字符':''}{dimensions&&' · '+dimensions}</small></div>
        {dimensions&&<button className="textBtn" onClick={()=>zoom(!original)}>
          {original?<><ZoomOut size={15}/>适应窗口</>:<><ZoomIn size={15}/>原始尺寸</>}
        </button>}
      </div>
      <ErrorLine error={error}/>
      {f.kind==='text'&&!error&&(text?<pre tabIndex={0}>{text}</pre>:<LoaderCircle className="spin"/>)}
      {f.kind==='image'&&!error&&<div className={'imageCanvas'+(original?' original':'')} tabIndex={original?0:undefined}>
        <img src={preview} alt={f.name} draggable={false} onClick={()=>zoom(!original)}
          onLoad={e=>measure(e.currentTarget.naturalWidth+' × '+e.currentTarget.naturalHeight)}
          onError={()=>fail('无法预览图片，请检查原件。')}/>
      </div>}
      {['pdf','office'].includes(f.kind)&&<div className="filePlaceholder"><FileBadge file={f}/>
        <b>下载后可在本机打开</b><small>文档会以原始文件格式发送给所选模型。</small></div>}
    </div>
  </Modal>
}

function FileFace({f,view}:{f:Attachment,view:()=>void}){
  return <button className="fileFace" onClick={view} title={'查看附件 '+f.name}>
    {f.kind==='image'?<img className="fileThumb" loading="lazy" src={fileUrl(f)+'?preview=true'} alt=""/>:<FileBadge file={f}/>}
    <span><b dir="auto">{f.name}</b><small>{f.name.split('.').at(-1)?.toUpperCase()} · {fileSize(f.size)}</small></span>
  </button>
}

type LibraryFile=Attachment&{title:string,last_used:number,uses:number,scope?:FileScope}
type LibraryPage={items:LibraryFile[],more:boolean}
export function FileLibrary({d,close,boot}:{d:DraftControls,close:()=>void,boot:Boot}){
  const [q,search]=useState('')
  const [offset,next]=useState(0)
  const [page,set]=useState<LibraryPage>({items:[],more:false})
  const [pending,loading]=useState(true)
  const [error,fail]=useState('')
  const [viewer,preview]=useState<Attachment>()
  const [selected,choose]=useState<LibraryFile[]>([])
  const remaining=boot.uploads.count-d.files.length
  const inDraft=new Set(d.files.map(f=>f.ready?.id))
  const ids=new Set(selected.map(f=>f.id))
  const size=[...d.files,...selected].reduce((n,f)=>n+f.size,0)
  const text=[...d.files,...selected].reduce((n,f)=>n+(f.kind==='text'?f.size:0),0)
  const tooLarge=size>boot.uploads.total||text>boot.uploads.text_total
  useEffect(()=>{
    let active=true
    loading(true);fail('')
    const timer=setTimeout(()=>{
      api<LibraryPage>('/files?q='+encodeURIComponent(q)+'&offset='+offset).then(result=>{
        if(active)set(prev=>offset?{...result,items:[...prev.items,...result.items]}:result)
      }).catch(e=>{if(active)fail(msg(e))}).finally(()=>{if(active)loading(false)})
    },120)
    return ()=>{active=false;clearTimeout(timer)}
  },[q,offset])
  function attach(){
    const scope=selected.some(f=>f.scope==='roots')?'roots':'all'
    const files=selected.map(({id,name,kind,mime,size})=>({id,name,kind,mime,size}))
    if(d.reuse(files,scope))close()
  }
  return <Modal title="历史附件" icon={<FolderOpen/>} close={close} width={610} styleName="historyFiles"
    footer={<><small>{d.files.length+selected.length} / {boot.uploads.count} 个 · {fileSize(size)}</small>
      <span className="spacer"/><button className="outline" onClick={close}>取消</button>
      <button className="primary" disabled={!selected.length||tooLarge} onClick={attach}>附加所选{selected.length?' ('+selected.length+')':''}</button></>}>
    <div className="form">
      <div className="fileSearch"><Search size={16}/><input autoFocus placeholder="按文件名搜索" value={q} onChange={e=>{
        search(e.target.value);next(0);set({items:[],more:false})
      }}/></div>
      <small>从当前账号的历史对话中选取文件。点击文件名可预览，添加到输入框后再发送。</small>
      <ErrorLine error={error||(tooLarge?'附件合计超过限制，请减少所选文件。':'')}/>
      <div className="libraryList">
        {page.items.map(f=>{
          const included=inDraft.has(f.id)
          return <div className={'libraryRow'+(ids.has(f.id)?' picked':'')} key={f.id}>
            <label><input type="checkbox" aria-label={'选择附件 '+f.name} checked={included||ids.has(f.id)}
              disabled={included||!ids.has(f.id)&&selected.length>=remaining}
              onChange={e=>choose(e.target.checked?[...selected,f]:selected.filter(v=>v.id!==f.id))}/></label>
            <FileFace f={f} view={()=>preview(f)}/>
            <div className="libraryOrigin"><b title={f.title}>{f.title}</b><small>{included?'已在输入框':date(f.last_used)}</small></div>
          </div>
        })}
        {pending?<div className="libraryEmpty"><LoaderCircle size={20} className="spin"/>正在读取附件…</div>:
          !page.items.length&&!error?<div className="libraryEmpty"><FolderOpen size={30}/>{q?'未找到匹配文件':'这里会显示已发送的文件'}</div>:
          page.more&&<button className="textBtn" onClick={()=>next(page.items.length)}>加载更多</button>}
      </div>
    </div>
    {viewer&&<FilePreview file={viewer} files={page.items} close={()=>preview(undefined)}/>}
  </Modal>
}

export function SavedFiles({t,reuse}:{t?:Trace,reuse?:(files:Attachment[],scope?:FileScope)=>void}){
  const [viewer,view]=useState<Attachment>()
  const files=t?.attachments
  if(!files?.length)return null
  return <div className="savedFiles">
    <div className="fileGrid">{files.map(f=><div key={f.id} className="fileCard"><FileFace f={f} view={()=>view(f)}/></div>)}</div>
    {reuse&&<button className="reuseFiles" onClick={()=>reuse(files,t?.file_scope)}><Paperclip size={13}/>再次附加{files.length>1?'全部':''}</button>}
    {viewer&&<FilePreview file={viewer} files={files} close={()=>view(undefined)} again={reuse?item=>reuse([item],t?.file_scope):undefined}/>}
  </div>
}

export function FileScopeControl({boot,files,scope,change,disabled=false}:{boot:Boot,files:{kind:FileKind,name:string}[],scope:FileScope,change:(v:FileScope)=>void,disabled?:boolean}){
  const [show,expand]=useState(false)
  if(!files.length)return null
  const {targets,problem}=fileRoutes(boot,files,scope)
  const canChoose=boot.config.nodes.some(n=>n.depends?.length)
  const label=targets.length?targets.length+' 个节点接收原件':'不向模型发送原件'
  return <>
    <div className="fileRouting">
      {canChoose&&<div className="scopeSwitch" role="group" aria-label="附件发送范围">
        {(['all','roots'] as const).map(s=><button key={s} disabled={disabled} aria-pressed={s===scope}
          onClick={()=>change(s)}>{s==='all'?'全部节点':'仅首层'}</button>)}
      </div>}
      <button className="routeDetails" title="查看附件接收范围" onClick={()=>expand(true)}>
        {problem?<AlertCircle size={14}/>:targets.length?<Route size={14}/>:<ShieldCheck size={14}/>}
        {problem?'检查发送范围':label}</button>
    </div>
    <ErrorLine error={problem}/>
    {show&&<Modal title="附件接收范围" icon={<Route/>} width={540} close={()=>expand(false)}
      footer={<button className="primary" onClick={()=>expand(false)}>知道了</button>}>
      <div className="form">
        <b>{files.length} 个附件 · {label}</b>
        {!!targets.length&&<div className="recipientList">{targets.map(n=><div key={n.id}>
          {n.issue?<AlertCircle size={16} className="danger"/>:<Check size={16}/>}
          <div><b>{n.id} · {n.model}</b><small>{n.label} · {n.url}</small></div></div>)}</div>}
        <p className="muted">{targets.length?'发送时，以上每次模型请求都会携带原件，重试也会再次发送。下游节点和后续对话仍可能收到回答中引用的资料。':'演示节点不会分析原件。没有收到原件的模型仍可能看到上游回答中的资料。'}</p>
        <p className="muted">已有附件随历史对话保存在本机。普通追问不会再次发送原件，需要时点击「再次附加」。未发送的文件暂存 24 小时。</p>
        <ErrorLine error={problem}/>
      </div>
    </Modal>}
  </>
}

function Uploading({f,retry}:{f:PendingFile,retry:()=>void}){
  return <>
    <div className="fileFace" role="status" title={f.error||f.name}>
      <span className="fileBadge">{f.error?<AlertCircle size={18}/>:<LoaderCircle size={18} className="spin"/>}</span>
      <span><b>{f.name}</b><small>{f.error||'暂存到本机 '+f.progress+'%'}</small></span>
    </div>
    {!f.error&&<progress value={f.progress} max={100} aria-label={f.name+' 上传进度'}/>}
    {f.error&&f.file&&<button className="icon" title={'重试上传 '+f.name} onClick={retry}><RefreshCw size={14}/></button>}
  </>
}

export function FileTray({boot,d,disabled}:{boot:Boot,d:DraftControls,disabled:boolean}){
  const [viewer,view]=useState<Attachment>()
  if(!d.files.length)return null
  const failure=d.files.find(f=>f.error)
  return <div className="fileTray">
    <div className="fileGrid">{d.files.map(f=>
      <div className={'fileCard'+(f.error?' failed':'')} key={f.key}>
        {f.ready?<FileFace f={f.ready} view={()=>view(f.ready)}/>:<Uploading f={f} retry={()=>d.retry(f)}/>}
        <button className="icon" disabled={disabled} title={'移除附件 '+f.name} onClick={()=>d.remove(f)}><X size={15}/></button>
      </div>)}</div>
    {failure&&<ErrorLine error={failure.name+' · '+failure.error}/>}
    <FileScopeControl boot={boot} files={d.files} scope={d.scope} change={d.changeScope} disabled={disabled}/>
    {viewer&&<FilePreview file={viewer} files={d.files.flatMap(f=>f.ready?[f.ready]:[])} close={()=>view(undefined)}/>}
  </div>
}

export function DropZone({boot}:{boot:Boot}){
  const o=boot.uploads
  return <div className="dropOverlay"><UploadCloud size={34}/><b>松开鼠标添加附件</b>
    <span>文本、代码、图片、PDF 和 Office 文档</span>
    <small>最多 {o.count} 个 · 每个 {fileSize(o.file)} 以内 · 文本每个 {fileSize(o.text)} 以内 · 合计 {fileSize(o.total)}</small></div>
}
