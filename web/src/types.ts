export type Asset = {id:string; name:string; kind:'image'|'video'; category:string; url:string; thumb:string; width:number; height:number; duration:number; fps:number; created:number; source?:string; focus?:number}
export type Prompt = {id:string; title:string; text:string; category:string}
export type FrameRole='first'|'last'|'save'
export type SharedProps={projectId:string; assets:Asset[]; prompts:Prompt[]; toast:(s:string)=>void; onUse:(text:string, images?:Asset[],seconds?:number)=>void}
export type ReviewProps=SharedProps & {startTime?:number;capture:(a:Asset,time:number,role:FrameRole)=>Promise<void>; selected?:Asset}
export type BoardProps=SharedProps & {startImport?:boolean;selected?:Asset; currentPrompt:string}
export type PromptsProps=SharedProps & {currentPrompt:string; onSave:(p:Prompt)=>Promise<void>; onDelete:(id:string)=>Promise<void>}
