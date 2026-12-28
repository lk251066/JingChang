import type {Asset,Prompt} from './types'
export type Model={source_label?:string;reference_mode?:boolean;id:string;provider:string;name:string;kind:Asset['kind'];ratios:string[];resolutions:string[];durations:number[];min_inputs:number;max_inputs:number;allows_last:boolean;prices:Record<string,number>;note:string;default_ratio?:string;default_duration?:number;default_resolution?:string}
export type Spec={model:string;ratio:string;resolution:string;duration:number;prompt:string;inputs:string[]}
export type Project={id:string;name:string;created:number}
export type Init={projects:Project[];models:Model[];connections:Record<string,{ready:boolean;env:boolean;can_save?:boolean}>;stages:string[]}
export type Activity={seq:number;created:number;actor:string;stage:string;title:string;note:string;inputs:string[];outputs:string[];text:string;params:Record<string,string>;status:string;job:string}
export type Milestone={at:number;progress:number;message:string}
export type Job={id:string;label:string;spec:Spec;status:string;price:number|null;message:string;progress:number;results:string[];created:number;updated?:number;provider?:string;milestones?:Milestone[];milestonesSource?:'observer';recoverable:boolean}
export type State={project:Project;assets:Asset[];prompts:Prompt[];events:Activity[];jobs:Job[];paused:boolean;version:number}
export const providers:Record<string,string>={comfyui:'ComfyUI',openai_image:'OpenAI 兼容',grsai:'GRSAI',codex_local:'本地 Codex',mxb_video:'漫小白',mxb_image:'漫小白'}
export const fmt=(sec:number,decimal=false)=>String(Math.floor(sec/60)).padStart(2,'0')+':'+String(Math.floor(sec%60)).padStart(2,'0')+(decimal?'.'+String(Math.floor(sec*100)%100).padStart(2,'0'):'')
export const money=(n:number|null|undefined,model:string)=>n===0?'¥0.00':n!=null?'¥'+n.toFixed(2):model==='codex-image'?'Codex 额度':'按平台账单'
export const stamp=(v:number)=>new Date(v*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
export const ready=(s:State)=>s.jobs.filter(j=>!['completed','failed','unknown'].includes(j.status))
export const statusLabel:Record<string,string>={queued:'排队中',checking:'预检中',submitting:'已发起',running:'生成中',downloading:'收片中',completed:'已完成',unknown:'待核查',failed:'失败'}
export function fresh(m:Model,prompt='',inputs:string[]=[]):Spec{
 return {model:m.id,prompt,ratio:m.default_ratio||m.ratios[0],resolution:m.default_resolution||m.resolutions[0],duration:m.default_duration||m.durations[0]||0,inputs:inputs.slice(0,m.max_inputs)}
}
