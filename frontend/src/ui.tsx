import {useEffect, useId, useRef, useState, type DragEvent, type ReactNode} from 'react'
import {Check, Copy, LoaderCircle, X, Sparkles, Box, Layers, Triangle, Orbit, Hexagon, CircleDashed, CopyCheck} from 'lucide-react'
import {statusLabel} from './core'

export function Mark({size=32}:{size?:number}){
  return <img src="/star.svg" alt="" width={size} height={size}/>
}

export function Sky(){
  return <svg className="sky" viewBox="0 0 620 164" aria-hidden="true">
    <defs>
      <linearGradient id="wave" x1="0" x2="1">
        <stop stopColor="#ae91ff" stopOpacity="0"/><stop offset=".26" stopColor="#a57bff"/>
        <stop offset=".55" stopColor="#7965ff"/><stop offset=".77" stopColor="#739fff"/>
        <stop offset="1" stopColor="#81bcff" stopOpacity="0"/>
      </linearGradient>
      <linearGradient id="gem" x1=".15" y1="0" x2=".88" y2="1">
        <stop stopColor="#afa1ff"/><stop offset=".45" stopColor="#885dff"/>
        <stop offset=".8" stopColor="#513cf1"/><stop offset="1" stopColor="#699bff"/>
      </linearGradient>
      <linearGradient id="light" x2=".9" y2="1"><stop stopColor="#c3b9ff"/><stop offset="1" stopColor="#6b95ff"/></linearGradient>
      <radialGradient id="glow"><stop stopColor="#ddd4ff" stopOpacity=".85"/><stop offset="1" stopColor="#ede8ff" stopOpacity="0"/></radialGradient>
      <path id="star" d="M0-46 C7-15 15-7 45 0 C15 7 7 15 0 46 C-7 15-15 7-45 0 C-15-7-7-15 0-46Z"/>
    </defs>
    <ellipse cx="311" cy="81" rx="153" ry="83" fill="url(#glow)"/>
    {Array.from({length:26},(_,i)=><path key={i} d={'M 0 '+(96+i*.75)+' C 118 '+(94-i*2.5)+' 130 '+(47+i*4.7)+' 227 '+(89+i*.4)+' S 360 '+(135-i*1.3)+' 429 '+(87-i*.84)+' S 540 '+(94+i*1.85)+' 620 '+(88-i*.55)}
      stroke="url(#wave)" opacity={.14+i*.003} fill="none" strokeWidth=".84"/>)}
    <g transform="translate(304 77)" fill="url(#gem)">
      <use href="#star"/>
      <path d="M0-46C-5-6-8-3-45 0C-15-7-7-15 0-46" fill="#ffffff" opacity=".35"/>
    </g>
    <use href="#star" transform="translate(349 44) scale(.39)" fill="url(#light)"/>
    <use href="#star" transform="translate(349 111) scale(.19)" fill="#8d7cff"/>
    <use href="#star" transform="translate(248 57) scale(.15)" fill="#af90fb"/>
    {[[216,32,2],[407,60,2.2],[163,110,1.8],[382,128,1.3],[264,120,2],[451,44,1.5],[184,55,1.2],[370,67,1.2]].map(([x,y,r])=>
      <circle key={x} cx={x} cy={y} r={r} fill="#a99afa"/>)}
  </svg>
}

export function Glyph({index,final=false,size=32}:{index:number,final?:boolean,size?:number}){
  const Icon=final?Sparkles:[Box,Layers,Triangle,Orbit,Hexagon][index%5]
  return <span className={'glyph tone'+(final?'F':index%5)} style={{width:size,height:size}}>
    <Icon size={Math.round(size*.58)} strokeWidth={1.85}/></span>
}
export function Status({value}:{value:string}){
  return <span className={'state '+value}>{value==='running'||value==='retrying'?<LoaderCircle size={12} className="spin"/>:
    value==='ok'?<Check size={13}/>:value==='reused'?<CopyCheck size={13}/>:value==='waiting'?<CircleDashed size={12}/>:null}{statusLabel[value]}</span>
}
export function Modal({title,icon,close,children,width=500,footer,extra,styleName=''}:{
  title:string,icon?:ReactNode,close:()=>void,children:ReactNode,width?:number|string,
  footer?:ReactNode,extra?:ReactNode,styleName?:string
}){
  const ref=useRef<HTMLDialogElement>(null)
  const titleId=useId()
  useEffect(()=>{
    const el=ref.current!
    el.showModal()
    return ()=>el.close()
  },[])
  // A dialog can be nested inside the main composer. Keep file drops in
  // the topmost dialog, including when its own drop handler accepted them.
  function containFiles(e:DragEvent){
    if(e.dataTransfer.types.includes('Files')){e.preventDefault();e.stopPropagation()}
  }
  return <dialog ref={ref} style={{width}} aria-labelledby={titleId} className={styleName}
    onDragOver={containFiles} onDrop={containFiles}
    onCancel={e=>{e.stopPropagation();e.preventDefault();close()}} onMouseDown={e=>{
      if(e.target===ref.current){
        const b=ref.current.getBoundingClientRect()
        if(e.clientX<b.left||e.clientX>b.right||e.clientY<b.top||e.clientY>b.bottom)close()
      }
    }}>
    <div className="modalHead">{icon}<h2 id={titleId}>{title}</h2>{extra}
      <button className="icon" onClick={close} aria-label="关闭"><X size={19}/></button></div>
    <div className="modalBody">{children}</div>
    {footer&&<div className="modalFoot">{footer}</div>}
  </dialog>
}
export function CopyButton({text,label=false}:{text:string,label?:boolean}){
  const [state,set]=useState('复制')
  const timer=useRef(0)
  useEffect(()=>()=>clearTimeout(timer.current),[])
  return <button className={label?'textBtn':'icon'} title={state} aria-live="polite" onClick={async()=>{
    try{await navigator.clipboard.writeText(text);set('已复制')}
    catch{set('复制失败')}
    clearTimeout(timer.current);timer.current=window.setTimeout(()=>set('复制'),1600)
  }}>{state==='已复制'?<Check size={15}/>:state==='复制失败'?<X className="danger" size={15}/>:<Copy size={15}/>}{label&&state}</button>
}
export function ErrorLine({error}:{error?:string}){
  return error?<div role="alert" className="error">{error}</div>:null
}
export function SaveButton({busy,text,onClick,disabled}:{busy:boolean,text:string,onClick:()=>void,disabled?:boolean}){
  return <button className="primary" disabled={disabled||busy} onClick={onClick}>{busy&&<LoaderCircle className="spin" size={15}/>}{text}</button>
}
export function Switch({on,change,label}:{on:boolean,change:(v:boolean)=>void,label:ReactNode}){
  return <label className="switch"><input type="checkbox" checked={on} onChange={e=>change(e.target.checked)}/>{label}</label>
}

