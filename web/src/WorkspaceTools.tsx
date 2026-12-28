import { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, ArrowUpRight, BookmarkCheck, Check, ChevronLeft, ChevronRight, Clapperboard, CornerDownLeft, Dot, FileText, Film, Image as Picture, Layers, LayoutGrid, ListFilter, Search, Upload, X } from 'lucide-react'
import { Card } from './Parts'
import type { Asset } from './types'
import type { State, Activity } from './model'
import { fmt } from './model'

export function Shelf({assets,selected,picks,choose,library,upload,stage,reset}:{
 assets:Asset[];selected?:Asset;picks:string[];choose:(a:Asset)=>void;library:()=>void;upload:()=>void;stage:string;reset:()=>void
}){
 const [filter,change]=useState('全部'),[edges,edge]=useState([false,false])
 const track=useRef<HTMLDivElement>(null)
 const filtered=assets.filter(a=>filter==='全部'||(filter==='视频'&&a.kind==='video')||(filter==='图片'&&a.kind==='image')||(filter==='已采用'&&picks.includes(a.id)))
 const update=()=>{const v=track.current;if(v)edge([v.scrollLeft>2,v.scrollWidth-v.clientWidth-v.scrollLeft>2])}
 useEffect(()=>{
   if(!track.current)return
   const obs=new ResizeObserver(update)
   obs.observe(track.current);update()
   return()=>obs.disconnect()
 },[filtered.length])
 useEffect(()=>{change('全部')},[stage])
 useEffect(()=>{
  const v=track.current;if(!v)return
  const a=v.querySelector<HTMLElement>('.jc-card.focus')
  if(!a){v.scrollLeft=0;return}
  const p=a.getBoundingClientRect(),b=v.getBoundingClientRect()
  if(p.left<b.left||p.right>b.right)v.scrollBy({left:p.left-b.left-(b.width-p.width)/2,behavior:'smooth'})
 },[filter,selected?.id,stage])
 const shift=(n:number)=>track.current?.scrollBy({left:n*(track.current.clientWidth*.82),behavior:'smooth'})
 return <section className="shelf">
  <div className="shelf-head">
   <button className="shelf-name" onClick={stage?reset:library}>{stage?stage+'素材':'项目素材'}<small>{assets.length}</small>{stage?<X size={14}/>:null}</button>
   <div className="shelf-filter">{['全部','视频','图片','已采用'].map(x=><button key={x} aria-pressed={x===filter} onClick={()=>change(x)}>{x}</button>)}</div>
   <div className="space"/>
   <div className="shelf-steps"><button className="ico" title="上一组" disabled={!edges[0]} onClick={()=>shift(-1)}><ChevronLeft/></button><button className="ico" title="下一组" disabled={!edges[1]} onClick={()=>shift(1)}><ChevronRight/></button></div>
   <button className="ico" onClick={upload} title="导入素材"><Upload/></button>
   <button className="ico" onClick={library} title="展开素材库"><LayoutGrid/></button>
  </div>
  <div className="shelf-reel" ref={track} onScroll={update} onWheel={e=>{
   if(e.deltaY&&Math.abs(e.deltaY)>Math.abs(e.deltaX)&&e.currentTarget.scrollWidth>e.currentTarget.clientWidth)e.currentTarget.scrollLeft+=e.deltaY
  }}>
   {filtered.map(a=><Card key={a.id} a={a} choose={choose} picked={picks.includes(a.id)} selected={a.id===selected?.id}/>)}
   {!filtered.length&&<div className="shelf-none">{filter==='已采用'?'还没有标为采用的素材':stage?'这一步还没有素材':'还没有'+(filter==='全部'?'素材':filter)}<button onClick={stage?reset:filter!=='全部'?()=>change('全部'):upload}>{stage||filter!=='全部'?'显示全部':'导入素材'}</button></div>}
  </div>
 </section>
}

type Hit={type:string;name:string;detail:string;thumb?:string;trigger:()=>void}
export function Finder({state,close,open,choose,detail,go}:{
 state:State;close:()=>void;open:(s:string)=>void;choose:(a:Asset)=>void;detail:(e:Activity)=>void;go:(i:number)=>void
}){
 const [q,Q]=useState(''),[index,I]=useState(0)
 const box=useRef<HTMLDivElement>(null)
 const term=q.trim().toLowerCase()
 const commands:Hit[]=['制作现场','生成工坊','分镜画布','提示词库','对比审片','批量制片','AI 导演','智能选片'].map((name,i)=>({name,type:'前往',detail:'',trigger:()=>go(i)}))
 for(const [id,name] of [['cut','打开剪辑台'],['mix','打开混音台'],['proof','预演 · 动态分镜'],['queue','查看任务队列'],['settings','管理模型连接'],['library','浏览项目素材'],['projects','切换项目']])commands.push({name,type:'操作',detail:'',trigger:()=>open(id)})
 const has=(s:string)=>s.toLowerCase().includes(term)
 const assets=state.assets.filter(a=>has(a.name+' '+a.category)).map(a=>({name:a.name,type:a.category,detail:a.kind==='video'?fmt(a.duration):a.width+' × '+a.height,thumb:a.thumb,trigger:()=>choose(a)}))
 const events=state.events.filter(e=>has(e.title+' '+e.note+' '+e.text+' '+e.stage+' '+e.actor)).map(e=>({name:e.title,type:e.stage,detail:e.actor,trigger:()=>detail(e)}))
 const hits:Hit[]=term?[...assets,...commands.filter(c=>has(c.name)),...events]:[...commands.slice(0,5),...assets.slice(0,4),...commands.slice(5)]
 useEffect(()=>{box.current?.querySelector('[aria-selected=true]')?.scrollIntoView({block:'nearest'})},[index])
 const run=(x?:Hit)=>{if(x){close();x.trigger()}}
 return <div className="jc-veil find-veil" onMouseDown={e=>{if(e.target===e.currentTarget)close()}}>
  <div className="quick-find" role="dialog" aria-label="搜索与快捷操作" onKeyDown={e=>{
   if(e.key==='Enter'&&!e.nativeEvent.isComposing){e.preventDefault();run(hits[index])}
   if(['ArrowDown','ArrowUp'].includes(e.key)&&hits.length){e.preventDefault();I((index+(e.key==='ArrowUp'?-1:1)+hits.length)%hits.length)}
   if(e.key==='Tab'){e.preventDefault();box.current?.parentElement?.querySelector('input')?.focus()}
  }}>
   <label><Search size={19}/><input autoFocus placeholder="搜索素材、制作记录或操作" value={q} onChange={e=>{Q(e.target.value);I(0)}}/><button onClick={close}>Esc</button></label>
   <div className="quick-result" role="listbox" ref={box}>
    {hits.map((x,i)=><button role="option" key={i} onPointerMove={()=>I(i)} aria-selected={index===i} onClick={()=>run(x)}>{x.thumb?<img src={x.thumb}/>:x.detail?<FileText/>:<ArrowUpRight/>}<span>{x.name}</span><small>{x.type}</small>{x.detail&&<small>{x.detail}</small>}</button>)}
    {!hits.length&&<p className="quiet">没有匹配的内容</p>}
   </div>
   <footer><ArrowUp/><ArrowDown/>选择 <CornerDownLeft/>打开</footer>
  </div>
 </div>
}
