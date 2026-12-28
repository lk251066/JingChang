import {ArrowDown,ArrowUp,Check,ChevronDown,LockKeyhole,Plus,Trash2,Route} from 'lucide-react'
import {fresh,providers,type Init,type Model} from './model'

export type Candidate={model:string;ratio:string;resolution:string}
export type Routing={
 candidates:Candidate[];locks:Record<string,string>;strategy:'priority'|'cost'
 max_cents:number|null;allow_unpriced:boolean
}
export type RouteOption=Candidate & {provider:string;source_label:string;price_cents:number|null;eligible:boolean;reason:string}
export type Decision=Partial<Candidate>&{provider?:string;source_label?:string;reason?:string;alternatives?:RouteOption[];locked?:boolean}

export const yuan=(n:number)=>'¥'+(n/100).toFixed(2)
export function configured(provider:string,init:Init){
 const key=provider.startsWith('mxb_')?'mxb':provider==='codex_local'?'codex':provider
 return provider==='comfyui'||!!init.connections[key]?.ready
}
export const routeName=(models:Model[],id?:string)=>models.find(x=>x.id===id)?.name||id||'未分配'
function spec(m:Model):Candidate{
 const {model,ratio,resolution}=fresh(m)
 return {model,ratio,resolution}
}
export function starter(models:Model[],first:Candidate):Routing{
 const kind=models.find(m=>m.id===first.model)?.kind
 const rest=models.filter(m=>m.kind===kind&&m.id!==first.model)
 const second=rest.find(m=>m.id===(kind==='video'?'h3-preview':'codex-image'))||rest[0]
 return {candidates:[first,...(second?[spec(second)]:[])],strategy:'priority',locks:{},max_cents:null,allow_unpriced:false}
}
type ConfigProps={init:Init;value:Routing;kind:string;disabled:boolean;readonly:boolean;change:(v:Routing)=>void;settings:()=>void}
export function RouteEditor({init,value,kind,disabled,readonly,change,settings}:ConfigProps){
 const pool=value.candidates
 const remaining=init.models.filter(m=>m.kind===kind&&!pool.some(c=>c.model===m.id))
 function update(i:number,c:Candidate){
  change({...value,candidates:pool.map((m,j)=>j===i?c:m)})
 }
 function move(i:number,delta:number){
  const items=[...pool],to=i+delta
  ;[items[to],items[i]]=[items[i],items[to]]
  change({...value,candidates:items})
 }
 const lockCount=Object.values(value.locks).length
 return <div className="jc-route">
  <div className="route-caption"><span>候选模型 · {pool.length}</span><button disabled={disabled} onClick={settings}>模型连接</button></div>
  <div className="route-stack">
   {pool.map((c,i)=>{
    const m=init.models.find(x=>x.id===c.model)
    const held=Object.values(value.locks).includes(c.model)
    return <details key={c.model}>
     <summary>
      <b>{i+1}</b>
      <span><strong>{m?.name||c.model}</strong>
      <small>{c.ratio} · {c.resolution}{m&&!configured(m.provider,init)?' · 未配置':''}</small></span>
      <ChevronDown size={14}/>
     </summary>
     <div className="route-detail">
      {m&&<><div className="batch-fields">
       <label>画幅<select disabled={disabled||readonly} value={c.ratio} onChange={e=>update(i,{...c,ratio:e.target.value})}>{m.ratios.map(r=><option key={r}>{r}</option>)}</select></label>
       <label>清晰度<select disabled={disabled||readonly} value={c.resolution} onChange={e=>update(i,{...c,resolution:e.target.value})}>{m.resolutions.map(r=><option key={r}>{r}</option>)}</select></label>
      </div>
      <small>{m.note}</small></>}
      {!readonly&&<div className="route-reorder">
       <button disabled={disabled||i===0} onClick={()=>move(i,-1)}><ArrowUp/>上移</button>
       <button disabled={disabled||i===pool.length-1} onClick={()=>move(i,1)}><ArrowDown/>下移</button>
       <button title={held?'请先解除镜头锁定':'从候选中移除'} disabled={disabled||held||pool.length===1} onClick={()=>change({...value,candidates:pool.filter(x=>x!==c)})}><Trash2/>移除</button>
      </div>}
      {!readonly&&held&&<small>请先解除镜头锁定再移除。</small>}
     </div>
    </details>
   })}
  </div>
  {!readonly&&remaining.length>0&&pool.length<12&&<label className="route-add">
   <Plus size={15}/><select aria-label="添加候选模型" value="" disabled={disabled} onChange={e=>{
    const m=remaining.find(x=>x.id===e.target.value)
    if(m)change({...value,candidates:[...pool,spec(m)]})
   }}><option value="" disabled>添加候选模型</option>{remaining.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select>
  </label>}
  <div className="route-caption"><span>调度策略</span>{lockCount>0&&<small>锁定 {lockCount} 镜</small>}</div>
  <div className="batch-type route-choice">{(['priority','cost'] as const).map(k=>
   <button key={k} disabled={disabled||readonly} aria-pressed={value.strategy===k} onClick={()=>change({...value,strategy:k})}>{k==='priority'?'按顺序优先':'少占预算'}</button>
  )}</div>
  <small>{value.strategy==='cost'?'优先少占已知费用的方案，账号额度单独核对。':'优先使用排在前面的可用型号，给后续镜头预留预算。'}</small>
  <label className="route-cap">本批已知费用上限
   <input type="number" disabled={disabled||readonly} min={0} step={0.01} max={100000000} placeholder="按项目预算（元）" value={value.max_cents===null?'':value.max_cents/100}
     onChange={e=>{const v=e.target.valueAsNumber;change({...value,max_cents:Number.isFinite(v)?Math.min(10000000000,Math.max(0,Math.round(v*100))):null})}}/>
  </label>
  <label className="route-unpriced"><input type="checkbox" disabled={disabled||readonly} checked={value.allow_unpriced} onChange={e=>change({...value,allow_unpriced:e.target.checked})}/>允许未报价候选项</label>
  {value.allow_unpriced&&<small className="route-warn">未报价项需另行确认，实扣可能超出上限。</small>}
 </div>
}

type PickProps={models:Model[];route:Routing;row:Decision &{shot:string;number:number};change:(r:Routing)=>void;disabled:boolean;readonly:boolean}
export function Choice({models,route,row,change,disabled,readonly}:PickProps){
 return <div className="route-pick">
  {readonly?<span className="route-mark">{row.locked?<LockKeyhole/>:<Route/>}{row.locked?'已锁定':'自动分配'}</span>:
   <select data-testid={'routing-lock-'+row.number} aria-label={'锁定第 '+row.number+' 镜模型'} disabled={disabled} value={route.locks[row.shot]||''} onChange={e=>{
    const locks={...route.locks}
    if(e.target.value)locks[row.shot]=e.target.value
    else delete locks[row.shot]
    change({...route,locks})
   }}>
    <option value="">自动分配</option>
    {route.candidates.map(c=><option key={c.model} value={c.model}>锁定 · {routeName(models,c.model)}</option>)}
   </select>}
  <div>{row.model&&<strong>{routeName(models,row.model)} <em>{row.ratio} · {row.resolution}</em></strong>}
  {!!row.reason&&row.model&&<small>{row.reason}</small>}</div>
 </div>
}

export function Alternatives({row,models}:{row:Decision;models:Model[]}){
 return <div className="route-alt">
  {row.provider&&<small>服务来源　{row.source_label||providers[row.provider]||row.provider}</small>}
  {row.alternatives?.map(a=><div key={a.model}>
   <strong>{routeName(models,a.model)} · {a.resolution}</strong>
   <span>{a.eligible&&<Check size={14}/>}{a.reason||'可用的备选型号'}</span>
  </div>)}
 </div>
}
