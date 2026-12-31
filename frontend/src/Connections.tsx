import {useState} from 'react'
import {Cable, Check, DownloadCloud, KeyRound, LoaderCircle, Plus, Radio, Trash2} from 'lucide-react'
import {api,applyModel,clone,modelList,msg,type Boot,type Provider,type Save,type Secrets} from './core'
import {ErrorLine, Modal, SaveButton, Switch} from './ui'

const defaults={
  openai:{url:'https://api.openai.com/v1',label:'OpenAI 兼容',models:['gpt-4o-mini']},
  responses:{url:'https://api.openai.com/v1',label:'OpenAI Responses',models:['gpt-4o-mini']},
  anthropic:{url:'https://api.anthropic.com/v1',label:'Anthropic',models:[]},
  ollama:{url:'http://127.0.0.1:11434',label:'Ollama',models:[],allow_http:true},
  demo:{url:'',label:'本地演示',models:['Star Demo']}
}

const endpoints={openai:'/chat/completions',responses:'/responses',anthropic:'/messages',ollama:'/api/chat',demo:''}

export default function Connections({boot,save,close}:{boot:Boot,save:Save,close:()=>void}){
  const [c,set]=useState(()=>clone(boot.config))
  const [revision]=useState(boot.revision)
  const initial=Object.keys(c.providers).find(k=>c.providers[k].kind!=='demo')||Object.keys(c.providers)[0]
  const [name,select]=useState(initial)
  const [edits,setEdits]=useState(()=>new Map<string,string>())
  const model=edits.get(name)??modelList(c,name)[0]??''
  const [secrets,keys]=useState<Secrets>({})
  const [busy,loading]=useState('')
  const [error,fail]=useState('')
  const [info,hint]=useState('')
  const [use,assign]=useState(false)
  const [remove,confirm]=useState(false)
  const p=c.providers[name]
  const demo=p.kind==='demo'
  const protocol=p.kind||'openai'
  const base=(p.url||'').replace(/\/+$/,'')
  const url=protocol==='responses'&&base.endsWith('/responses')?base:base+endpoints[protocol]
  const saved=boot.config.providers[name]
  const changed=saved&&((saved.kind||'openai')!==protocol||saved.url?.replace(/\/+$/,'')!==base)
  const secret=secrets[name]
  function change(value:string){
    setEdits(old=>new Map(old).set(name,value));hint('');fail('')
  }
  function patch(v:Partial<Provider>,replace=false){
    const provider=replace?v:{...p,...v}
    set({...c,providers:{...c.providers,[name]:provider}})
    hint('');fail('')
  }
  function choose(k:string){
    if(k===name)return
    select(k);assign(false);fail('');hint('');confirm(false)
  }
  function add(){
    const k='api_'+Date.now().toString(36)
    const v:Provider={kind:'openai',...defaults.openai}
    set({...c,providers:{...c.providers,[k]:v}})
    select(k);assign(true);fail('');hint('');confirm(false)
  }
  async function check(action:'list'|'test'){
    fail('');hint('');loading(action)
    try{
      if(action==='test'&&!model.trim())throw Error('请输入用于测试的模型名。')
      const res=await api('/check',{name,provider:p,key:secret?.key,model:action==='test'?model.trim():''})
      if(action==='list'){
        if(!res.models.length)throw Error('没有获取到模型，请手动填写。')
        patch({models:res.models})
        change(res.models.includes(model)?model:res.models[0])
      }
      hint((action==='list'?'已获取 '+res.models.length+' 个模型':'模型响应正常')+' · '+res.ms+' ms')
    }catch(e){fail(msg(e))}finally{loading('')}
  }
  async function commit(){
    loading('save');fail('')
    try{
      const next=clone(c)
      const m=model.trim()
      if(use&&!m)throw Error('请先填写模型名。')
      for(const [id,value] of new Map(edits).set(name,m)){
        const provider=next.providers[id], selected=value.trim()
        if(provider&&selected)provider.models=Array.from(new Set([selected,...(provider.models||[])]))
      }
      await save(use?applyModel(next,name,m):next,secrets,revision)
      close()
    }catch(e){fail(msg(e))}finally{loading('')}
  }
  function drop(){
    const next=clone(c)
    if(Object.values(c.roles).some(n=>n.provider===name)||c.nodes.some(n=>n.provider===name)){
      fail('仍有角色或节点使用该连接，请先切换模型并保存。');return
    }
    delete next.providers[name]
    const rest={...secrets};delete rest[name];keys(rest)
    set(next);choose(Object.keys(next.providers)[0])
  }
  return <Modal title="模型连接" icon={<Cable/>} close={()=>{if(!busy)close()}} width={826} styleName="connections"
    footer={<><button className="outline" disabled={!!busy} onClick={close}>取消</button>
      <SaveButton text={use?'保存并应用到全部节点':'保存连接'} busy={busy==='save'} disabled={!!busy} onClick={commit}/></>}>
    <div className="connectSplit"><div className="connectMenu">
      {Object.entries(c.providers).map(([k,v])=><button key={k} disabled={!!busy} className={k===name?'active':''} onClick={()=>choose(k)}>
        <Radio size={16}/><span>{v.label||k}</span></button>)}
      <button className="textBtn" disabled={!!busy} onClick={add}><Plus size={16}/>添加连接</button>
    </div>
    <fieldset className="form" key={name} disabled={!!busy}>
      <div className="row"><b>{p.label||name}</b>{!demo&&Object.keys(c.providers).length>1&&
        <button className="textBtn danger" onClick={()=>remove?drop():confirm(true)} disabled={!!busy}>
          <Trash2 size={14}/>{remove?'确认移除':'移除'}</button>}</div>
      {demo?<div className="box"><p>离线演示可体验并行、汇总和流式渲染，不会发送网络请求，也不会生成真实 AI 回答。</p>
        <button className="primary" onClick={add}><Plus size={16}/>添加真实模型</button></div>:
        <>
          <div className="grid2">
            <label>连接名称<input value={p.label??name} onChange={e=>patch({label:e.target.value})}/></label>
            <label>接口协议<select value={p.kind||'openai'} onChange={e=>{
              const kind=e.target.value as keyof typeof defaults
              if(['openai','responses'].includes(protocol)&&['openai','responses'].includes(kind)){
                const previous=defaults[protocol].label
                patch({kind,label:p.label===previous?defaults[kind].label:p.label,
                  url:base.replace(/\/(chat\/completions|responses)$/,'')})
              }else{
                patch({kind,...defaults[kind]},true);change(defaults[kind].models[0]||'')
              }
              const reset={...secrets};delete reset[name];keys(reset)
            }}><option value="openai">OpenAI · Chat Completions</option><option value="responses">OpenAI Responses</option><option value="anthropic">Anthropic</option><option value="ollama">Ollama</option></select></label>
          </div>
          <label>API 基础地址<input type="url" value={p.url||''} onChange={e=>{
            patch({url:e.target.value.trim(),allow_http:false})
            if(secret?.key){const v={...secrets};delete v[name];keys(v)}
          }}/></label>
          <div className="endpointPreview">
            <div><b>POST</b><code>{url}</code></div>
            <small>{protocol==='responses'?'文本、图片、PDF 和 Office 文档 · store 关闭':
              protocol==='ollama'?'文本和图片':'文本、图片和 PDF'} · 以模型能力为准</small>
          </div>
          {p.url?.startsWith('http:')&&<Switch label="允许使用明文 HTTP（仅建议本地服务）" on={!!p.allow_http} change={allow_http=>patch({allow_http})}/>}
          <label><span><KeyRound size={14}/> API 密钥 · {secret?.key?'待保存':changed?'地址或协议已变更':boot.keys[name]||'未填写'}</span>
            <input type="password" autoComplete="off" value={secret?.key??''} placeholder={changed?'请重新输入此连接的密钥':'留空保持原密钥，本地服务可不填'}
              onChange={e=>{hint('');fail('');keys({...secrets,[name]:{remember:secret?.remember??false,key:e.target.value}})}}/></label>
          <div className="row">
            {boot.remember&&<Switch label="用 Windows 加密记住密钥" on={!!secret?.remember}
              change={v=>{if(!secret?.key){fail('请先输入要保存的密钥。');return} keys({...secrets,[name]:{...secret,remember:v}})}}/>}
            <button className="textBtn" onClick={()=>{keys({...secrets,[name]:{key:'',remember:false}});hint('保存后将清除此密钥')}}>清除密钥</button>
          </div>
          <label>模型 ID<input value={model} list="models" placeholder="手动输入或获取模型列表" onChange={e=>change(e.target.value)}/>
            <datalist id="models">{modelList(c,name).map(m=><option key={m} value={m}/>)}</datalist></label>
          {(p.models||[]).length>1&&<select aria-label="选择模型" value={p.models?.includes(model)?model:''} onChange={e=>change(e.target.value)}>
            <option value="" disabled>从已获取的模型中选择</option>
            {p.models!.map(m=><option key={m}>{m}</option>)}</select>}
          <div className="row tests"><button className="outline" onClick={()=>check('list')} disabled={!!busy}>
            {busy==='list'?<LoaderCircle size={15} className="spin"/>:<DownloadCloud size={15}/>}获取模型</button>
            <button className="outline" onClick={()=>check('test')} disabled={!!busy} title="会向选定模型发送一条测试请求，可能产生费用">
              {busy==='test'?<LoaderCircle size={15} className="spin"/>:<Radio size={15}/>}测试连接</button>
            <Switch label="流式" on={p.stream!==false} change={stream=>patch({stream})}/></div>
          <details><summary>高级连接参数</summary>
            <div className="grid2">{(['timeout','retries','concurrency'] as const).map((k,i)=>
              <label key={k}>{['超时（秒）','失败重试','并发上限'][i]}<input type="number" placeholder="继承全局" value={p[k]??''}
                onChange={e=>patch({[k]:e.target.value===''?undefined:Number(e.target.value)})}/></label>)}
              <label>环境变量名<input value={p.key_env||''} onChange={e=>patch({key_env:e.target.value})}/></label>
            </div>
            <p className="muted">使用环境变量时，需在账号目录的 env.json 中将变量名绑定到该 API 地址。修改地址后须重新输入密钥。</p>
          </details>
        </>}
      <Switch on={use} change={assign} label="把当前模型应用到所有节点与角色（覆盖单独选型）"/>
      <ErrorLine error={error}/>{info&&<div className="success"><Check size={15}/>{info}</div>}
    </fieldset></div>
  </Modal>
}

