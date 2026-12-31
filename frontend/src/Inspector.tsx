import {useEffect,useState} from 'react'
import {Activity, Clock3, Columns3, GitFork, PencilLine, UserRound, X, ChevronRight, SlidersHorizontal, Paperclip} from 'lucide-react'
import {names, levels, stepTitle, elapsed, effective, traceSteps, nodeStatus, type Config, type Trace, type Step} from './core'
import {Glyph,Status} from './ui'

type Props={
  config:Config, trace?:Trace, running:boolean, close:()=>void, edit:(id?:string)=>void,
  inspect:(id:string)=>void, reset:()=>void, compare:(t:Trace)=>void, returnToLive:boolean
}

export default function Inspector({config:c,trace,running,close,edit,inspect,reset,compare,returnToLive}:Props){
  const [,tick]=useState(0)
  useEffect(()=>{
    if(running){
      const timer=setInterval(()=>tick(v=>v+1),150)
      return ()=>clearInterval(timer)
    }
  },[running])
  const t=trace?.nodes?trace:undefined
  const nodes=t?traceSteps(t):c.nodes
  const outputs=t?t.outputs:c.outputs
  const rows=levels(nodes)
  const completed=nodes.filter(n=>t?.nodes[n.id]?.status==='ok').length
  const active=nodes.filter(n=>t?.nodes[n.id]?.status==='running').length
  const cols=Math.max(...rows.map(g=>g.length),3)
  const w=cols*87+8
  const h=rows.length*95+45
  const xy:Record<string,number[]>={}
  rows.forEach((g,idx)=>g.forEach((n,i)=>xy[n.id]=[w/2+87*(i-(g.length-1)/2),96+idx*95]))
  const path=(from:number[],to:number[])=>{
    const mid=(from[1]+to[1])/2
    return 'M'+from[0]+' '+from[1]+' C '+from[0]+' '+mid+' '+to[0]+' '+mid+' '+to[0]+' '+to[1]
  }
  function choose(id:string){
    if(t)inspect(id);else edit(id)
  }
  const final=(n:Step)=>outputs.includes(n.id)
  return <aside className="inspector">
    <header><Activity size={18}/><b>运行面板</b><span className="spacer"/>
      <button className="icon" onClick={close} title="收起运行面板"><X size={17}/></button>
    </header>
    <div className="insBody">
      <div className="subhead"><b>{names[t?.preset||c.workflow.preset]}</b>
        {t&&!running?<button className="textBtn" onClick={reset}>{returnToLive?'返回实时进度':'查看当前配置'}</button>:
          <button className="icon" title="编辑架构" onClick={()=>edit()}><PencilLine size={15}/></button>}</div>
      <div className="flow dots">
        <div className="diagram" style={{width:w,height:h}}>
          <svg width={w} height={h} aria-hidden>
            {nodes.map(n=>{
              const [x,y]=xy[n.id]
            const state=t?nodeStatus(t.nodes[n.id]):''
              return (n.depends?.length?n.depends:['']).map(dep=>{
                const [px,py]=dep?xy[dep]:[w/2,22]
                return <path d={path([px,py+21],[x,y-22])} key={n.id+':'+dep}
                  className={state} fill="none" strokeWidth="1.4" stroke="#c1bdde"/>
              })
            })}
          </svg>
          <div className="source" style={{left:w/2}}><UserRound size={14}/>用户输入</div>
          {nodes.map((n,i)=>{
            const [x,y]=xy[n.id]
            const one=rows.find(g=>g.includes(n))!.length===1
            const label=stepTitle(n,nodes)
            return <button key={n.id} title={label} onClick={()=>choose(n.id)}
              className={'miniNode '+(final(n)?'output ':'')+(one?'single ':'')+(t?nodeStatus(t.nodes[n.id]):'')}
              style={{left:x,top:y}}>
              <Glyph index={i} final={final(n)} size={one?24:23}/>
              <span>{label.replace('独立回答','回答')}</span>
            </button>
          })}
        </div>
      </div>
      <div className="subhead nodeTitle"><b>节点状态</b><span className="count">{completed} / {nodes.length}</span>
        {t&&nodes.length>1&&<><span className="spacer"/><button className="textBtn" onClick={()=>compare(t)}><Columns3 size={14}/>对比节点</button></>}
      </div>
      <div className="nodeList">
        {nodes.map((n,i)=>{
          const res=t?.nodes[n.id]
          return <button className="nodeItem" key={n.id} onClick={()=>choose(n.id)}>
            <Glyph index={i} final={final(n)} size={33}/>
            <span className="nodeInfo"><b>{stepTitle(n,nodes)}</b>
              <small>{!!res?.file_count&&<span className="nodePaperclip" title={'配置了 '+res.file_count+' 个附件'}><Paperclip size={11}/>{res.file_count}</span>}{res?.model||effective(c,n).model}</small></span>
            <span className="nodeState"><Status value={res?nodeStatus(res):'waiting'}/>
              {res?.started_at&&<small>{elapsed(res.started_at,res.finished_at)}</small>}</span>
            <ChevronRight size={14}/>
          </button>
        })}
      </div>
    </div>
    <footer>
      <button onClick={()=>edit()} className="outline"><SlidersHorizontal size={15}/>编辑架构</button>
      <div className="stats"><span><GitFork size={14}/>{running?active+' 个并发中':'并发上限 '+(c.runtime.concurrency||4)}</span>
        <span><Clock3 size={14}/>{t?elapsed(t.started_at,t.finished_at):'0.0s'}</span></div>
    </footer>
  </aside>
}

