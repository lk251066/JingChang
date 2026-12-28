import { useState,useEffect,useMemo,useRef,useCallback, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { Copy, Radio, Aperture, GitFork, ChevronsRight, PanelsTopLeft, ScanEye, LayoutGrid, LibraryBig, Files, ChevronDown, ChevronRight, ListChecks, Settings2, Settings, Plus, X, CircleCheck, MonitorPlay, Film, ArrowRight, Layers, BookOpen, FilePenLine, Upload, Clapperboard, Image as Photo, SwatchBook, Play, Pause, Flag, Scissors, LoaderCircle, RotateCcw, Download, FileText, Folder, WandSparkles, Sparkles, GalleryHorizontalEnd, PanelLeft, ArrowUpRight, Bot, PlugZap, Send, Hand, Clock, PenLine, PackageOpen, Activity as ActivityIcon, Video, ArrowLeftRight, Search, Check, Rows3, CircleDot, CircleAlert, Zap, FolderPlus, CheckCheck, PencilRuler } from 'lucide-react'
import './style.css'
import { Shelf, Finder } from './WorkspaceTools'
import { ControlRoom } from './ControlRoom'
import { Keyboard, Command, CircleHelp, PanelRightClose, PanelRightOpen, Ellipsis, MoreHorizontal, GalleryVerticalEnd, Waypoints, SquareStack, Images, MessagesSquare, BookMarked, ChevronLeft, Command as CommandIcon, SquarePlay, Monitor, FolderOpen, MonitorCheck, MessageSquareText, SlidersHorizontal } from 'lucide-react'
import {api} from './sync'
import {AudioLines,ListVideo,Drama,GalleryThumbnails} from 'lucide-react'
import {ProductionDesk,Welcome,saveProject} from './ProductionDesk'
import type {Asset,FrameRole,Prompt} from './types'
import {fmt,money,ready,stamp,fresh,statusLabel,providers,type Activity,type Init,type State,type Spec} from './model'
import {Player,Dialog,Library,Card} from './Parts'
import {Composer} from './Composer'
import {Detail,Flow} from './Feed'
import {production,titleFor,newOutputs,assetLink,readPosition,taskId} from './production'
import {ReferenceViewer} from './ProductionPanel'
import {lazy,Suspense} from 'react'
const Director=lazy(()=>import('./Director'))
const Takes=lazy(()=>import('./Takes'))
const Batches=lazy(()=>import('./Batches'))
const Mixer=lazy(()=>import('./Mixer'))
const Board=lazy(()=>import('./Board'))
import Review from './Review'
import Prompts from './Prompts'
import Cut from './Cut'
const tabs=[['制作现场',MonitorPlay],['生成工坊',WandSparkles],['分镜画布',GitFork],['提示词',BookOpen],['对比审片',ScanEye],['批量制片',ListVideo],['AI 导演',Drama],['智能选片',GalleryThumbnails]] as const
const rail=[['现场',0,MonitorPlay],['导演',6,Drama],['分镜',2,Waypoints],['提示词',3,BookOpen],['生成',1,WandSparkles],['批量',5,ListVideo],['选片',7,GalleryThumbnails],['审片',4,ArrowLeftRight]] as const

function App(){
 const [init,I]=useState<Init>(),[state,setState]=useState<State>(),[online,O]=useState(true),[message,T]=useState(''),[pid,P]=useState(new URLSearchParams(location.search).get('project')||localStorage.getItem('jingchang.active')||'default')
 const timer=useRef(0), rev=useRef(-1), activePid=useRef(pid),navigation=useRef(0)
 const toast=useCallback((s:string)=>{T(s);clearTimeout(timer.current);timer.current=window.setTimeout(()=>T(''),4200)},[])
 const load=async(target=pid)=>{
   const seq=++navigation.current
   const data:Init=await api('/init')
   if(seq!==navigation.current)return
   I(data)
   const id=data.projects.some(p=>p.id===target)?target:data.projects[0].id
   if(activePid.current!==id){setState(undefined);P(id);activePid.current=id;rev.current=-1}
   localStorage.setItem('jingchang.active',id)
   const url=new URL(location.href)
   if(url.searchParams.get('project')!==id){url.searchParams.delete('asset');url.searchParams.delete('t');for(const key of ['task','batch','selection','vision','direction'])url.searchParams.delete(key)}
   url.searchParams.set('project',id)
   history.replaceState(null,'',url)
   await refresh(id)
 }
 const refresh=async(id=pid)=>{
  const data:State=await api('/p/'+id)
  if(id===activePid.current&&data.version>=rev.current){rev.current=data.version;setState(data);O(true)}
 }
 useEffect(()=>{
  let live=true,timer=0
  async function loop(){
   try{if(rev.current<0)await load(activePid.current)
    else{
     const {version}=await api('/health')
     if(live&&version!==rev.current)await refresh(activePid.current)
    }
    O(true)
   }catch{if(live)O(false)}
   if(live)timer=window.setTimeout(loop,document.hidden?3000:1000)
  }
  const onmsg=(e:Event)=>toast((e as CustomEvent).detail)
  const onerr=(e:PromiseRejectionEvent)=>{e.preventDefault();toast(e.reason?.message||'操作未完成')}
  window.addEventListener('studio-message',onmsg);window.addEventListener('unhandledrejection',onerr)
  void loop()
  return()=>{live=false;clearTimeout(timer);window.removeEventListener('studio-message',onmsg);window.removeEventListener('unhandledrejection',onerr)}
 },[])
 return <>{init&&state?<Workspace key={state.project.id} {...{init,state,load,refresh,online,toast}}/>:<div className="boot"><img src="/brand.svg"/><span>{online?'正在打开镜场…':'本机服务暂不可用，正在重连…'}</span></div>}{message&&<div className="jc-toast" role="status">{message}</div>}</>
}

function Workspace({init,state,refresh,load,online,toast}:{init:Init;state:State;refresh:()=>Promise<void>;load:(id?:string)=>Promise<void>;online:boolean;toast:(s:string)=>void}){
 const {project,events,assets,prompts,jobs}=state,pid=project.id,path='/p/'+pid,prefix='jingchang.'+pid+'.'
 const [linkedTask]=useState(()=>jobs.find(j=>j.id===new URLSearchParams(location.search).get('task')))
 const [tab,go]=useState(()=>{
  const q=new URLSearchParams(location.search)
  return q.has('direction')?6:q.has('vision')||q.has('selection')?7:q.has('batch')?5:0
 }),[dialog,show]=useState(linkedTask?'queue':''),[stage,setStage]=useState(''),[follow,setFollow]=useState(true)
 const [name,setName]=useState(''),[note,N]=useState(''),[pickSlot,slot]=useState(0),[ev,view]=useState<Activity>()
 const [pendingResults,pendingSet]=useState<string[]>([])
 const [initialPos]=useState(()=>readPosition(pid,assets,location.search))
 const positions=useRef(new Map<string,number>(initialPos?[[initialPos.id,initialPos.time]]:[]))
 const [inspecting,inspect]=useState(()=>assets.length&&(!ready(state).length||initialPos)?1:0)
 const [refNo,setRefNo]=useState(0),[queueJob,focusQueue]=useState<string|undefined>(linkedTask?.id)
 const [pin,pinSet]=useState(!!initialPos)
 function queue(id?:string){focusQueue(id);show('queue')}
 async function copy(text:string,msg='已复制'){
  try{await navigator.clipboard.writeText(text);toast(msg)}catch{toast('未能写入剪贴板，请检查浏览器权限')}
 }
 const [side,sideSet]=useState(true),[jump,jumpSet]=useState<{id:string;t:number;key:number}>()
 const [noteTime,noteAt]=useState<number>(),[compareFrom,startCompare]=useState<number>()
 const [undo,undoSet]=useState<{prior:Spec;kind:Asset['kind']}>()
 const [menu,menuSet]=useState(false)
 const bundleInput=useRef<HTMLInputElement>(null)
 const [processing,progress]=useState(''),[importScript,startScript]=useState(false)
 async function perform(label:string,run:()=>Promise<void>){
  if(processing)return
  close();progress(label)
  try{await run()}catch(e){toast((e as Error).message)}finally{progress('')}
 }
 function loadExample(){void perform('正在本机绘制三张原画并合成样片',async()=>{
  const p=await api('/demo',{});await load(p.id);toast('已打开独立的离线示例')
 })}
 function restoreProject(file:File){
  void perform('正在校验素材并创建副本',async()=>{
   const form=new FormData();form.append('file',file)
   const p=await api('/restore',form)
   await load(p.id);toast('已恢复为新项目，原项目未改变')
  })
 }
 function renderBoard(rev:number){
  void perform('正在本机渲染动态分镜',async()=>{
   const a:Asset=await api(path+'/animatic',{rev})
   await refresh();choose(a);navigate(0);inspect(1);sideSet(true);setStage('')
   toast('动态分镜已加入素材库')
  })
 }
 function packProject(){void perform('正在打包原始素材和项目文档',async()=>{
  await saveProject(path,project.name);toast('项目包已交给浏览器下载')
 })}
 const [busy,B]=useState(false),[hover,D]=useState(false)
 const latest=events.flatMap(newOutputs).find(id=>assets.some(a=>a.id===id))
 const [selection,selectId]=useState(initialPos?.id||linkedTask?.results[0]||latest||assets[0]?.id||'')
 const selected=assets.find(a=>a.id===selection)??assets[0]
 const current=useMemo(()=>selected?production(state,selected):undefined,[state,selected])
 const displayName=selected?titleFor(selected,events):''
 const displayAssets=useMemo(()=>assets.map(a=>{const name=titleFor(a,events);return name===a.name?a:{...a,name}}),[assets,events])
 const last=useRef(events[0]?.seq??0),file=useRef<HTMLInputElement>(null)
 const activeJobs=ready(state)
 const stages=init.stages
 const chosen=useMemo(()=>{const m=new Map<string,string>();for(const e of events)if(['采用','弃用'].includes(e.status))for(const id of e.outputs)if(!m.has(id))m.set(id,e.status);return [...m.keys()].filter(k=>m.get(k)==='采用')},[events])
 const ofStage=stage?events.filter(e=>e.stage===stage):events
 const scoped=stage?Array.from(new Set(ofStage.flatMap(e=>e.outputs.concat(e.inputs)))).map(k=>displayAssets.find(x=>x.id===k)).filter(Boolean) as Asset[]:displayAssets
 const [kind,kindSet]=useState<Asset['kind']>('video')
 function initial(kind:Asset['kind']){
  const m=init.models.find(x=>x.kind===kind)!
  try{const old=JSON.parse(localStorage.getItem(prefix+kind)??'null');if(old&&init.models.some(x=>x.id===old.model&&x.kind===kind)&&old.inputs.every((i:string)=>!i||assets.some(a=>a.id===i)))return old as Spec}catch{}
  return fresh(m)
 }
 const [specs,update]=useState(()=>({video:initial('video'),image:initial('image')})),spec=specs[kind]
 function saveSpec(v:Spec,k=kind){localStorage.setItem(prefix+k,JSON.stringify(v));update(prev=>({...prev,[k]:v}));kindSet(k)}
 const close=()=>{show('');focusQueue(undefined);view(undefined);setName('');N('');noteAt(undefined);menuSet(false)}
 useEffect(()=>{
  const next=events[0]?.seq||0
  if(next>last.current){
   const outputs=[...new Set(events.filter(e=>e.seq>last.current).flatMap(newOutputs))].filter(id=>id!==selection&&assets.some(a=>a.id===id))
   if(outputs.length){
    if(follow&&!pin&&!dialog&&!ev&&!stage&&!tab&&!document.querySelector('.jc-player .jc-menu,.flow .jc-search,.flow .jc-menu,.flow [data-browsing="true"]')){
     selectId(outputs[0]);jumpSet(undefined);pendingSet([])
    }else pendingSet(prev=>[...new Set([...outputs,...prev])])
   }
  }
  last.current=next
 },[events,follow,pin,dialog,ev,stage,tab,selection])
 useEffect(()=>{
  // A copied time link pins the initial result, but must not follow us to another clip.
  const url=new URL(location.href)
  if(url.searchParams.has('task')&&!queueJob){url.searchParams.delete('task');history.replaceState(null,'',url)}
  if(url.searchParams.has('asset')&&(!pin||url.searchParams.get('asset')!==selection)){
    url.searchParams.delete('asset');url.searchParams.delete('t');history.replaceState(null,'',url)
  }
 },[pin,selection,queueJob])
 useEffect(()=>{
  function esc(e:KeyboardEvent){
   if(dialog==='mix')return
   if(e.key==='Escape'&&!e.defaultPrevented&&!document.fullscreenElement&&!document.querySelector('.jc-player .jc-menu,.flow .jc-menu')){if(dialog||ev||menu)close();else if(!side)sideSet(true)}
   if((e.metaKey||e.ctrlKey)&&e.code==='KeyK'){
    e.preventDefault()
    if(dialog==='finder')close()
    else if(!ev&&!dialog&&!document.querySelector('[role="dialog"]'))show('finder')
   }
   if(!dialog&&!ev&&!e.defaultPrevented&&!e.metaKey&&!e.ctrlKey&&!e.altKey&&!(e.target as HTMLElement).closest('input,textarea,[contenteditable],select,[role="dialog"]')){
    if(e.key==='?'){e.preventDefault();show('shortcuts')}
    if(!tab&&e.code==='KeyT'){e.preventDefault();sideSet(prev=>!prev)}
   }
  }
  window.addEventListener('keydown',esc)
  return ()=>window.removeEventListener('keydown',esc)
 },[dialog,ev,side,tab,menu])
 useEffect(()=>{document.title=project.name+' · '+tabs[tab][0]+' · 镜场'},[project.name,tab])
 useEffect(()=>{
  const url=new URL(location.href)
  for(const [param,index] of Object.entries({batch:5,direction:6,vision:7,selection:7})){
   if(tab!==index)url.searchParams.delete(param)
  }
  if(url.href!==location.href)history.replaceState(null,'',url)
 },[tab])
 useEffect(()=>{if(dialog||ev)document.querySelectorAll<HTMLVideoElement>('main video').forEach(v=>v.pause())},[dialog,ev])
 useEffect(()=>{if(!undo)return;const t=window.setTimeout(()=>undoSet(undefined),11000);return()=>window.clearTimeout(t)},[undo])
 function watchLatest(){
   setStage('');setFollow(true);pinSet(false);inspect(0)
   const id=pendingResults[0]??latest
   if(id&&id!==selection){jumpSet(undefined);selectId(id)}
   pendingSet([])
 }
 function mark(t:number){noteAt(selected?.kind==='video'?t:undefined);show('note')}
 function navigate(n:number){startScript(false);startCompare(undefined);menuSet(false);go(n)}
 function showLibrary(){show('library');menuSet(false)}
 function jumpTo(id:string,t:number){positions.current.set(id,t);selectId(id);jumpSet({id,t,key:Date.now()});go(0);close();pinSet(true)}
 function borrow(v:Spec,k:Asset['kind']){
  if(specs[k].prompt||specs[k].inputs.length)undoSet({prior:specs[k],kind:k})
  saveSpec(v,k);go(1);close()
 }
 const openUpload=()=>file.current?.click()
 function choose(a:Asset){selectId(a.id);if(dialog==='library'&&tab!==1)go(0);pendingSet(v=>v.filter(i=>i!==a.id));jumpSet(undefined);pinSet(true);close()}
 function assign(a:Asset,role:FrameRole){
  const k=role==='save'?'image':'video'
  let d=specs[k]
  let model=init.models.find(x=>x.id===d.model)!
  let tip=''
  if(model.reference_mode||!model.max_inputs||(role==='last'&&!model.allows_last)){
   const sameProvider=init.models.filter(x=>x.provider===model.provider&&x.kind===k&&x.max_inputs>0&&!x.reference_mode&&(role!=='last'||x.allows_last))
   const compatible=sameProvider.find(x=>x.id==='h3-quality')||sameProvider[0]
   if(!compatible){toast('当前模型不支持这种输入，素材已保留。请在生成工坊更换模型');return}
   tip='草稿已切换到 '+compatible.name+' · '
   d=fresh(compatible,d.prompt)
   model=compatible
  }
  const inputs=[...d.inputs]
  if(k==='image'){if(inputs.includes(a.id)){kindSet(k);return}if(inputs.length>=model.max_inputs){toast('已到参考图上限');return}inputs.push(a.id)}
  else inputs[role==='first'?0:1]=a.id
  const draft={...d,inputs:Array.from(inputs,x=>x||'')}
  if(tip)borrow(draft,k);else saveSpec(draft,k)
  toast(tip+(role==='save'?'已加入生图参考':role==='first'?'已设置首帧':'已设置尾帧'))
 }
 async function capture(a:Asset,time:number,role:FrameRole){
  if(busy)return
  B(true)
  try{const out:Asset=await api(path+'/capture',{asset:a.id,time,role});await refresh()
   if(role!=='save'){assign(out,role);if(tab===0)go(1)}else toast('已存入素材库 · '+out.name)
  }finally{B(false)}
 }
 function put(a:Asset){
  const v=[...spec.inputs];v[pickSlot]=a.id;saveSpec({...spec,inputs:Array.from(v,x=>x||'')});close()
 }
 async function upload(files:FileList|File[]){
  const list=Array.from(files);if(busy||!list.length)return
  B(true)
  try{let result:Asset|undefined
   for(const f of list){const body=new FormData();body.append('file',f);result=await api(path+'/upload',body)}
   if(result){if(dialog==='frame'&&result.kind==='image')put(result);else choose(result);setStage('');toast('已导入 '+list.length+' 份素材')}
  }finally{B(false);await refresh()}
 }
 async function record(status:string,a?:Asset){
  const data={params:noteTime===undefined?{}:{'定位秒':String(noteTime),'时间码':fmt(noteTime,true)},stage:stage||'审片',title:a?(status==='采用'?'采用 · ':'取消采用 · ')+a.name:name,note:note.trim(),status,outputs:a?[a.id]:[],inputs:!a&&selected?[selected.id]:[]}
  if(!data.title.trim())return toast('请写下记录标题')
  await api(path+'/event',data);close();await refresh()
 }

 async function pause(){await api(path+'/pause',{paused:!state.paused});await refresh();toast(state.paused?'已恢复生成':'已暂停新生成，已受理任务会继续收片')}
 function onUse(text:string,images?:Asset[],seconds?:number){
  let target=kind
  if(images&&tab===2)target='video'
  let next=specs[target]
  if(images){
    let m=init.models.find(x=>x.id===next.model)!
    if(target==='video'&&(m.max_inputs<images.length||m.min_inputs>images.length||m.reference_mode||(seconds&&!m.durations.includes(seconds)))){
     const candidates=init.models.filter(x=>x.kind==='video'&&!x.reference_mode&&x.max_inputs>=images.length&&x.min_inputs<=images.length&&(!seconds||x.durations.includes(seconds)))
     const alternate=candidates.find(x=>x.provider===m.provider)
     if(!alternate){toast('当前服务不支持这组画面与时长。请先在生成工坊选择匹配的模型');return}
     m=alternate
     next=fresh(m)
     toast('依据图片数量切换为 '+m.name+'，生成前请核对')
    }
    if(seconds&&!m.durations.includes(seconds)){toast('当前线路不支持该时长，请调整分镜时长');return}
    if(seconds)next={...next,duration:seconds}
    if(images.length>m.max_inputs){toast('该模型支持的参考图数量不足，原有草稿已保留');return}
    next={...next,inputs:images.map(a=>a.id)}
  }
  borrow({...next,prompt:text},target)
 }
 const shared={projectId:pid,assets,prompts,toast,onUse}
 const selectStage=(s:string)=>{setStage(s)}
 function detail(e:Activity){view(e)}
 function reapply(e:Activity){
  const prev=jobs.find(j=>j.id===taskId(e))?.spec
  const model=init.models.find(x=>x.id===(prev?.model??e.params['模型']))
  if(model){borrow(prev??{...fresh(model,e.text,e.inputs),ratio:e.params['画幅']||model.ratios[0],resolution:e.params['清晰度']||model.resolutions[0],duration:parseInt(e.params['时长'])||model.default_duration||0},model.kind)}
  else onUse(e.text,e.inputs.map(i=>assets.find(a=>a.id===i&&a.kind==='image')).filter(Boolean) as Asset[])
 }
 const monitor=<section className="monitor">
  <Player trace={()=>show('trace')} key={selected?.id??'none'} a={selected} title={displayName} cues={current?.cues}
    jump={jump?.id===selected?.id?jump:undefined}
    copyLink={t=>void copy(assetLink(pid,selected,t,location.href),selected.kind==='video'?'已复制当前画面的本机链接':'已复制素材的本机链接')} startAt={positions.current.get(selected?.id)} remember={v=>{if(selected)positions.current.set(selected.id,v)}}
    {...{mark,capture}} onInteract={()=>pinSet(true)} cut={()=>show('cut')} compare={t=>{startCompare(t);go(4)}}
    open={openUpload} picked={chosen.includes(selected?.id)} pick={()=>record(chosen.includes(selected.id)?'弃用':'采用',selected)}
    useImg={role=>{assign(selected,role);go(1)}}/>
 </section>
 const shelf=<Shelf assets={scoped} selected={selected} picks={chosen} {...{choose,stage}} library={showLibrary} upload={openUpload} reset={()=>selectStage('')}/>
 function exportLog(){
   const url=URL.createObjectURL(new Blob([JSON.stringify(state,null,2)],{type:'application/json'}))
   const a=document.createElement('a');a.href=url;a.download=project.name+'-制作记录.json';a.click()
   setTimeout(()=>URL.revokeObjectURL(url),1000);menuSet(false)
 }
 return <div className={'app tab'+tab} onDragOver={e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();D(true)}}} onDragLeave={e=>{if(!e.relatedTarget)D(false)}} onDrop={e=>{e.preventDefault();D(false);if(e.dataTransfer.files.length)void upload(e.dataTransfer.files)}}>
  <aside className="jc-dock">
   <button className="logomark" title="镜场 · 制作现场" onClick={()=>navigate(0)}><img src="/brand.svg" alt="镜场"/></button>
   <nav>{rail.map(([t,i,Icon])=><button key={i} title={tabs[i][0]} aria-label={tabs[i][0]} aria-current={i===tab?'page':undefined} onClick={()=>navigate(i)}><Icon/><span>{t}</span></button>)}
    <button onClick={()=>show('proof')} title="预演 · 动态分镜" aria-label="预演"><Clapperboard/><span>预演</span></button>
    <button onClick={()=>show('cut')} title="剪辑台" aria-label="剪辑台"><Scissors/><span>剪辑</span></button>
    <button onClick={()=>show('mix')} title="混音台" aria-label="混音台"><AudioLines/><span>混音</span></button>
    <hr/>
    <button onClick={showLibrary} title="素材库"><Images/><span>素材</span></button>
   </nav>
   <div className="space"/>
   <div className="dock-bottom">
    <button className="ico" onClick={()=>show('shortcuts')} title="快捷键  ?"><CircleHelp/></button>
    <button className="ico" onClick={()=>show('settings')} title="模型连接"><Settings/></button>
   </div>
  </aside>
  <header className="appbar">
   <div className="bar-left">
    <span className="brand"><img src="/brand.svg"/>镜场</span><span className="slash">/</span>
    <button className="project" onClick={()=>{show('projects');void load(pid)}}><span>{project.name}</span><ChevronDown size={15}/></button>
    <ChevronRight className="crumb" size={14}/><div className="section-name">{tabs[tab][0]}</div>
    <div className="workspace-options">
     <button className="ico" title="项目菜单" onClick={()=>menuSet(!menu)}><Ellipsis/></button>
     {menu&&<><div className="popback" onClick={()=>menuSet(false)}/><div className="jc-menu project-menu">
      <button onClick={()=>{menuSet(false);show('projects');void load(pid)}}><FolderOpen/>切换或创建项目</button>
      <button onClick={()=>{menuSet(false);openUpload()}}><Upload/>导入素材</button>
      <button onClick={()=>{close();bundleInput.current?.click()}}><PackageOpen/>导入项目包</button>
      <button onClick={()=>{menuSet(false);show('proof')}}><Clapperboard/>预演与项目打包</button>
      <button onClick={loadExample}><Film/>新建离线示例</button>
      <button onClick={exportLog}><Download/>导出制作记录</button>
      <button onClick={()=>{menuSet(false);show('settings')}}><Settings/>模型连接</button>
      <button onClick={()=>{menuSet(false);void pause()}}>{state.paused?<Play/>:<Pause/>}{state.paused?'恢复新生成':'暂停新生成'}</button>
      <button onClick={()=>{menuSet(false);show('shortcuts')}}><Keyboard/>快捷键</button>
     </div></>}
    </div>
   </div>
   <div className="bar-right">
    <button className="quick-open" title="搜索素材与记录  Ctrl+K" onClick={()=>show('finder')}><Search size={16}/><span>搜索</span><kbd>Ctrl K</kbd></button>
    <button className="worklist" onClick={()=>queue()} title={activeJobs[0]?.message||"任务队列"}><ListChecks size={17}/><span>{state.paused?'已暂停':activeJobs.length?activeJobs.length+' 项进行中':'任务队列'}</span>{activeJobs[0]?.progress>5&&<b>{activeJobs[0].progress}%</b>}</button>
    <button className="primary new-job" title={tab===1?'导入素材':'前往生成工坊'} onClick={()=>tab===1?openUpload():navigate(1)}>{tab===1?<Upload/>:<Plus/>}<span>{tab===1?'导入素材':'新建任务'}</span></button>
    {tab===0&&<button className="ico pane-switch" title={(side?'收起':'展开')+'制作动态  T'} onClick={()=>sideSet(!side)}>{side?<PanelRightClose/>:<PanelRightOpen/>}</button>}
   </div>
  </header>
  <main>
   {tab===0?<div className={'desk'+(side?'':' solo')}>
    <div className="stage-column">
     {assets.length?<>{monitor}{shelf}</>:<Welcome demo={loadExample} upload={openUpload} board={()=>{navigate(2);startScript(true)}} restore={()=>bundleInput.current?.click()}/>}
    </div>
    <Flow {...{state,events:ofStage,online,detail,stage,stages,queue}} data={current} models={init.models}
      copy={v=>void copy(v)} reuse={reapply} focus={()=>pinSet(true)} openRef={i=>{setRefNo(i);show('reference')}} follow={follow&&!pin} tab={inspecting} tabSet={inspect} newCount={pendingResults.length} active={selected} setStage={selectStage} jump={jumpTo} latest={watchLatest} note={()=>mark(document.querySelector<HTMLVideoElement>('.jc-player video')?.currentTime??0)} select={choose} toggle={()=>{if(follow&&!pin)setFollow(false);else watchLatest()}}/>
   </div>:tab===1?<Composer {...{init,state,spec,specs,toast,refresh,selected,monitor}} change={saveSpec} switchKind={kindSet} select={choose} settings={()=>show('settings')} upload={openUpload} openLibrary={showLibrary} choose={i=>{slot(i);show('frame')}} queue={()=>{void refresh();show('queue')}} library={()=>show('prompts')}/>
    :tab===2?<Suspense fallback={<div className="quiet">正在打开分镜…</div>}><Board {...shared} startImport={importScript} selected={selected} currentPrompt={spec.prompt}/></Suspense>
    :tab===3?<Prompts {...shared} currentPrompt={spec.prompt} onSave={async p=>{await api(path+'/prompts',p);await refresh()}} onDelete={async id=>{await api(path+'/prompts/'+encodeURIComponent(id),undefined,'DELETE');await refresh()}}/>
    :tab===6?<Suspense fallback={<div className="quiet">正在打开导演提案…</div>}><Director {...{path,assets,toast}} version={state.version} board={()=>navigate(2)} batches={()=>navigate(5)}/></Suspense>
    :tab===7?<Suspense fallback={<div className="quiet">正在打开智能选片…</div>}><Takes {...{path,assets,toast}} version={state.version} view={(id,t)=>{setStage('');inspect(1);sideSet(true);jumpTo(id,t??0)}} cut={()=>{void refresh();show('cut')}}/></Suspense>
    :tab===5?<Suspense fallback={<div className="quiet">正在打开批量制片…</div>}><Batches {...{init,state,queue,toast,refresh}} board={()=>navigate(2)} settings={()=>show('settings')} cut={()=>show('cut')} view={a=>{choose(a);navigate(0);setStage('');inspect(1);sideSet(true)}}/></Suspense>
    :<Review {...shared} selected={selected} capture={capture} startTime={compareFrom}/>}
  </main>
  <input ref={bundleInput} hidden type="file" accept=".zip" onChange={e=>{const f=e.target.files?.[0];if(f)restoreProject(f);e.target.value=''}}/>
  {dialog==='proof'&&<ProductionDesk {...{assets,path,close}} board={()=>{close();navigate(2)}} render={renderBoard} bundle={packProject}/>}
  <input ref={file} hidden type="file" multiple accept=".png,.jpg,.jpeg,.webp,.mp4,.mov,.webm,.m4v" onChange={e=>{void upload(Array.from(e.target.files??[]));e.target.value=''}}/>
  {hover&&<div className="drop-layer"><Upload/>松开导入当前项目</div>}
  {(processing||busy)&&<div className="busy" role="status"><LoaderCircle className="spin"/>{processing||'正在处理素材'}</div>}

  {dialog==='library'||dialog==='frame'?<Dialog title={dialog==='frame'?((kind==='image'||init.models.find(x=>x.id===spec.model)?.reference_mode)?'选择参考图':pickSlot?'选择尾帧':'选择首帧'):'素材库'} close={close} wide>
    <Library {...{assets,selected}} choose={dialog==='frame'?put:choose} upload={openUpload} onlyImages={dialog==='frame'} picks={chosen}/>
  </Dialog>:null}
  {dialog==='reference'&&current&&<ReferenceViewer list={current.inputs} index={refNo} close={close} choose={choose}/>}
  {dialog==='trace'&&selected&&<Dialog title={'素材溯源 · '+selected.name} close={close} wide>
   <div className="trace-poster"><img src={selected.thumb}/><div><b>{selected.name}</b><p className="dim">{selected.source} · {selected.width} × {selected.height}{selected.kind==='video'?' · '+fmt(selected.duration,true):''}</p></div></div>
   {[true,false].map(isOut=>{const list=[...events].reverse().filter(e=>(isOut?e.outputs:e.inputs).includes(selected.id));return <section key={String(isOut)}><h4>{isOut?'来源与版本':'后续使用'}</h4>{list.map(e=><button key={e.seq} className="related" onClick={()=>{show('');view(e)}}><small>{e.stage}</small><span>{e.title}</span><time>{stamp(e.created)}</time><ChevronRight size={14}/></button>)}{!list.length&&<p className="dim">暂无关联记录</p>}</section>})}
  </Dialog>}
  {dialog==='mix'&&<Suspense fallback={<div className="busy">正在打开混音台…</div>}><Mixer {...shared} selected={selected} onClose={close} onResult={a=>{void refresh();navigate(0);setStage('');choose(a);inspect(1);sideSet(true)}}/></Suspense>}
  {dialog==='cut'&&<Cut {...shared} selected={selected} onClose={close} onResult={a=>{void refresh();go(0);selectStage('');choose(a)}}/>}
  {(dialog==='settings'||dialog==='queue')&&<ControlRoom mode={dialog} focusJob={queueJob} {...{init,state,load,refresh,close,toast,pause}} result={(id:string)=>{const result=assets.find(a=>a.id===id);if(result){choose(result);go(0);inspect(1);sideSet(true);setStage('')}}} reuse={(v:Spec)=>{const m=init.models.find(x=>x.id===v.model);if(m)borrow(v,m.kind)}}/>}
  {dialog==='projects'&&<Dialog title="切换项目" close={close}><div className="project-list">{init.projects.map(p=><button key={p.id} onClick={()=>{close();void load(p.id)}}><Folder/>{p.name}<div className="space"/>{p.id===pid&&<Check/>}</button>)}</div><form className="jc-line" onSubmit={async e=>{e.preventDefault();if(!name.trim())return;const p=await api('/projects',{name});close();void load(p.id)}}><input maxLength={100} value={name} placeholder="新项目名称" onChange={e=>setName(e.target.value)}/><button className="primary"><FolderPlus/>创建项目</button></form></Dialog>}
  {dialog==='note'&&<Dialog close={close} title={'记录 · '+(stage||'审片')}><div className="note-fields"><input autoFocus placeholder="记录标题" value={name} onChange={e=>setName(e.target.value)}/><textarea value={note} onChange={e=>N(e.target.value)} placeholder="写下意见、改动要求或采用理由…"/>{selected&&<small>关联素材 · {selected.name} {noteTime!==undefined&&<strong>{fmt(noteTime,true)}</strong>}</small>}<button className="primary" onClick={()=>record('完成')}>添加记录</button></div></Dialog>}
  {dialog==='prompts'&&<Dialog close={close} title="使用项目提示词"><div className="pickprompt">{prompts.map(p=><button key={p.id} onClick={()=>onUse(p.text)}><b>{p.title}</b><p>{p.text.slice(0,100)}…</p></button>)}</div><button className="minor" onClick={()=>{go(3);close()}}>打开提示词库<ChevronRight/></button></Dialog>}
  {dialog==='finder'&&<Finder {...{state,close,detail}} go={navigate} open={show} choose={a=>{choose(a);go(0);setStage('')}}/>}
  {dialog==='shortcuts'&&<Dialog title="快捷键" close={close}><div className="hint-list">{[['搜索与快捷操作','Ctrl + K'],['播放与暂停','Space'],['上一帧、下一帧','←  →'],['前后移动十帧','Shift + ← / →'],['上一处、下一处审片标记','[  ]'],['全屏','F'],['静音','M'],['收起或展开动态','T'],['键盘帮助','?'],['关闭弹窗','Esc']].map(([name,key])=><div key={name}>{name}<kbd>{key}</kbd></div>)}</div></Dialog>}
  {!!undo&&tab===1&&!dialog&&<div className="draft-alert">已带入新草稿<button onClick={()=>{saveSpec(undo.prior,undo.kind);undoSet(undefined)}}>还原上份草稿</button><button className="ico" title="关闭" onClick={()=>undoSet(undefined)}><X/></button></div>}
  {ev&&<Detail event={ev} {...{state,close,toast}} select={choose} reuse={()=>reapply(ev)}/>}
 </div>
}
createRoot(document.getElementById('root')!).render(<App/>)
