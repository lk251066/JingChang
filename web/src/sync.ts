import {useState,useEffect,useRef,useCallback} from 'react'
export async function api<T=any>(url:string,body?:any,method?:string):Promise<T>{
  const form=body instanceof FormData
  const r=await fetch('/api'+url,{method:method??(body===undefined?'GET':'POST'),headers:{'X-Studio':'1',...(form?{}:{'Content-Type':'application/json'})},body:form?body:JSON.stringify(body),cache:'no-store'})
  if(!r.ok){const err=await r.json().catch(()=>({}));throw new Error(typeof err.detail==='string'?err.detail:'请求未完成，请检查输入')}
  return r.json()
}
// A snapshot for export must include the last keystroke, even during the debounce window.
const writers=new Map<()=>Promise<void>,string>()
export async function flushDocuments(projectPath:string){
 await Promise.all([...writers].filter(([,path])=>path.startsWith(projectPath+'/doc/')).map(([save])=>save()))
}
export function useDocument<T>(pid:string,key:string,initial:T):[T,React.Dispatch<React.SetStateAction<T>>,boolean]{
  const path='/p/'+pid+'/doc/'+key
  const [value,set]=useState<T>(initial)
  const [loaded,markLoaded]=useState("")
  const ref=useRef<{value:T,dirty:boolean,rev:number,path:string}>({value:initial,dirty:false,rev:-1,path})
  if(path!==ref.current.path){ref.current={value:initial,dirty:false,rev:-1,path}; set(initial);markLoaded("")}
  const change=useCallback((v:React.SetStateAction<T>)=>{
    const cur=ref.current
    if(cur.path!==path||cur.rev<0)return
    const next=typeof v==='function'?(v as (a:T)=>T)(cur.value):v
    if(JSON.stringify(cur.value)===JSON.stringify(next))return
    cur.value=next;cur.dirty=true;set(next)
    window.dispatchEvent(new CustomEvent('write-doc',{detail:path}))
  },[path])
  useEffect(()=>{
    const cur=ref.current
    let quit=false,busy=false,t:number,failed=false
    const flush=async()=>{
      if(!cur.dirty||cur.rev<0||busy)return
      busy=true;failed=false
      const data=cur.value
      try{
        const res=await api(path,{rev:cur.rev,value:data})
        cur.rev=res.rev
        if(data===cur.value)cur.dirty=false
      }catch(e){
        failed=true
        const msg=(e as Error).message
        if(msg.includes('冲突')){
          localStorage.setItem('jingchang.backup.'+path,JSON.stringify(cur.value))
          cur.dirty=false;cur.rev=-1;if(!quit)markLoaded("")
        }
        window.dispatchEvent(new CustomEvent('studio-message',{detail:msg}))
      }finally{busy=false;if(quit&&!cur.dirty)writers.delete(save)}
      if(quit&&cur.dirty&&cur.value!==data)void flush()
    }
    const save=async()=>{
      for(let i=0;busy||cur.dirty;i++){
        if(i>=200)throw new Error('保存尚未完成，请稍后重试')
        if(busy)await new Promise(r=>setTimeout(r,50))
        else if(cur.rev>=0)await flush()
        if(failed&&!busy)throw new Error('文档尚未保存，请核对最新版本')
      }
      if(quit)writers.delete(save)
    }
    writers.set(save,path)
    const pull=async()=>{
      if(busy)return
      if(cur.dirty&&cur.rev>=0)return flush()
      try{
        const res=await api(path)
        if(quit||busy||res.rev<=cur.rev)return
        if(cur.dirty&&cur.rev>=0)return
        cur.rev=res.rev
        if(res.value!=null){cur.value=res.value;set(cur.value)}
        markLoaded(path)
      }catch{}
    }
    const schedule=(e:Event)=>{if((e as CustomEvent).detail===path){clearTimeout(t);t=window.setTimeout(flush,400)}}
    const leave=()=>{if(cur.dirty&&!busy&&cur.rev>=0)void fetch('/api'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Studio':'1'},body:JSON.stringify({value:cur.value,rev:cur.rev}),keepalive:true})}
    void pull()
    const iv=window.setInterval(pull,2200)
    window.addEventListener('write-doc',schedule)
    window.addEventListener('pagehide',leave)
    return ()=>{quit=true;if(!busy&&!cur.dirty)writers.delete(save);clearInterval(iv);clearTimeout(t);window.removeEventListener('write-doc',schedule);window.removeEventListener('pagehide',leave);void flush()}
  },[path])
  return [value,change,loaded===path]
}
