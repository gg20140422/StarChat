import {useState} from 'react'
import {Columns3, Download} from 'lucide-react'
import {date, elapsed, exportFile, names, nodeStatus, statusLabel, type NodeAction, type Result, type Trace} from './core'
import {NodeActions} from './Replay'
import {Markdown} from './Markdown'
import {CopyButton, ErrorLine, Glyph, Modal, Status} from './ui'

function report(t:Trace, rows:Result[]){
  const sections=rows.map(n=>[
    '## '+(n.stage||n.node)+' · '+n.node,
    n.provider+' / '+n.model+' · '+statusLabel[nodeStatus(n)],
    n.error,n.answer
  ].filter(Boolean).join('\n\n'))
  return ['# '+names[t.preset]+' · 节点对比',t.question,...sections].join('\n\n')
}

export default function Compare({t,close,act}:{t:Trace,close:()=>void,act?:NodeAction}){
  const nodes=Object.values(t.nodes)
  const [ids,select]=useState(()=>nodes.slice(0,3).map(n=>n.node))
  const rows=ids.map(id=>t.nodes[id])
  const completed=nodes.filter(n=>n.status==='ok').length
  function choose(index:number,id:string){
    const next=ids.slice()
    const other=next.indexOf(id)
    if(other!==-1)next[other]=ids[index]
    next[index]=id
    select(next)
  }
  return <Modal title="节点对比" icon={<Columns3/>} close={close} width={ids.length===3?1220:920}
    styleName="compare" extra={<span className="muted">{completed} / {nodes.length} 已完成</span>}
    footer={<>
      <span className="muted">{names[t.preset]} · {date(t.started_at)}</span>
      <span className="spacer"/>
      <button className="outline" onClick={()=>exportFile('StarChat-compare-'+Math.floor(t.started_at)+'.md',report(t,rows))}>
        <Download size={15}/>导出对比</button>
    </>}>
    <div className="compareQuestion">{t.question}</div>
    <div className="compareGrid">
      {rows.map((n,i)=><section className="compareColumn" key={i}>
        <div className="compareHead">
          <div className="row">
            <Glyph index={nodes.indexOf(n)} final={t.outputs.includes(n.node)} size={32}/>
            <select aria-label={'对比节点 '+(i+1)} value={n.node} onChange={e=>choose(i,e.target.value)}>
              {nodes.map(item=><option key={item.node} value={item.node}>
                {item.stage||item.role} · {item.node}{t.outputs.includes(item.node)?'（输出）':''}
              </option>)}
            </select>
          </div>
          <div className="row"><b title={n.model}>{n.model}</b><Status value={nodeStatus(n)}/></div>
          <div className="row"><small>{n.provider} · {n.role}{n.file_count?' · 附件 '+n.file_count:''}</small>
            {n.finished_at&&<small>{elapsed(n.started_at,n.finished_at)}</small>}</div>
        </div>
        <div className="compareText" key={n.node} tabIndex={0} aria-label={n.node+' 的输出'}>
          <ErrorLine error={n.error}/>
          {n.answer?<Markdown text={n.answer}/>:!n.error&&<span className="muted">{
            n.status==='waiting'?'正在等待上游结果或并发名额':n.status==='running'?'等待首段输出…':'暂无输出'
          }</span>}
        </div>
        <div className="compareFoot">
          <div className="row"><small>{n.answer.length} 字符 · 尝试 {n.attempts} 次{n.usage?.total_tokens!==undefined?' · '+n.usage.total_tokens.toLocaleString()+' tokens':''}</small>
            {n.answer&&<CopyButton text={n.answer} label/>}</div>
          <NodeActions t={t} n={n} act={act}/>
        </div>
      </section>)}
    </div>
  </Modal>
}
