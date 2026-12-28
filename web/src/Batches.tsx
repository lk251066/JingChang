import {useEffect,useRef,useState} from 'react'
import {AlertCircle, ArrowUpRight, Check, ChevronDown, ChevronRight, CircleCheck, Clock3, Copy, FileCheck, Film, ImageIcon, Layers3, ListChecks, ListVideo, LoaderCircle, Plus, RefreshCw, Scissors, ShieldCheck, SlidersHorizontal, Waypoints} from 'lucide-react'
import {Dialog} from './Parts'
import {api,flushDocuments} from './sync'
import {fresh,providers,stamp,type Init,type State} from './model'
import {isShot,shotText,type Card,type Graph} from './boardData'
import type {Asset} from './types'
import type {CutSegment} from './editExchange'
import './batches.css'

type Item={
 shot:string;title:string;number:number;prompt:string;inputs:string[];duration:number
 status:string;error:string;job:string;progress:number;price_cents:number|null;results:string[];message?:string
}
type Batch={
 id:string;rev:number;model:string;ratio:string;resolution:string;provider:string;kind:string;source_label?:string
 status:string;created:number;expires:number;total_cents:number;unpriced:number;codex_quota:number;items:Item[]
}
type Board={rev:number;value:null|{graph:Graph}}
type Budget={limit_cents:number|null;used_cents:number;block_unpriced:boolean;remaining_cents:number|null}
type Props={
 state:State;init:Init;toast:(text:string)=>void;queue:(jid?:string)=>void;refresh:()=>Promise<void>
 board:()=>void;settings:()=>void;cut:()=>void;view:(a:Asset)=>void
}
const labels:Record<string,string>={draft:'离线计划',plan:'已检查',preview:'待确认',expired:'已过期',running:'执行中',completed:'已完成',failed:'失败',unknown:'待核查',partial:'部分完成'}
const currency=(n:number)=>'¥'+(n/100).toFixed(2)
const shotNo=(n:number)=>String(n).padStart(2,'0')
function fee(batch:Batch){
 if(batch.codex_quota)return batch.codex_quota+' 次 Codex 额度'
 if(batch.provider==='comfyui')return '自托管算力'
 return (batch.total_cents||!batch.unpriced?currency(batch.total_cents):'')+
   (batch.unpriced?(batch.total_cents?' + ':'')+batch.unpriced+' 项未报价':'')
}
function draft(card:Card,i:number):Item {
 return {shot:card.id,title:card.title,number:i+1,prompt:shotText(card),inputs:[card.first,card.last].filter((x):x is string=>!!x),
  duration:card.seconds,status:'',error:'',job:'',price_cents:null,results:[],progress:0}
}
function linkWith(id:string){
 const url=new URL(location.href)
 for(const k of ['task','asset','t','batch'])url.searchParams.delete(k)
 if(id)url.searchParams.set('batch',id)
 return url
}
const noop=()=>{}
export default function Batches({state,init,toast,queue,board,settings,view,cut,refresh}:Props){
 const path='/p/'+state.project.id
 const [config,configure]=useState(()=>fresh(init.models.find(m=>m.kind==='video')||init.models[0]))
 const model=init.models.find(m=>m.id===config.model)!
 const [doc,setDoc]=useState<Board>()
 const [budget,setBudget]=useState<Budget>()
 const [history,setHistory]=useState<Batch[]>([])
 const [result,show]=useState<Batch>()
 const [active,pick]=useState(()=>{
  const id=new URLSearchParams(location.search).get('batch')||''
  return /^[a-f0-9]{32}$/.test(id)?id:''
 })
 const [omitted,exclude]=useState<string[]>([])
 const [detail,expand]=useState('')
 const [busy,work]=useState('')
 const [error,report]=useState('')
 const [retry,request]=useState(0)
 const [now,tick]=useState(Date.now()/1000)
 const [ask,confirm]=useState<'spend'|'edit'|''>('')
 const [consent,agree]=useState(false)
 const requestId=useRef(0)
 const pinned=useRef(false)
 const submitting=useRef(false)
 const batch=active?history.find(b=>b.id===active)||(result?.id===active?result:undefined):result?.status==='plan'?result:undefined
 const shots=doc?.value?.graph.cards.filter(isShot)||[]
 const selected=shots.filter(c=>!omitted.includes(c.id))
 const isNew=!active
 const outdated=!!batch&&!!doc&&batch.rev!==doc.rev
 const shownModel=init.models.find(m=>m.id===batch?.model)||model
 const priceBlocked=!!budget&&!!batch&&((budget.remaining_cents!==null&&batch.total_cents>budget.remaining_cents)||
  (budget.block_unpriced&&batch.unpriced>0))
 const secondsLeft=batch?Math.max(0,Math.ceil(batch.expires-now)):0
 const expired=batch?.status==='expired'||(batch?.status==='preview'&&!secondsLeft)
 const problems=batch?.items.filter(i=>i.error).length||0
 const canSend=!state.paused&&!outdated&&!expired&&!priceBlocked&&!!budget&&!problems&&batch?.status==='preview'
 const byId=new Map(state.assets.map(a=>[a.id,a]))
 const rows=isNew?shots.map((c,i)=>batch?.items.find(item=>item.shot===c.id)||draft(c,i)):batch?.items||[]
 const completed=batch?.items.filter(item=>item.status==='completed').length||0
 const timeline=(batch?.items||[]).flatMap(item=>{
  const asset=byId.get(item.results[0])
  return item.status==='completed'&&asset?.kind==='video'?[{asset:asset.id,start:0,end:asset.duration}]:[]
 })
 const planReady=isNew&&batch?.status==='plan'&&!problems&&!outdated&&!!selected.length
 const online=shownModel.provider==='comfyui'||!!init.connections[shownModel.provider.startsWith('mxb_')?'mxb':shownModel.provider==='codex_local'?'codex':shownModel.provider]?.ready

 useEffect(()=>{
  let live=true
  const seq=++requestId.current
  async function sync(){
   try {
    await flushDocuments(path)
    const [b,limit,all]=await Promise.all([api<Board>(path+'/doc/board'),api<Budget>(path+'/budget'),api<{batches:Batch[]}>(path+'/batches')])
    if(!live||seq!==requestId.current)return
    setDoc(b);setBudget(limit)
    const list=all.batches
    if(active&&!list.some(x=>x.id===active)){
     const current=await api<Batch>(path+'/batches/'+active)
     if(!live||seq!==requestId.current)return
     list.push(current)
    }
    setHistory(list)
    if(!pinned.current&&!active&&!submitting.current&&list[0]&&['running','preview','unknown','draft'].includes(list[0].status))pick(list[0].id)
   }catch(e){if(live&&seq===requestId.current)report((e as Error).message)}
  }
  void sync()
  return ()=>{live=false}
 },[path,state.version,retry,active])
 useEffect(()=>{
  window.history.replaceState(null,'',linkWith(active))
  if(active)tick(Date.now()/1000)
 },[active])
 useEffect(()=>{
  if(batch?.status!=='preview')return
  const timer=window.setInterval(()=>tick(Date.now()/1000),1000)
  return ()=>clearInterval(timer)
 },[batch?.status])
 useEffect(()=>{
  if(!ask)return
  const cancel=(event:KeyboardEvent)=>{if(event.key==='Escape'){event.preventDefault();confirm('')}}
  window.addEventListener('keydown',cancel,true)
  return ()=>window.removeEventListener('keydown',cancel,true)
 },[ask])
 function open(id:string){
  pinned.current=true;report('');pick(id);show(undefined);expand('');confirm('');agree(false)
 }
 function reset(){
  pinned.current=true;show(undefined);report('')
 }
 function change(id:string){reset();configure(fresh(init.models.find(x=>x.id===id)!))}
 function enable(card:string,checked:boolean){reset();exclude(old=>checked?old.filter(id=>id!==card):old.concat(card))}
 function reuse(existing:Batch){
  const oldModel=init.models.find(m=>m.id===existing.model)
  if(!oldModel){toast('当前模型目录中已没有此型号');return}
  const ids=new Set(existing.items.map(x=>x.shot))
  open('')
  configure({...fresh(oldModel),ratio:existing.ratio,resolution:existing.resolution})
  exclude(shots.filter(s=>!ids.has(s.id)).map(s=>s.id))
  if(!shots.some(s=>ids.has(s.id)))report('这些分镜已不在当前画布上，请重新选择')
 }
 async function run(action:'plan'|'draft'|'preview'|'confirm'|'edit'){
  if(submitting.current)return
  if((action==='plan'||action==='draft'||action==='preview')&&(!doc||!selected.length||selected.length>32))return
  if(action==='preview'&&!planReady)return
  if(action==='confirm'&&(!canSend||!consent||!batch?.id))return
  confirm('');agree(false);report('');work(action);submitting.current=true;pinned.current=true
  try{
   await flushDocuments(path)
   if(action==='edit'){
    if(!timeline.length||timeline.length!==batch?.items.length)throw new Error('请先等待全部视频入库')
    const previous=await api<{rev:number;value:CutSegment[]|null}>(path+'/doc/cut')
    const old=previous.value||[]
    if(old.length+timeline.length>32)throw new Error('加上本批后将超过剪辑台 32 段上限')
    const tail=old.slice(-timeline.length)
    if(tail.length===timeline.length&&tail.every((x,i)=>x.asset===timeline[i].asset&&x.start===0&&x.end===timeline[i].end)){
     toast('当前序列末尾已有本批次');cut();return
    }
    await api(path+'/doc/cut',{rev:previous.rev,value:[...old,...timeline]})
    void refresh().catch(noop);cut();return
   }
   const next=action==='confirm'
    ?await api<Batch>(path+'/batches/'+batch!.id+'/confirm',{approved:true,max_cents:batch!.total_cents,allow_unpriced:batch!.unpriced>0,codex_quota:batch!.codex_quota})
    :await api<Batch>(path+'/batches/'+action,{rev:doc!.rev,model:model.id,ratio:config.ratio,resolution:config.resolution,shots:selected.map(c=>c.id)})
   ++requestId.current
   request(n=>n+1)
   show(next);tick(Date.now()/1000)
   if(next.id){
    setHistory(old=>[next,...old.filter(b=>b.id!==next.id)])
    pick(next.id)
    void refresh().catch(noop)
   }
   if(next.items.some(i=>i.error))expand(next.items.find(i=>i.error)!.shot)
  }catch(e){
   report((e as Error).message+(action==='confirm'?'。请先查看原批次，勿重复提交。':''))
   request(n=>n+1)
  }finally{work('');submitting.current=false}
 }
 const locks=!!busy
 const generationLabel=model.kind==='video'?'视频':'图片'
 return <section className="batch-space">
  <aside className="batch-config">
   <div className="batch-top"><h2>制作批次</h2><button className="minor" disabled={locks} onClick={()=>{open('');exclude([])}}><Plus/>新计划</button></div>
   <div className="batch-options">
    <div className="batch-type">{(['video','image'] as const).map(k=><button key={k} disabled={!isNew||locks} aria-pressed={shownModel.kind===k} onClick={()=>change(init.models.find(m=>m.kind===k)!.id)}>{k==='video'?<><Film/>视频</>:<><ImageIcon/>图片</>}</button>)}</div>
    <label>生成模型
     <select aria-label="批量模型" disabled={!isNew||locks} value={shownModel.id} onChange={e=>change(e.target.value)}>
      {(['video','image'] as const).map(k=><optgroup key={k} label={k==='video'?'视频生成':'图片生成'}>
       {init.models.filter(m=>m.kind===k).map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
      </optgroup>)}
     </select>
    </label>
    <div className="batch-fields">
     <label>画幅<select disabled={!isNew||locks} value={batch?.ratio||config.ratio} onChange={e=>{reset();configure({...config,ratio:e.target.value})}}>{shownModel.ratios.map(r=><option key={r} value={r}>{r==='auto'?'自动':r}</option>)}</select></label>
     <label>清晰度<select disabled={!isNew||locks} value={batch?.resolution||config.resolution} onChange={e=>{reset();configure({...config,resolution:e.target.value})}}>{shownModel.resolutions.map(r=><option key={r} value={r}>{r==='auto'?'自动':r}</option>)}</select></label>
    </div>
    <button className="batch-source" onClick={settings}><span>{providers[shownModel.provider]} · {shownModel.provider==='comfyui'?'自托管':online?'已配置':'未配置'}</span><SlidersHorizontal size={15}/></button>
    <p>{shownModel.note}</p>
   </div>
   <div className="batch-top"><h3>最近批次</h3><button className="ico" title="刷新批次" disabled={locks} onClick={()=>{report('');request(n=>n+1)}}><RefreshCw size={15}/></button></div>
   <div className="batch-history">
    {history.map(b=><button key={b.id} aria-pressed={b.id===active} disabled={locks} onClick={()=>open(b.id)}>
      <span>{init.models.find(m=>m.id===b.model)?.name||b.model}</span><em data-status={b.status}>{labels[b.status]}</em>
      <small>{stamp(b.created)} · {b.items.length} 镜</small><small>{fee(b)}</small>
    </button>)}
    {!history.length&&<small>保存离线计划或完成预检后，在这里追踪每一镜。</small>}
   </div>
   <button className="batch-budget" onClick={()=>queue()}><ShieldCheck/><span>项目预算<small>{budget?'已占用 '+currency(budget.used_cents)+' / '+(budget.limit_cents===null?'未设上限':currency(budget.limit_cents)):'正在读取'}</small></span><ChevronRight/></button>
  </aside>
  <div className="batch-main">
   <header>
    <div><div className="batch-eyebrow"><Layers3 size={14}/>画布 V{batch?.rev??doc?.rev??'—'} <i/> {isNew?'新计划':batch?stamp(batch.created):'读取批次中'}</div>
     <h1>{isNew?'按分镜批量生成'+generationLabel:shownModel.name}<small>{isNew?selected.length+' / '+shots.length+' 镜':batch?.status==='draft'?(rows.length-problems)+' / '+rows.length+' 镜通过检查':batch?.status==='preview'||expired?rows.length+' 镜 · 未提交':completed+' / '+rows.length+' 镜完成'}</small></h1>
    </div>
    <div className="batch-ops">
     {active&&batch&&<>
      <button className="ico" title="复制本机批次链接" onClick={()=>navigator.clipboard.writeText(linkWith(active).toString()).then(()=>toast('已复制批次链接'),()=>toast('无法写入剪贴板'))}><Copy size={16}/></button>
      {batch.status!=='draft'&&<button className="minor" disabled={locks} onClick={()=>reuse(batch)}>复用设置</button>}
     </>}
     {isNew&&!!batch&&!outdated&&<button className="minor" disabled={locks} onClick={()=>void run('draft')}>保存计划</button>}
     <button className="minor" disabled={locks} onClick={board}><Waypoints/>编辑分镜<ArrowUpRight/></button>
    </div>
   </header>
   {error&&<div role="alert" className="batch-alert"><AlertCircle/>{error}</div>}
   {isNew&&!!rows.length&&<div className="batch-help">按镜号顺序处理。只带入镜头提示词与指定的首尾帧。{generationLabel==='视频'?'时长沿用分镜。':'每镜生成一张图片。'}</div>}
   {outdated&&<div className="batch-alert"><AlertCircle/>画布已更新至 V{doc?.rev}。{isNew?'请重新检查计划。':'当前记录保留原版本。请复用设置重新检查。'}</div>}
   {batch?.source_label&&<div className="batch-help">服务地址 · {batch.source_label}</div>}
   {!doc&&!error?<div className="batch-empty">正在读取分镜…</div>:!rows.length?<div className="batch-empty">
    <ListVideo size={44}/><strong>{active?(error?'无法打开批次':'正在查找批次'):'先在画布上写好镜头'}</strong>
    <p>填好每一镜的描述和时长，按需要指定首帧、尾帧。</p>
    <button className="primary" onClick={active?()=>open(''):board}>{active?'返回计划':'前往分镜画布'}<ArrowUpRight/></button>
   </div>:<>
   <div className="batch-grid batch-head">
    {isNew?<input aria-label="选择全部镜头" type="checkbox" checked={selected.length===shots.length} ref={el=>{if(el)el.indeterminate=selected.length>0&&selected.length<shots.length}} disabled={locks} onChange={e=>{reset();exclude(e.target.checked?[]:shots.map(c=>c.id))}}/>:<span/>}
    <span>镜号</span><span>输入画面</span><span>镜头与提示词</span><span>时长</span><span>单项预估</span><span>状态</span><span/>
   </div>
   <div className="batch-rows">
    {rows.map(i=>{
     const selected=!isNew||!omitted.includes(i.shot)
     const open=detail===i.shot
     const outputs=i.results.map(k=>byId.get(k)).filter((a):a is Asset=>!!a)
     return <article key={i.shot} data-excluded={!selected} data-open={open}>
      <div className="batch-grid">
       {isNew?<input type="checkbox" aria-label={'选择第 '+i.number+' 镜'} checked={selected} onChange={e=>enable(i.shot,e.target.checked)} disabled={locks}/>:<span/>}
       <code>{shotNo(i.number)}</code>
       <div className="batch-frames">{!i.inputs.length?<ImageIcon size={17}/>:i.inputs.map((id,j)=><button key={j} disabled={!byId.has(id)||locks} title={byId.get(id)?.name||'素材不可用'} onClick={()=>view(byId.get(id)!)}>{byId.get(id)?<img src={byId.get(id)!.thumb} alt={byId.get(id)!.name}/>:<AlertCircle/>}</button>)}</div>
       <button className="batch-description" aria-expanded={open} onClick={()=>expand(open?'':i.shot)}><b>{i.title||'未命名镜头'}</b><span>{i.prompt||'未填写镜头描述'}</span></button>
       <span>{shownModel.kind==='video'?i.duration+'s':'—'}</span>
       <span>{!selected||!i.status?'—':i.price_cents!==null?currency(i.price_cents):batch?.codex_quota?'1 次':'未报价'}</span>
       {outputs.length?<button className="batch-output" onClick={()=>view(outputs[0])}><img src={outputs[0].thumb} alt="查看产物"/>查看</button>:<span className="batch-status" data-status={i.error?'failed':i.status}>
        {!selected?'已排除':i.error?'需检查':i.status==='running'?i.progress+'%':labels[i.status]||'待检查'}</span>}
       <button className="ico" aria-label={(open?'收起':'查看')+'第 '+i.number+' 镜详情'} onClick={()=>expand(open?'':i.shot)}>{open?<ChevronDown/>:<ChevronRight/>}</button>
      </div>
      {i.error&&<p className="batch-error-text"><AlertCircle size={14}/>{i.error}</p>}
      {open&&<div className="batch-expanded">
       <p>{i.prompt||'镜头描述为空'}</p>
       {i.message&&!i.error&&<small>{i.message}</small>}
       <div className="batch-ops">
        {i.job&&<button className="minor" onClick={()=>queue(i.job)}><ListChecks/>查看原任务</button>}
        {outputs.map(a=><button className="minor" key={a.id} onClick={()=>view(a)}>{a.name}<ArrowUpRight/></button>)}
       </div>
      </div>}
     </article>
    })}
   </div>
   <footer>
    <div className="batch-plan" role="status">
     <b>{busy?<><LoaderCircle className="spin"/>{{draft:'正在保存离线计划',plan:'检查本地素材',preview:'正在预检服务',confirm:'正在确认整批',edit:'正在写入序列'}[busy]}</>:isNew?
      !batch?'已选择 '+selected.length+' 镜':problems?problems+' 个镜头需要调整':outdated?'画布已变化':<><CircleCheck/>离线检查通过</>:
      expired?'预检已过期':batch?.status==='preview'?<><Clock3/>确认剩余 {Math.floor(secondsLeft/60)}:{shotNo(secondsLeft%60)}</>:labels[batch?.status||'']}</b>
     <small>{state.paused?'已暂停新生成':selected.length>32&&isNew?'最多勾选 32 镜':priceBlocked&&batch?.status==='preview'?'超出项目预算或存在被拦截的未报价项':isNew?(planReady?'下一步只检查服务与报价，不会提交生成。':'本机检查不调用模型、不消耗额度。'):batch?.status==='preview'?'确认后才会发送素材并执行生成。':batch?.status==='draft'?'只读记录。按此计划新建后可重新检查和预检。':'每镜独立执行。待核查任务请先查看原单。'}</small>
    </div>
    {batch&&<div className="batch-cost"><small>{isNew||batch.status==='draft'?'目录参考':'预估合计'}</small><b>{fee(batch)}</b></div>}
    {isNew?planReady?<button className="primary" disabled={locks||state.paused} onClick={()=>online?void run('preview'):settings()}>{online?'服务预检':'配置模型连接'}<ArrowUpRight/></button>:
     <button className="primary" disabled={locks||!selected.length||selected.length>32} onClick={()=>void run('plan')}><FileCheck/>检查计划</button>:
     !expired&&batch?.status==='preview'?<button className="primary" disabled={locks||!canSend} onClick={()=>{agree(false);confirm('spend')}}>核对并确认</button>:
     batch?.status==='draft'?<button className="primary" disabled={locks} onClick={()=>reuse(batch)}>按此计划新建</button>:
     timeline.length>0&&timeline.length===rows.length?<button className="primary" disabled={locks} onClick={()=>confirm('edit')}><Scissors/>追加到剪辑</button>:
     <button className="minor" onClick={()=>queue()}>查看队列<ArrowUpRight/></button>}
   </footer>
   </>}
  </div>
  {ask&&batch&&<Dialog title={ask==='spend'?'确认整批生成':'追加到剪辑序列'} close={()=>confirm('')}>
   <div className="batch-verify">
    <b>{shownModel.name} · {batch.items.length} 镜 · {batch.ratio} · {batch.resolution}</b>
    {ask==='spend'?<>
     <strong>{fee(batch)}</strong>
     <p>将向 {batch.source_label||providers[batch.provider]} 发送本批提示词与指定画面。任务按镜执行，提交后的费用以服务商结算为准。失败项不会自动重投。</p>
     {batch.unpriced>0&&<p className="batch-error-text">含 {batch.unpriced} 项没有报价的任务，实际费用可能超过已知金额。</p>}
     <label><input type="checkbox" checked={consent} onChange={e=>agree(e.target.checked)}/>我已核对输入并同意本批{batch.codex_quota?'消耗账号额度':batch.unpriced?'按实际账单结算未报价项':batch.provider==='comfyui'?'使用自托管算力':'产生上述预估费用'}</label>
    </>:<p>将按镜号顺序取每镜第一份视频，追加到当前序列末尾。已保存的剪辑会保留。</p>}
    <div className="batch-ops"><button className="minor" onClick={()=>confirm('')}>取消</button><button className="primary" disabled={locks||(ask==='spend'&&(!consent||!canSend))} onClick={()=>void run(ask==='spend'?'confirm':'edit')}><Check/>{ask==='spend'?'确认提交 '+batch.items.length+' 镜':'确认追加'}</button></div>
   </div>
  </Dialog>}
 </section>
}
