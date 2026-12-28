import { useEffect,useRef,useState, type ReactNode } from 'react'
import {X, Play, Pause, SkipBack,SkipForward, Volume2, VolumeX,Maximize, Download, Scan, Scissors, ScanLine, ImagePlus, FileVideo2, FileImage, Check, Images, ZoomIn, ZoomOut,ChevronDown,Plus,Search,Upload, Flag, Film, BookOpen, StepForward, StepBack} from 'lucide-react'
import type {Cue} from './production'
import { Link2, History, ArrowLeftRight, Bookmark, CheckCheck, PanelRightClose, PanelRightOpen, Ellipsis, Minimize, ChevronRight, RotateCcw, Clipboard, MessageSquarePlus, PanelTopClose, Focus, CircleCheck } from 'lucide-react'
import type {Asset, FrameRole} from './types'
import {fmt} from './model'
export function Dialog({title,close,children,wide=false}:{title:string;close:()=>void;children:ReactNode;wide?:boolean}){
 const panel=useRef<HTMLElement>(null)
 useEffect(()=>{
  const prior=document.activeElement as HTMLElement
  const el=panel.current;if(!el)return
  if(!el.contains(document.activeElement))el.focus()
  function trap(e:KeyboardEvent){
   if(e.key!=='Tab'||!el?.contains(document.activeElement))return
   const items=Array.from(el.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],input:not(:disabled),select,textarea,[tabindex="0"]')).filter(i=>i.offsetParent)
   if(!items.length)return
   if(e.shiftKey&&(document.activeElement===items[0]||document.activeElement===el)){items.at(-1)?.focus();e.preventDefault()}
   else if(!e.shiftKey&&document.activeElement===items.at(-1)){items[0].focus();e.preventDefault()}
  }
  window.addEventListener('keydown',trap)
  return()=>{window.removeEventListener('keydown',trap);prior?.focus?.({preventScroll:true})}
 },[])
 return <div className="jc-veil" onMouseDown={e=>{if(e.target===e.currentTarget)close()}}><section className={'jc-dialog'+(wide?' wide':'')} ref={panel} role="dialog" tabIndex={-1} aria-modal="true" aria-label={title}><header><b>{title}</b><button className="ico" onClick={close} title="关闭"><X/></button></header><div className="jc-body">{children}</div></section></div>
}
export function Card({a,selected,choose,picked=false}:{a:Asset;selected?:boolean;choose:(a:Asset)=>void;picked?:boolean}){
 return <button className={'jc-card'+(selected?' focus':'')} aria-pressed={!!selected} title={a.name} onClick={()=>choose(a)} draggable onDragStart={e=>{e.dataTransfer.setData('application/jingchang',a.id);e.dataTransfer.effectAllowed='copy'}}>
  <span><img alt={a.name} src={a.thumb} loading="lazy" style={{objectPosition:a.height>a.width?'center 10%':'center'}}/>{a.kind==='video'?<small><Play size={9} fill="currentColor"/>{fmt(Math.round(a.duration))}</small>:<small>{a.category}</small>}{picked&&<i><Check size={12}/></i>}</span><em>{a.kind==='video'?<Film size={13}/>:<FileImage size={13}/>}<span>{a.name}</span></em>
 </button>
}
export function Library({assets,selected,choose,upload,picks,onlyImages=false}:{assets:Asset[];selected?:Asset;choose:(a:Asset)=>void;upload:()=>void;picks:string[];onlyImages?:boolean}){
 const [q,Q]=useState(''),[cat,C]=useState('全部'),[type,setType]=useState('全部'),[order,sort]=useState('项目顺序')
 const list=assets.filter(a=>!onlyImages||a.kind==='image')
 const result=list.filter(a=>(type==='全部'||type==='已采用'&&picks.includes(a.id)||type==='视频'&&a.kind==='video'||type==='图片'&&a.kind==='image')&&(cat==='全部'||cat===a.category)&&a.name.toLowerCase().includes(q.toLowerCase()))
 if(order==='最新优先')result.sort((a,b)=>b.created-a.created)
 if(order==='按名称')result.sort((a,b)=>a.name.localeCompare(b.name,'zh-CN'))
 return <><div className="jc-line libtop"><label className="jc-search"><Search size={16}/><input autoFocus placeholder="搜索名称" value={q} onChange={e=>Q(e.target.value)}/></label><select aria-label="素材分类" value={cat} onChange={e=>C(e.target.value)}>{['全部',...new Set(list.map(a=>a.category))].map(c=><option key={c}>{c==='全部'?'全部分类':c}</option>)}</select><select aria-label="排序方式" value={order} onChange={e=>sort(e.target.value)}>{['项目顺序','最新优先','按名称'].map(x=><option key={x}>{x}</option>)}</select><button className="minor" onClick={upload}><Upload/>导入</button></div>
 <div className="lib-types">{(onlyImages?['全部','已采用']:['全部','视频','图片','已采用']).map(x=><button key={x} aria-pressed={type===x} onClick={()=>setType(x)}>{x}</button>)}<div className="space"/>{result.length} 份素材</div>
 <div className="libgrid">{result.map(a=><Card key={a.id} a={a} choose={choose} selected={a.id===selected?.id} picked={picks.includes(a.id)}/>)}</div>{!result.length&&<div className="quiet">暂无匹配的素材</div>}</>
}
type PlayerProps={
 title?:string;cues?:Cue[];jump?:{id:string;t:number;key:number};copyLink?:(t:number)=>void
 trace:()=>void;a?:Asset;capture:(a:Asset,t:number,role:FrameRole)=>Promise<void>;cut:()=>void
 useImg:(role:FrameRole)=>void;pick:()=>void;open:()=>void;picked:boolean;compare?:(time:number)=>void
 remember:(v:number)=>void;onInteract:()=>void;mark:(time:number)=>void;startAt?:number
}
export function Player({trace,a,title,cues=[],jump,copyLink,capture,cut,useImg,pick,open,picked,compare,onInteract,mark,startAt,remember}:PlayerProps){
 const ref=useRef<HTMLVideoElement>(null),area=useRef<HTMLDivElement>(null),scrub=useRef(false)
 const [time,T]=useState(startAt??a?.focus??0),[playing,P]=useState(false),[mute,M]=useState(false)
 const [rate,R]=useState(1),[zoom,Z]=useState(false),[menu,show]=useState(''),[error,E]=useState(false),[hover,H]=useState<number>(),[fullScreen,fullSet]=useState(false)
 const dur=a?.duration||1,fps=a?.fps||24,percent=Math.min(100,time/dur*100)
 const seek=(v:number)=>{if(ref.current){const t=Math.max(0,Math.min(v,dur));ref.current.currentTime=t;remember(t);T(t)}}
 const pause=()=>ref.current?.pause()
 const goToTime=(t:number)=>{pause();onInteract();seek(t)}
 const tickCount=dur<=10?Math.ceil(dur):dur%5===0&&dur<=50?dur/5:6
 const appliedJump=useRef(jump)
 useEffect(()=>{if(jump&&jump!==appliedJump.current)goToTime(jump.t);appliedJump.current=jump},[jump])
 const toggle=()=>{const v=ref.current;if(!v)return;onInteract();if(!v.paused)v.pause();else{if(v.ended)seek(0);v.play().catch(()=>{})}}
 const move=(n:number)=>{pause();onInteract();seek((ref.current?.currentTime??0)+n/fps)}
 const full=()=>{if(document.fullscreenElement)void document.exitFullscreen();else void area.current?.requestFullscreen()}
 useEffect(()=>{
  if(!playing)return
  let stop=0
  const tick=()=>{if(ref.current)T(ref.current.currentTime);stop=requestAnimationFrame(tick)}
  tick();return()=>cancelAnimationFrame(stop)
 },[playing])
 useEffect(()=>{
   const key=(e:KeyboardEvent)=>{
    if(e.key==='Escape'&&menu){show('');return}
    const target=e.target as HTMLElement
    if(e.defaultPrevented||e.ctrlKey||e.metaKey||e.altKey||target.closest('input,select,textarea,[contenteditable]')||document.querySelector('[role="dialog"],.jc-veil'))return
    if(e.code==='Space'&&(!target.closest('button')||target.closest('.jc-player'))){e.preventDefault();toggle()}
    else if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();move((e.key==='ArrowLeft'?-1:1)*(e.shiftKey?10:1))}
    else if(cues.length&&(e.code==='BracketLeft'||e.code==='BracketRight')){
     e.preventDefault()
     const pos=ref.current?.currentTime??0,next=e.code==='BracketRight'
     const order=next?cues:[...cues].reverse()
     const dest=order.find(c=>next?c.time>pos+.5/fps:c.time<pos-.5/fps)??order[0]
     goToTime(dest.time)
    }
    else if(e.code==='KeyM')M(!mute)
    else if(e.code==='KeyF')full()
   }
   const fs=()=>fullSet(document.fullscreenElement===area.current)
   window.addEventListener('keydown',key);document.addEventListener('fullscreenchange',fs)
   return()=>{window.removeEventListener('keydown',key);document.removeEventListener('fullscreenchange',fs)}
 },[menu,mute,dur,fps,cues])
 if(!a)return <div className="player-empty"><Film/><b>等待第一份素材</b><span>项目里新增的图片和视频会显示在这里</span><button className="minor" onClick={open}><Plus/>导入素材</button></div>
 const vid=a.kind==='video'
 function grab(role:FrameRole,point?:number){pause();show('');if(vid)void capture(a!,point??ref.current?.currentTime??time,role);else useImg(role)}
 const setSpeed=(value:number)=>{if(ref.current)ref.current.playbackRate=value;R(value);show('')}
 return <div className="jc-player" ref={area}>
  <div className="viewer-heading jc-line">
   <button className="viewer-title" title="查看素材来源和用途" onClick={trace}><strong>{title||a.name}</strong><ChevronRight size={15}/></button>
   <div className="size-tags"><span>{a.width} × {a.height}</span>{vid&&<span>{+fps.toFixed(2)} fps</span>}</div>
   <div className="tools">
    {vid&&compare&&<button className="compare-now" title="从当前帧对比两版视频" onClick={()=>{pause();compare(ref.current?.currentTime??time)}}><ArrowLeftRight size={15}/>对比</button>}
    <button className={'ico'+(picked?' lit':'')} title={picked?'取消采用':'标为采用'} onClick={pick}>{picked?<CheckCheck/>:<Bookmark/>}</button>
    {copyLink&&<button className="ico frame-link" title={vid?'复制当前时间点链接':'复制素材链接'} onClick={()=>copyLink(ref.current?.currentTime??time)}><Link2/></button>}
    <a className="ico" href={a.url+'?download=1'} title="下载原文件" download><Download/></a>
    <button className="ico" title="素材详情与溯源" onClick={trace}><History/></button>
   </div>
  </div>
  <div className={'jc-screen'+(zoom?' zoom':'')} onDoubleClick={full}>
   {vid?<video ref={ref} muted={mute} src={a.url} preload="auto" aria-label={a.name} playsInline poster={'/poster/'+a.id} onLoadedMetadata={e=>{e.currentTarget.currentTime=startAt??a.focus??0}} onClick={toggle} onTimeUpdate={e=>{if(e.currentTarget.readyState>0)remember(e.currentTarget.currentTime);if(e.currentTarget.paused)T(e.currentTarget.currentTime)}} onPlay={()=>P(true)} onPause={e=>{P(false);T(e.currentTarget.currentTime)}} onError={()=>E(true)}/>:<img src={a.url} alt={a.name} onError={()=>E(true)} onClick={()=>Z(!zoom)}/>}
   {error&&<div className="media-error">无法预览，可下载原文件查看</div>}
  </div>
  {vid&&<div className="timeline">
   <div className="ruler">{Array.from({length:tickCount+1},(_,i)=><span key={i} style={{left:(100*i/tickCount)+'%'}}>{fmt(dur*i/tickCount)}</span>)}</div>
   <div className="jc-track" style={{backgroundImage:'url("/strip/'+a.id+'")'}} onPointerMove={e=>{const cue=(e.target as Element).closest<HTMLElement>('.timeline-cue')
      if(cue){H(Number(cue.dataset.time)*100/dur);return}
      const r=e.currentTarget.getBoundingClientRect();H(Math.min(100,Math.max(0,(e.clientX-r.left)*100/r.width)))}} onPointerLeave={()=>H(undefined)}>
    <div className="trackshade" style={{left:percent+'%'}}/><div className="needle" style={{left:percent+'%'}}/>
    {hover!==undefined&&<div className="ghost-cursor" style={{left:hover+'%'}}><b style={{transform:'translateX(-'+hover+'%)'}}>{fmt(hover/100*dur,true)}</b></div>}
    {cues.map(c=><button key={c.time} className="timeline-cue" data-time={c.time} aria-label={'审片标记 '+fmt(c.time,true)} title={fmt(c.time,true)+'  '+c.label} style={{left:100*c.time/dur+'%'}} onClick={()=>goToTime(c.time)}><i/></button>)}
    <input aria-label="时间轴" type="range" min={0} max={dur} step={1/fps} value={time}
      onPointerDown={()=>{scrub.current=playing;pause();onInteract()}} onPointerUp={()=>{if(scrub.current)ref.current?.play().catch(()=>{});scrub.current=false}}
      onChange={e=>{seek(Number(e.target.value));onInteract()}}/>
   </div>
  </div>}
  <div className="viewer-control">
  {vid?<><button className="ico frame-btn" onClick={()=>move(-1)} title="上一帧  ←"><StepBack/></button>
   <button title={playing?'暂停  Space':'播放  Space'} className="ico play-btn" onClick={toggle}>{playing?<Pause fill="currentColor"/>:<Play fill="currentColor"/>}</button>
   <button className="ico frame-btn" onClick={()=>move(1)} title="下一帧  →"><StepForward/></button>
   <div className="timeread"><em>{fmt(time,true)}</em><span>/</span>{fmt(dur,true)}</div>
   <button className="ico volume-btn" title={mute?'打开声音  M':'静音  M'} onClick={()=>M(!mute)}>{mute?<VolumeX/>:<Volume2/>}</button>
   <div className="player-menu"><button className="speed" title="播放速度" onClick={()=>show('speed')}>{rate}×</button>{menu==='speed'&&<div className="jc-menu">{[.25,.5,.75,1,1.25,1.5,2].map(s=><button key={s} onClick={()=>setSpeed(s)}>{s}×{s===rate&&<Check size={14}/>}</button>)}</div>}</div>
   </>:<button className="ico fit-btn" onClick={()=>Z(!zoom)}>{zoom?<ZoomOut/>:<ZoomIn/>}{zoom?'适应窗口':'查看原图'}</button>}
   <div className="space"/>
   {menu!==''&&<div className="popback" onClick={()=>show('')}/>}
   <button className="ico mark-at" title="添加批注" onClick={()=>{pause();mark(ref.current?.currentTime??time)}}><MessageSquarePlus/></button>
   <div className="player-menu"><button className="transport-tool" onClick={()=>show('grab')}><ScanLine/>{vid?'截帧':'用作参考'}<ChevronDown size={13}/></button>
   {menu==='grab'&&<div className="jc-menu frame-menu">{vid&&<button onClick={()=>grab('save')}>当前帧存入素材库</button>}<button onClick={()=>grab('first')}>{vid?'当前画面设为首帧':'设为首帧'}</button><button onClick={()=>grab('last')}>{vid?'当前画面设为尾帧':'设为尾帧'}</button>{vid?<><button onClick={()=>grab('first',0)}>提取视频第一帧</button><button onClick={()=>grab('first',dur)}>取片尾接下一镜</button></>:<button onClick={()=>grab('save')}>用作生图参考</button>}</div>}
   </div>
   {vid&&<button className="transport-tool cut-btn" onClick={()=>{pause();cut()}}><Scissors/>剪辑</button>}
   <button className="ico full-btn" onClick={full} title="切换全屏  F">{fullScreen?<Minimize/>:<Maximize/>}</button>
  </div>
 </div>
}
