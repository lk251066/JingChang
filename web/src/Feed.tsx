import { ChevronRight, ArrowUpRight, ArrowRight, CircleCheck, Check, Clock, Copy, MessageSquarePlus, Search, X, CircleAlert, History, SlidersHorizontal, Play, ArrowUp, ChevronDown, Bot, ChevronUp } from 'lucide-react'
import {fmt,stamp,ready,statusLabel,type State,type Activity,type Model} from './model'
import type {Asset} from './types'
import { LiveTask,ProductionPanel } from './ProductionPanel'
import { groupSteps,taskId,type Production } from './production'
import { Dialog } from './Parts'
import { useState,useEffect,useRef } from 'react'

const links=[['批次','batch','查看逐镜计划'],['导演提案','direction','查看导演提案'],['视觉报告','vision','查看视觉对比'],['选片报告','selection','查看选片依据']]
function RecordLink({e,pid,detail=false}:{e:Activity;pid:string;detail?:boolean}){
 const link=links.find(([field])=>/^[a-f0-9]{32}$/.test(e.params[field]||''))
 if(!link)return null
 const [field,key,title]=link
 return <a className={detail?'minor':'entry-task'} href={'/?'+new URLSearchParams({project:pid,[key]:e.params[field]})}>{title}{detail?<ArrowUpRight/>:<ChevronRight size={12}/>}</a>
}

function label(e:Activity,state:State){
 const job=e.stage==='生成'&&state.jobs.find(j=>j.id===taskId(e))
 return job?statusLabel[job.status]||e.status:e.job&&e.status==='待确认'&&Date.now()/1000-e.created>300?'未提交':e.status
}
function shortDate(n:number){
 const d=new Date(n*1000)
 return d.toDateString()===new Date().toDateString()?stamp(n).slice(-5):stamp(n)
}
type FlowProps={
 data?:Production;models:Model[];openRef:(i:number)=>void;queue:(id?:string)=>void
 copy:(text:string)=>void;reuse:(e:Activity)=>void;focus:()=>void;tab:number;tabSet:(n:number)=>void;state:State;events:Activity[];follow:boolean;toggle:()=>void;detail:(e:Activity)=>void;select:(a:Asset)=>void;note:()=>void;online:boolean;stage:string;setStage:(v:string)=>void;stages:string[];active?:Asset;newCount:number;jump:(id:string,t:number)=>void;latest:()=>void}
export function Flow({data,models,openRef,queue,copy,reuse,focus,tab,tabSet,state,events,follow,toggle,detail,select,note,online,stage,setStage,stages,active,newCount,jump,latest}:FlowProps){
 const [q,Q]=useState(''),[search,S]=useState(false),[expanded,expand]=useState<number[]>([])
 const [filtering,setFilter]=useState(false)
 const ref=useRef<HTMLDivElement>(null)
 const [away,setAway]=useState(false)
 const top=()=>{if(ref.current)ref.current.scrollTop=0;setAway(false)}
 useEffect(()=>{if(follow&&!away&&!tab&&!q&&!filtering)top()},[events[0]?.seq,follow])
 useEffect(()=>{top();setFilter(false)},[stage,q,tab])
 useEffect(()=>{if(tab===1)top()},[active?.id])
 useEffect(()=>{
  const clear=(e:KeyboardEvent)=>{if(e.key==='Escape'&&!document.querySelector('[role="dialog"]')){if(filtering)setFilter(false);else if(search){S(false);Q('')}}}
  window.addEventListener('keydown',clear)
  return()=>window.removeEventListener('keydown',clear)
 },[filtering,search])
 const related=data?.related??[]
 const filtered=(tab===1?related:events).filter(e=>!q.trim()||[e.actor,e.title,e.stage,e.note,e.text,Object.values(e.params).join(' ')].join(' ').toLowerCase().includes(q.trim().toLowerCase()))
 const groups=groupSteps(filtered)
 const get=(id:string)=>state.assets.find(a=>a.id===id)
 const jobs=ready(state),pending=jobs.length
 const overview=tab===1&&data&&!search
 const last=state.events[0]
 const [expired,expire]=useState<number>()
 useEffect(()=>{
  if(last?.status!=='待确认'||!last.job)return
  const wait=Math.max(0,(last.created+300)*1000-Date.now())
  const id=window.setTimeout(()=>expire(last.seq),wait+50)
  return()=>clearTimeout(id)
 },[last?.seq])
 const lastTask=last&&state.jobs.find(j=>j.id===taskId(last))
 const ongoing=last&&['进行中','失败','待确认','待核查'].includes(last.status)&&
  expired!==last.seq&&label(last,state)!=='未提交'&&!(last.job&&lastTask?.status==='completed')?last:undefined
 const live=!online?'连接中断':state.paused?'生成已暂停':pending?pending+' 个生成中':'已同步'
 return <aside className="flow">
  <div className="feed-title">
   <button onClick={()=>tabSet(1)} aria-pressed={tab===1} disabled={!active}>{active?.kind==='video'?'本片详情':'素材详情'}</button>
   <button onClick={()=>tabSet(0)} aria-label="制作动态" aria-pressed={tab===0}>制作动态<i className={'flow-indicator'+(!online||state.paused?' warn':'')} title={live}/></button>
   <div className="space"/>
   <button className={'ico '+(search?'lit':'')} onClick={()=>{S(!search);Q('')}} title="搜索记录"><Search/></button>
   <button className="ico" onClick={note} title="添加批注"><MessageSquarePlus/></button>
  </div>
  <LiveTask jobs={jobs} online={online} queue={queue} detail={e=>lastTask&&['failed','unknown'].includes(lastTask.status)?queue(lastTask.id):detail(e)} work={ongoing}/>
  {search&&<label className="jc-search"><Search size={16}/><input autoFocus value={q} onChange={e=>Q(e.target.value)} placeholder={tab===1?"搜索相关步骤和提示词":"搜索全部制作记录"}/><button onClick={()=>{Q('');S(false)}}><X size={14}/></button></label>}
  {tab===0&&<div className="feed-top">
   <button className={'stage-filter'+(stage?' lit':'')} onClick={()=>setFilter(!filtering)}><SlidersHorizontal size={14}/>{stage||'全部阶段'}<ChevronDown size={13}/></button>
   <div className="space"/><span className={'live '+(!online||state.paused?'off':'')}><i/>{live}</span>
   {filtering&&<><div className="popback" onClick={()=>setFilter(false)}/><div className="jc-menu stage-menu">{['',...stages].map(s=><button key={s} onClick={()=>{setStage(s);setFilter(false)}}><span>{s||'全部阶段'}</span><small>{state.events.filter(e=>!s||e.stage===s).length}</small>{s===stage&&<Check size={14}/>}</button>)}</div></>}
  </div>}
  {!!newCount&&<button className="new-result" onClick={()=>{latest();tabSet(1);S(false);Q('');top()}}><ArrowUp size={14}/>查看 {newCount} 份新产物</button>}
  <div className="feed-scroll" ref={ref} onScroll={e=>setAway(e.currentTarget.scrollTop>50)} data-browsing={away||search||(!overview&&!!expanded.length)}>
   {overview?<ProductionPanel key={data.a.id} {...{data,models,detail,openRef,queue,copy,reuse,focus,note,jump}}/>:<>
   {groups.map(([e,...prior],idx)=>{
    const curr=label(e,state),isDone=['完成','采用','已完成'].includes(curr)
    const bad=['失败','待确认','待核查'].includes(curr)
    const job=e.stage==='生成'?state.jobs.find(j=>j.id===taskId(e)):undefined
    const outputs=(e.outputs.length?e.outputs:job?.results||[]).map(get).filter(Boolean) as Asset[],shown=outputs.slice(0,3)
    const agent=e.actor==='Codex',isOpen=expanded.includes(e.seq)
    const ts=Number(e.params['定位秒']),canJump=isFinite(ts)&&get(e.inputs[0])?.kind==='video'
    return <article key={e.seq} className={'entry'+(idx===0&&!tab?' latest':'')+(bad?' attention':'')}>
     <div className="entry-rail"><div className="feed-avatar">{agent?<Bot/>:isDone?<Check/>:bad?<CircleAlert/>:<History/>}</div></div>
     <div className="entry-content">
      <div className="row-meta"><b>{e.actor}</b><span>·</span><span>{e.stage}</span><time title={stamp(e.created)}>{shortDate(e.created)}</time></div>
      <button className="entry-main" title="打开步骤详情" onClick={()=>detail(e)}>
       <strong>{e.title}</strong>
       {e.note&&<p>{e.note}</p>}
      </button>
      {canJump&&<button className="jump-to" onClick={()=>jump(e.inputs[0],ts)}><Play size={11}/>{e.params['时间码']||fmt(ts,true)}</button>}
      <RecordLink e={e} pid={state.project.id}/>
      {job&&<button className="entry-task" onClick={()=>queue(job.id)}>{job.message||statusLabel[job.status]}<ChevronRight size={12}/></button>}
      {shown.length>0&&<div className="entry-outputs">{shown.map((a,i)=><button key={a.id+i} className={active?.id===a.id?'viewing':''} onClick={()=>select(a)} title={a.name}><img src={a.thumb} alt={a.name} style={{objectPosition:a.height>a.width?'50% 12%':'center'}}/>{a.kind==='video'&&<span><Play size={9} fill="white"/></span>}</button>)}{outputs.length>3&&<button onClick={()=>detail(e)}>+{outputs.length-3}</button>}</div>}
      <div className="entry-actions">
       <span className={'status '+(isDone?'done':bad?'bad':'')}>{isDone?<CircleCheck/>:bad?<CircleAlert/>:<Clock/>}{curr}</span>
       {prior.length>0&&<button className="history-button" onClick={()=>expand(isOpen?expanded.filter(s=>s!==e.seq):[...expanded,e.seq])}>{prior.length} 次更新 {isOpen?<ChevronUp/>:<ChevronDown/>}</button>}
       <div className="space"/><button onClick={()=>detail(e)}>{e.text?'查看原文':'详情'}<ChevronRight/></button>
      </div>
      {isOpen&&<div className="history-steps">{prior.map(p=><button key={p.seq} onClick={()=>detail(p)}><time>{shortDate(p.created)}</time>{p.title!==e.title?p.title:p.note||p.status}</button>)}</div>}
     </div>
    </article>
   })}
   {!groups.length&&<div className="quiet">{q?'没有匹配的记录':'暂无制作记录'}</div>}
   </>}
  </div>
  <footer>
   <button className={'follow'+(follow?' enabled':'')} role="switch" aria-checked={follow} title="在空闲时切换到最新产物，不打断当前播放" onClick={()=>{toggle();if(!follow){tabSet(0);top()}}}><i/>跟随最新产物</button>
   <div className="space"/>
   {away?<button onClick={top}>回到顶部 <ArrowUp size={13}/></button>:<span>{overview?'相关记录 '+filtered.length:filtered.length+' 条记录'}</span>}
  </footer>
 </aside>
}
export function Detail({event:e,state,close,select,reuse,toast}:{event:Activity;state:State;close:()=>void;select:(a:Asset)=>void;reuse:()=>void;toast:(s:string)=>void}){
 const job=state.jobs.find(j=>j.id===taskId(e))
 const group=(ids:string[],title:string)=>ids.length?<><h4>{title}</h4><div className="asset-refs">{ids.map((id,i)=>{const a=state.assets.find(x=>x.id===id);return a?<button key={id+i} onClick={()=>select(a)}><img src={a.thumb}/><span>{a.name}</span><ArrowUpRight size={15}/></button>:null})}</div></>:null
 return <Dialog title={e.title} close={close} wide><div className="row-meta"><span>{e.actor} · {e.stage} · {job&&e.stage==='生成'?statusLabel[job.status]:e.status}</span><time>{stamp(e.created)}</time></div>
 <RecordLink e={e} pid={state.project.id} detail/>
 {e.note&&<p className="big-note">{e.note}</p>}
 {job&&<p className="dim">{job.message} · {job.id}</p>}
 {!!Object.keys(e.params).length&&<div className="detail-params">{Object.entries(e.params).map(([k,v])=><div key={k}><small>{k}</small>{v}</div>)}</div>}
 {group(e.inputs,'输入素材')}{group(e.outputs,'本步产物')}
 {e.text&&<><h4>保存的原文</h4><pre className="excerpt">{e.text}</pre><div className="dialog-foot jc-line"><button className="minor" onClick={()=>navigator.clipboard.writeText(e.text).then(()=>toast('已复制原文'))}><Copy/>复制</button><button className="primary" onClick={reuse}><ArrowRight/>带到生成工坊</button></div></>}
 </Dialog>
}
