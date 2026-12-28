import {useEffect, useState} from 'react'
import {ArrowUpRight, Clapperboard, Upload, FileInput, Film, PackageOpen, ScanEye, Download, Check, CircleAlert, RefreshCw} from 'lucide-react'
import {api, flushDocuments} from './sync'
import {Dialog} from './Parts'
import type {Graph} from './boardData'
import type {Asset} from './types'
import './desk.css'

export function Welcome({demo,board,upload,restore}:{demo:()=>void;board:()=>void;upload:()=>void;restore:()=>void}){
 return <section className="first-scene">
   <div className="first-cover">
    <div className="first-label"><span/> 原创示例 <i/> 03 镜 <i/> 00:08</div>
    <h1>日蚀灯塔</h1>
    <p>从分镜草图到时间批注，跟着一部无声短片体验制作全程。</p>
    <button className="primary" onClick={demo}><Film/>体验离线样片<ArrowUpRight/></button>
    <small>新建独立项目 · 无需密钥</small>
   </div>
   <div className="first-tools">
    <button onClick={board}><FileInput/><b>导入剧本</b><small>按场次拆分镜头</small></button>
    <button onClick={upload}><Upload/><b>添加素材</b><small>导入图片与视频</small></button>
    <button onClick={restore}><PackageOpen/><b>导入项目包</b><small>从 ZIP 恢复副本</small></button>
   </div>
 </section>
}

type Snapshot={rev:number;value:null|{graph:Graph}}
type Props={path:string;assets:Asset[];close:()=>void;board:()=>void;render:(rev:number)=>void;bundle:()=>void}

export function ProductionDesk({path,assets,close,board,render,bundle}:Props){
 const [data,show]=useState<Snapshot>()
 const [error,report]=useState('')
 const [attempt,reload]=useState(0)
 useEffect(()=>{
  let live=true
  show(undefined);report('')
  flushDocuments(path).then(()=>api<Snapshot>(path+'/doc/board'))
   .then(d=>{if(live)show(d)}).catch(e=>{if(live)report(e.message)})
  return ()=>{live=false}
 },[path,attempt])
 const items=data?.value?.graph.cards.filter(c=>c.kind==='shot')||[]
 const images=new Map(assets.filter(a=>a.kind==='image').map(a=>[a.id,a]))
 let duration=0
 const rows=items.map((c,i)=>{
  const ids=Array.from(new Set([c.first,c.last].filter((a):a is string=>!!a)))
  const stills=ids.map(id=>images.get(id))
  const valid=Number.isFinite(c.seconds)&&c.seconds>=.25&&c.seconds<=60
  const issue=!valid?'时长应为 0.25 至 60 秒':!ids.length?'缺少首帧或尾帧':stills.some(a=>!a)?'图片不可用':''
  const start=duration
  duration+=valid?c.seconds:0
  return {c,i,stills,issue,start}
 })
 const blocked=rows.filter(r=>r.issue).length
 const reason=error||(!data?'正在核对画布…':!items.length?'从分镜画布导入剧本或添加镜头。':
  items.length>32||duration>180?'单次最多渲染 32 镜、180 秒。':blocked?blocked+' 个镜头需要补充信息。':'镜头已就绪，可在本机生成无声预演。')
 return <Dialog title="制片 · 动态分镜" close={close} wide>
  <section className="proof">
   <div className="proof-stats">
    <div><small>画布版本</small><strong>{data?.rev?'V'+data.rev:'—'}</strong></div>
    <div><small>就绪镜头</small><strong>{items.length-blocked} / {items.length}</strong></div>
    <div><small>总时长</small><strong>{Number(duration.toFixed(2))} 秒</strong></div>
    <button className="ico" title="重新读取分镜" onClick={()=>reload(attempt+1)}><RefreshCw size={16}/></button>
    <button className="minor" onClick={board}>编辑分镜<ArrowUpRight/></button>
   </div>
   <div className="proof-list">
   {rows.map(({c,i,stills,issue,start})=><div key={c.id}>
    <code>{String(i+1).padStart(2,'0')}</code>
    <div className="proof-stills">{stills.map((a,j)=>a?<img key={j} src={a.thumb} alt={a.name}/>:null)}{!stills[0]&&<ScanEye size={19}/>}</div>
    <div><b>{c.title||'未命名镜头'}</b><small>{c.text||'尚无镜头描述'}</small></div>
    <time>{+start.toFixed(2)}s · {c.seconds}s</time>
    {issue?<em><CircleAlert/>{issue}</em>:<em className="proof-ok"><Check/>{stills.length===2?'首尾叠化':'静帧'}</em>}
   </div>)}
   </div>
   <div className="proof-actions">
    <div><b>{reason}</b><small>1280 × 720 · 24 fps · 按镜头编号排列 · 不调用模型</small></div>
    <button className="primary" disabled={!data||!items.length||!!blocked||items.length>32||duration>180} onClick={()=>render(data!.rev)}><Clapperboard/>生成动态分镜</button>
   </div>
   <div className="proof-zip">
    <div><b>打包已保存的项目</b><small>含原始素材及其元数据、分镜、提示词和审片记录。分享前请检查隐私。</small></div>
    <button className="minor" onClick={bundle}><Download/>导出项目包</button>
   </div>
  </section>
 </Dialog>
}

export async function saveProject(path:string,title:string){
 await flushDocuments(path)
 const r=await fetch('/api'+path+'/archive',{headers:{'X-Studio':'1'},cache:'no-store'})
 if(!r.ok)throw new Error((await r.json().catch(()=>null))?.detail||'项目打包失败')
 const url=URL.createObjectURL(await r.blob())
 const a=document.createElement('a')
 a.href=url;a.download=title+'.jingchang.zip';a.click()
 window.setTimeout(()=>URL.revokeObjectURL(url),30000)
}
