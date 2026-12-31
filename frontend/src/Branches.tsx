import {useEffect, useMemo, useState} from 'react'
import {ArrowUpRight, Download, GitBranch, LoaderCircle, Diff, Paperclip} from 'lucide-react'
import {changes} from './changes'
import {api, date, exportFile, msg, nodeStatus, statusLabel, type Chat, type Origin, type Turn} from './core'
import {Markdown} from './Markdown'
import {CopyButton, ErrorLine, Modal, Status} from './ui'

const labels={edit:'编辑问题',rerun:'局部重跑',retry:'续跑未完成',adopt:'采纳回答'}
type Link={parent:Chat,child:Chat,origin:Origin}
type Pair={parent:Turn,child?:Turn}

export function related(chats:Chat[],id:string){
  if(!id)return []
  const links:Link[]=[]
  const current=chats.find(c=>c.id===id)
  if(!current)return []
  const parent=chats.find(c=>c.id===current.origin?.parent)
  if(parent&&current.origin)links.push({child:current,parent,origin:current.origin})
  for(const child of chats){
    if(child.origin?.parent===id)links.push({parent:current,child,origin:child.origin})
  }
  return links
}

function version(label:string,chat:Chat,t:Turn|undefined,id:string){
  const node=id?t?.trace.nodes?.[id]:undefined
  const content=node?node.answer:t?.answer
  const error=node?node.error:t?.trace.error
  const state=node?nodeStatus(node):t?.status
  const info=node?node.provider+' / '+node.model:t?date(t.created):''
  const text=content||error||(chat.running?'正在生成分支回答…':'这一轮暂无回答。')
  return {chat,label,t,content,info,state,error,text}
}

function PairView({pair,link,id,change,choose}:{pair:Pair,link:Link,id:string,change:(s:string)=>void,choose:(s:string)=>void}){
  const {parent,child}=pair
  const common=Object.keys(parent.trace.nodes||{}).filter(n=>Object.hasOwn(child?.trace.nodes||{},n))
  const key=common.includes(id)?id:''
  const rows=[version('原对话',link.parent,parent,key),version('新分支',link.child,child,key)]
  const same=!!rows[0].content&&rows[0].content===rows[1].content
  const note=child?.trace.action?.instruction
  const attachments=rows.map(r=>r.t?.trace.attachments||[])
  const [show,toggle]=useState(false)
  const a=rows[0].content,b=rows[1].content
  const diff=useMemo(()=>show&&a&&b&&a!==b?changes(a,b):undefined,[show,a,b])
  return <>
    <div className="branchTools">
      <select aria-label="对照内容" value={key} onChange={e=>change(e.target.value)}>
        <option value="">本轮回答</option>
        {common.map(n=><option key={n} value={n}>节点 · {n}</option>)}
      </select>
      {same&&<span className="identical">两份正文相同</span>}
      {!same&&a&&b&&<button className="diffToggle" aria-pressed={show} onClick={()=>toggle(v=>!v)}>
        <Diff size={14}/>{show?'查看排版':'标出差异'}
      </button>}
      <span className="spacer"/>
      <button className="textBtn" onClick={()=>exportFile('StarChat-branch-'+link.child.id.slice(0,8)+'.md',[
        '# 分支对照 · '+(key||'本轮回答'),note&&'补充要求 · '+note,
        ...rows.map(r=>['## '+r.label+' · '+r.chat.title,r.t?.question,r.info,r.state&&statusLabel[r.state],r.text]
          .filter(Boolean).join('\n\n'))].filter(Boolean).join('\n\n'))}><Download size={14}/>导出对照</button>
    </div>
    {note&&<div className="branchNote">补充要求 · {note}</div>}
    {diff?.coarse&&<div className="branchNote">部分内容较长，按整段标记变化。</div>}
    <div className="compareGrid branchGrid">
      {rows.map((r,i)=><section className="compareColumn" key={r.label}>
        <div className="compareHead">
          <div className="row"><b>{r.label}</b>{r.state&&<Status value={r.state}/>}</div>
          <div className="row"><small title={r.chat.title}>{r.chat.title}</small>{r.info&&<small>{r.info}</small>}</div>
        </div>
        <div className="compareText" key={key} tabIndex={0} aria-label={r.label+'内容'}>
          {r.t&&<div className="replayQuestion">{r.t.question}</div>}
          {!!attachments[i].length&&<div className="branchFileList">{attachments[i].map(f=>{
            const unique=child&&!attachments[1-i].some(v=>v.id===f.id)
            return <span key={f.id} className={unique?(i?'added':'removed'):''}>
              <Paperclip size={12}/>{unique?(i?'新增 · ':'移除 · '):''}{f.name}</span>
          })}</div>}
          <ErrorLine error={r.error}/>
          {diff?<>
            <small className={i?'added':'removed'}>{i?'＋ 新增':'− 删除'} {diff.sides[i].reduce((total,part)=>
              total+(part.changed?Array.from(part.text).length:0),0)} 字符</small>
            <div className="wordDiff">{diff.sides[i].map((part,k)=>!part.changed?part.text:
              i?<ins key={k}>{part.text}</ins>:<del key={k}>{part.text}</del>)}</div>
          </>:r.content?<Markdown text={r.content}/>:!r.error&&<span className="muted">{r.text}</span>}
        </div>
        <div className="compareFoot row">
          <button className="textBtn" onClick={()=>choose(r.chat.id)}><ArrowUpRight size={15}/>打开{r.label}</button>
          {r.content&&<CopyButton label text={r.content}/>}
        </div>
      </section>)}
    </div>
  </>
}

export default function Branches({links,current,choose,close}:{links:Link[],current:string,choose:(id:string)=>void,close:()=>void}){
  const [target,select]=useState('')
  const [node,change]=useState('')
  const [state,set]=useState<{id:string,pair?:Pair,error?:string}>()
  const link=links.find(l=>l.child.id===target)||links[0]
  const child=link?.child
  const id=child?.id
  useEffect(()=>{
    if(!id)return
    let active=true
    api<Pair>('/chats/'+id+'/fork').then(pair=>{if(active)set({id,pair})}).catch(e=>{if(active)set({id,error:msg(e)})})
    return ()=>{active=false}
  },[id,child?.updated,child?.running])
  return <Modal title="分支对照" icon={<GitBranch/>} width={990} styleName="branches" close={close}>
    {!link?<div className="form">关联对话已删除。</div>:<>
      <div className="branchSelect"><select aria-label="选择关联分支" value={id} onChange={e=>{select(e.target.value);change('')}}>
        {links.map(({child:c,parent,origin:o},i)=><option key={c.id} value={c.id}>
          {i+1}. {current===c.id?'原对话':'分支'} · 第 {o.position} 轮 · {labels[o.kind]} {o.node} · {current===c.id?parent.title:c.title} · {date(c.updated)}
        </option>)}
      </select></div>
      {state?.id!==id?<div className="form"><LoaderCircle className="spin"/></div>:state.pair?
        <PairView key={id} pair={state.pair} link={link} id={node} change={change} choose={choose}/>:
        <div className="form"><ErrorLine error={state.error}/></div>}
    </>}
  </Modal>
}
