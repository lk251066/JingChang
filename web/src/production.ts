import type {Activity, State} from './model'
import type {Asset} from './types'

// A producer's hand-off can specify a working title. Keep the file and job names intact.
export function titleFor(asset:Asset, events:Activity[]){
 if(asset.category!=='生成'&&asset.category!=='分镜')return asset.name
 return events.find(e=>e.stage==='交付'&&e.status==='完成'&&e.outputs.length===1&&e.outputs[0]===asset.id)?.title||asset.name
}

export const taskId=(e:Activity)=>e.job||e.params['任务']||''
export function groupSteps(events:Activity[]){
 const grouped:Activity[][]=[], tasks=new Map<string,Activity[]>()
 for(const e of events){
  const id=e.stage==='生成'?taskId(e):''
  const latest=grouped.at(-1)
  const prev=latest?.[0]
  const task=id&&tasks.get(id)
  if(task)task.push(e)
  else if(id){const rows=[e];tasks.set(id,rows);grouped.push(rows)}
  else if(prev&&latest&&e.status==='进行中'&&prev.actor===e.actor&&prev.stage===e.stage&&prev.title===e.title)latest.push(e)
  else grouped.push([e])
 }
 return grouped
}

// Passing the same assets back in a design check does not create a new result.
export function newOutputs(e:Activity){
 if(!['Codex','系统'].includes(e.actor)||!['完成','采用'].includes(e.status))return []
 return e.outputs.filter(id=>!e.inputs.includes(id))
}

export type Cue={time:number; label:string; seq:number}
export type TextPart={text:string; time?:number}
export type ReviewLine={event:Activity;parts:TextPart[];at?:number}
function reviewLine(event:Activity,duration:number):ReviewLine{
 const str=event.note
 const raw=event.params['定位秒']
 const valid=(t:number)=>Number.isFinite(t)&&t>=0&&t<duration
 if(raw?.trim()&&valid(+raw))return {event,at:+raw,parts:[{text:str}]}
 const parts:TextPart[]=[]
 let start=0
 // Link literal time tokens only in single-clip reviews. Do not infer timings from a prompt.
 const token=/(?<![\d.:：])(?:(\d{1,3})[:：]([0-5]\d(?:\.\d{1,3})?)|(\d{1,4}(?:\.\d{1,3})?)\s*(?:秒(?!钟)|[sS]\b|(?=[至到~～\-–]\s*\d+(?:\.\d+)?\s*秒)))(?![\d.:：])/gu
 for(const m of str.matchAll(token)){
  const t=m[3]!==undefined?+m[3]:+m[1]*60+ +m[2]
  if(!valid(t)||m.index===undefined)continue
  if(m.index>start)parts.push({text:str.slice(start,m.index)})
  const shown=m[0].trimEnd()
  parts.push({text:/^\d+(?:\.\d+)?$/.test(shown)?shown+' 秒':shown,time:t})
  start=m.index+m[0].length
 }
 if(start<str.length)parts.push({text:str.slice(start)})
 return {event,parts}
}

export function production(state:State,a:Asset){
 const {events,assets,jobs}=state
 const job=jobs.find(j=>j.results.includes(a.id))
 const outputs=events.filter(e=>e.outputs.includes(a.id)&&!e.inputs.includes(a.id)&&e.status==='完成')
 const delivery=outputs.find(e=>e.stage==='交付')
 const origin=(job&&outputs.find(e=>e.job===job.id))||outputs.find(e=>e.stage==='生成'&&e.text)||outputs.at(-1)
 const prompt=job?.spec.prompt??origin?.text??''
 const inputIds=job?.spec.inputs??origin?.inputs??[]
 const inputs=inputIds.map(id=>assets.find(x=>x.id===id)).filter((v):v is Asset=>!!v)
 const related=events.filter(e=>{
  if(e.outputs.includes(a.id)||e.inputs.includes(a.id)||(job&&taskId(e)===job.id))return true
  // Prior script and board events are included only for the exact text that went to the model.
  if(!origin||e.seq>=origin.seq)return false
  if(prompt&&e.text===prompt&&['策划','分镜'].includes(e.stage)&&!e.outputs.length&&
     (!e.inputs.length||e.inputs.join('|')===inputIds.join('|')))return true
  return e.stage==='设定'&&inputIds.length>0&&e.outputs.join('|')===inputIds.join('|')
 })
 const reviews=related.filter(e=>e.stage==='审片'&&e.inputs.includes(a.id)&&e.status==='完成'&&!e.outputs.length)
   .map(e=>reviewLine(e,a.kind==='video'&&e.inputs.length===1?a.duration:0))
 const unique=new Map<number,Cue>()
 for(const {event,parts,at} of reviews){
  const times=at!==undefined?[at]:parts.map(p=>p.time).filter((v):v is number=>v!==undefined)
  for(const time of times){
   const frame=Math.round(time*(a.fps||24))
   if(!unique.has(frame)){
    const sentence=event.note.split(/[。！？\n]/).find(t=>t.includes(String(time)))
    unique.set(frame,{time,seq:event.seq,label:sentence||event.title})
   }
  }
 }
 return {a,job,delivery,origin,prompt,inputs,related,reviews,cues:[...unique.values()].sort((x,y)=>x.time-y.time)}
}
export type Production=ReturnType<typeof production>

export function readPosition(pid:string,assets:Asset[],query:string){
 const params=new URLSearchParams(query),id=params.get('asset')
 if(params.get('project')!==pid||!id)return
 const a=assets.find(x=>x.id===id)
 if(!a)return
 const t=Number(params.get('t'))
 const time=a.kind==='video'&&Number.isFinite(t)?Math.max(0,Math.min(t,Math.max(0,a.duration-1/(a.fps||24)))):0
 return {id,time}
}
export function assetLink(project:string,a:Asset,time:number,base:string){
 const url=new URL('/',base)
 url.searchParams.set('project',project)
 url.searchParams.set('asset',a.id)
 if(a.kind==='video')url.searchParams.set('t',Math.max(0,time).toFixed(3))
 return url.href
}
