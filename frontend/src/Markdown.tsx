import {memo, useState, type ReactNode} from 'react'
import {Download, WrapText} from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import gfm from 'remark-gfm'
import hljs from 'highlight.js/lib/common'
import 'highlight.js/styles/github.css'
import {CopyButton} from './ui'
import {exportFile} from './core'

const extensions:Record<string,string>={python:'py',javascript:'js',typescript:'ts',ruby:'rb',rust:'rs',
  java:'java',c:'c',cpp:'cpp',go:'go',kotlin:'kt',swift:'swift',csharp:'cs',css:'css',sql:'sql',
  json:'json',yaml:'yaml',markdown:'md',xml:'xml',html:'html',jsx:'jsx',tsx:'tsx',php:'php',
  py:'py',js:'js',ts:'ts',md:'md',sh:'sh',bash:'sh',shell:'sh',powershell:'ps1'}

function Code({className,children}:{className?:string,children?:ReactNode}){
  const [wrap,setWrap]=useState(false)
  const text=String(children).replace(/\n$/,'')
  const lang=(className||'').match(/language-([\w+#-]+)/)?.[1]
  if(!lang&&!String(children).endsWith('\n'))return <code>{children}</code>
  const key=lang?.toLowerCase()||''
  const extension=Object.hasOwn(extensions,key)?extensions[key]:'txt'
  const html=lang&&hljs.getLanguage(lang)&&text.length<80000?hljs.highlight(text,{language:lang}).value:''
  return <div className="code"><div><span>{lang||'text'}</span><div className="codeTools">
    <button className="icon" title="自动换行" aria-pressed={wrap} onClick={()=>setWrap(!wrap)}><WrapText size={15}/></button>
    <button className="icon" title="下载代码" onClick={()=>exportFile('StarChat-code.'+extension,text)}><Download size={15}/></button>
    <CopyButton text={text} label/></div></div>
    <pre tabIndex={0} className={wrap?'wrapped':''}>{html?<code dangerouslySetInnerHTML={{__html:html}}/>:<code>{text}</code>}</pre></div>
}

export const Markdown=memo(function Markdown({text}:{text:string}){
  return <div className="md"><ReactMarkdown remarkPlugins={[gfm]}
    components={{pre:({children})=><>{children}</>,code:Code,
      table:({children})=><div className="tableScroll"><table>{children}</table></div>,
      img:({alt})=><span>[图片 · {alt}]</span>,
      a:({children,href})=>href&&/^https?:\/\//i.test(href)?
        <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>:<span>{children}</span>}}>
      {text}
  </ReactMarkdown></div>
})

