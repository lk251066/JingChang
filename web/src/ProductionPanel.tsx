import {useEffect,useRef,useState,Fragment} from 'react'
import {
 ArrowUpRight,Check,ChevronDown,ChevronRight,ChevronUp,CircleAlert,Copy,History,
 LoaderCircle,MessageSquarePlus,RotateCcw,Scan,ChevronLeft,
} from 'lucide-react'
import {Dialog} from './Parts'
import {fmt,providers,stamp,statusLabel,type Activity,type Job,type Model} from './model'
import {groupSteps,taskId,type Production} from './production'
import type {Asset} from './types'
import './production.css'

export function ReferenceViewer({list,index,close,choose}:{
 list:Asset[];index:number;close:()=>void;choose:(a:Asset)=>void
}){
 const [i,set]=useState(index)
 const a=list[i]
 const cycle=(d:number)=>set(x=>(x+d+list.length)%list.length)
 useEffect(()=>{
  function nav(e:KeyboardEvent){
   if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault();cycle(e.key==='ArrowRight'?1:-1)}
  }
  window.addEventListener('keydown',nav)
  return()=>window.removeEventListener('keydown',nav)
 },[list.length])
 if(!a)return null
 return <Dialog title={'输入素材   '+(i+1)+' / '+list.length+'　'+a.name} close={close} wide>
  <div className="ref-screen">
   {a.kind==='image'?<img alt={a.name} src={a.url}/>:<video src={a.url} controls/>}
   {list.length>1&&<><button className="ico" title="上一份输入" onClick={()=>cycle(-1)}><ChevronLeft/></button>
   <button className="ico" title="下一份输入" onClick={()=>cycle(1)}><ChevronRight/></button></>}
  </div>
  <div className="ref-foot"><span>{a.width} × {a.height}</span><div className="space"/>
   <button className="minor" onClick={()=>choose(a)}>在现场打开<ArrowUpRight/></button>
  </div>
 </Dialog>
}

export function LiveTask({jobs,online,queue,work,detail}:{jobs:Job[];online:boolean;queue:(id?:string)=>void;work?:Activity;detail:(e:Activity)=>void}){
 const job=jobs[0]
 if(!online)return <div className="progress-note offline" role="status"><CircleAlert size={15}/>与镜场断开，正在重连。以下是上次同步的内容。</div>
 if(!job){
  if(!work)return null
  if(work.status!=='进行中')return <button className="progress-note attention" onClick={()=>detail(work)} title={work.note||work.title}>
    <CircleAlert size={15}/><span>{work.status} · {work.title}</span><ChevronRight size={15}/>
   </button>
  return <button className="progress-note" onClick={()=>detail(work)}><LoaderCircle size={14} className="spin"/>
   <span>{work.stage}中 · {work.title}</span><ChevronRight size={15}/></button>
 }
 const known=job.progress>5
 return <button className="production-live" onClick={()=>queue(job.id)} title="打开阶段记录，百分比按工作流阶段计算">
  <span><LoaderCircle size={15} className="spin"/><b>{job.status==='submitting'?'提交中':job.status==='running'?'进行中':statusLabel[job.status]} · {job.label}</b>{jobs.length>1&&<small>另有 {jobs.length-1} 项</small>}<ChevronRight size={15}/></span>
  <span aria-live="polite"><em>{job.message||statusLabel[job.status]}</em>{known&&<strong>阶段进度 {job.progress}%</strong>}</span>
  <progress aria-label="生成阶段进度" max={100} value={known?job.progress:undefined}/>
 </button>
}

type Props={
 data:Production;models:Model[];detail:(e:Activity)=>void;openRef:(i:number)=>void
 queue:(id?:string)=>void;copy:(text:string)=>void;reuse:(e:Activity)=>void
 note:()=>void;jump:(id:string,t:number)=>void;focus:()=>void
}

export function ProductionPanel({data,models,detail,openRef,queue,copy,reuse,note,jump,focus}:Props){
 const {a,inputs,prompt,job,origin,delivery,reviews,related}=data
 const [full,setFull]=useState(false)
 const [all,showAll]=useState(false)
 const [params,showParams]=useState(false)
 const [many,setMany]=useState(false)
 const [track,openTrack]=useState<number>()
 const model=models.find(m=>m.id===(job?.spec.model||origin?.params['模型']))
 const video=a.kind==='video'
 const mode=model?.reference_mode?'多图参考':model?.kind==='video'&&inputs.length?(inputs.length>1?'首尾帧':'首帧'):''
 const mediaType=mode||((inputs.length>0&&inputs.every(x=>x.kind==='image'))?'参考图':'输入素材')
 const device=providers[job?.provider||model?.provider||'']
 const rawLabel=job?.label||origin?.title||a.source||a.name
 const label=rawLabel.split(' · ')[0]
 const info=[device,job?.spec.resolution||origin?.params['清晰度'],job?.spec.ratio||origin?.params['画幅'],video&&fmt(Math.round(a.duration))]
 const props=info.filter(Boolean).join(' · ')
 const primary=job?rawLabel:origin?.params['模型']?rawLabel:(a.source||a.category)
 const details=Object.entries(origin?.params??{}).filter(([k])=>k!=='任务')
 const chronological=groupSteps(related).reverse()
 const summary=reviews.length===0&&(delivery?.note||origin?.note)
 const promptRef=useRef<HTMLDivElement>(null)
 const toggled=()=>{if(full)promptRef.current?.scrollIntoView({block:'nearest'});else focus();setFull(!full)}
 return <div className="production-info">
  <section className="prod-summary">
   <div className="prod-heading">
    <button className="prod-model" title={rawLabel} onClick={()=>{showParams(!params);focus()}} aria-expanded={params}>
     <strong>{job?label:primary}</strong><ChevronDown size={14}/>
    </button>
    <div className="space"/>
    {delivery||job?.status==='completed'?<span className="prod-done"><Check size={13}/>{delivery?'已交付':'已收片'}</span>
      :<span className="prod-meta">{a.category}</span>}
   </div>
   <div className="prod-data">
    <span>{props||[a.width+' × '+a.height,stamp(a.created)].join(' · ')}</span>
    {job&&<button onClick={()=>queue(job.id)} title="查看任务、费用与进度"><History size={13}/>任务</button>}
   </div>
   {params&&<dl className="prod-spec">
    <dt>素材名</dt><dd>{a.name}</dd>
    <dt>添加时间</dt><dd>{stamp(a.created)}</dd>
    <dt>像素尺寸</dt><dd>{a.width} × {a.height}</dd>
    {video&&<><dt>帧率</dt><dd>{+a.fps.toFixed(2)} fps</dd></>}
    {details.map(([k,v])=><Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>)}
    {job&&<><dt>任务号</dt><dd><button title="复制任务号" onClick={()=>copy(job.id)}>{job.id} <Copy size={11}/></button></dd></>}
   </dl>}
  </section>

  {inputs.length>0&&<section>
   <div className="prod-heading"><b>{mediaType}</b><small>{inputs.length}</small><div className="space"/>
    {inputs.length>2&&<button className="prod-link" onClick={()=>{setMany(!many);focus()}}>{many?'收起':'展开全部'}<ChevronDown size={13}/></button>}
   </div>
   <div className="prod-inputs">
    {inputs.slice(0,many?undefined:2).map((asset,i)=>
     <button key={asset.id+i} title={'预览原件 · '+asset.name} onClick={()=>openRef(i)}>
      <img src={asset.thumb} alt={asset.name} style={{objectPosition:asset.height>asset.width?'50% 1%':'center'}}/>
      <span>{mode==='首尾帧'?(i?'尾帧':'首帧'):String(i+1).padStart(2,'0')}</span><Scan size={15}/>
      <strong>{asset.name}</strong>
     </button>)}
   </div>
  </section>}
  {!!prompt&&<section className="prod-prompt">
   <div ref={promptRef} className="prod-heading"><b>{origin?.stage==='生成'||job?'生成提示词':'原文'}</b><small>{prompt.length} 字</small>
    <div className="space"/>
    <button className="prod-icon" title="复制完整原文" aria-label="复制完整原文" onClick={()=>copy(prompt)}><Copy/></button>
    {model&&origin&&job&&<button className="prod-link" title="带入模型、输入和提示词，仅建立草稿" onClick={()=>reuse(origin)}><RotateCcw size={13}/>复用</button>}
   </div>
   <div className={'prod-excerpt'+(full?' is-open':'')}>
    <span>{prompt}</span>
    {(prompt.length>42||prompt.includes('\n'))&&<button onClick={toggled} aria-expanded={full}><em>{full?'收起提示词':'展开全文'}{full?<ChevronUp size={13}/>:<ChevronDown size={13}/>}</em></button>}
   </div>
  </section>}
  {!!reviews.length&&<section className="prod-reviews">
   <div className="prod-heading"><b>审片意见</b><small>{reviews.length}</small><div className="space"/>
    <button className="prod-link" onClick={note}><MessageSquarePlus size={14}/>批注</button>
   </div>
   {reviews.slice(0,all?undefined:2).map(({event,parts,at})=>
    <div key={event.seq} className="prod-review">
     <button className="prod-review-name" onClick={()=>detail(event)} title={event.title}><span>{event.actor}</span>
      <strong>{event.title}</strong><ArrowUpRight size={13}/></button>
     <p>{at!==undefined&&<button className="prod-time" onClick={()=>jump(a.id,at)}>{fmt(at,true)}</button>}
      {parts.map(({time,text},i)=>time!==undefined?
       <button className="prod-time" key={i} onClick={()=>jump(a.id,time)} title={'定位到 '+fmt(time,true)}>{text}</button>:text)}
     </p>
    </div>)}
   {reviews.length>2&&<button className="prod-link" onClick={()=>{showAll(!all);focus()}}>{all?'收起':'再看 '+(reviews.length-2)+' 条'}</button>}
  </section>}
  {summary&&<section className="prod-summary-note">
    <div className="prod-heading"><b>{delivery?.note?'交付':origin?.stage||'作品'}说明</b></div><p>{summary}</p>
  </section>}
  {!!chronological.length&&<section className="prod-path">
   <div className="prod-heading"><b>相关步骤</b><small>{related.length} 条记录</small></div>
   {chronological.map(([e,...prior])=>
    <div key={e.seq} className="prod-step">
     <div><span>{e.stage}</span>
      <button onClick={()=>detail(e)} title={e.title}><strong>{e.title}</strong><ArrowUpRight size={13}/></button>
      {prior.length?<button title="展开步骤记录" aria-expanded={track===e.seq} onClick={()=>{openTrack(track===e.seq?undefined:e.seq);focus()}}>{prior.length+1} <ChevronDown size={12}/></button>:<time>{stamp(e.created).slice(-5)}</time>}
     </div>
     {track===e.seq&&<div className="prod-history">{[...prior].reverse().map(p=><button key={p.seq} onClick={()=>detail(p)}><time>{stamp(p.created).slice(-5)}</time>{p.title}</button>)}</div>}
    </div>)}
  </section>}
 </div>
}
