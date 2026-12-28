"""单次确认、任务日志和收片。重启后只允许查原单和下载，绝不重发生成请求。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
import time
from pathlib import Path
from . import auth, store as s, media
from . import budget, logbook
from .providers import grsai, mxb_image, mxb_video, codex_local, comfyui, openai_image

providers = dict(mxb_video=mxb_video, codex_local=codex_local, grsai=grsai, mxb_image=mxb_image,
                 comfyui=comfyui, openai_image=openai_image)
workers = ThreadPoolExecutor(4, thread_name_prefix="generation")
ACTIVE = ('queued', 'checking', 'submitting', 'running', 'downloading')

def catalog():
    return [m for p in providers.values() for m in p.catalog()]

def safe(message):
    msg=re.sub(r"(?i)(?:https?://|sk-|bearer\s+)\S+|[A-Za-z0-9_.+/=-]{40,}", "[已隐藏]", str(message))
    msg=re.sub(r"(?i)(?:[a-z]:[\\/]|\\\\|(?<![\w.])/[^\s])[^，。\r\n]*", "[本地文件]", msg)
    return msg[:220]

def _get(jid):
    return s.one("select * from jobs where id=?",jid)

def _guard(db, row, *, reserved):
    if db.execute("select 1 from prefs where key=? and val='1'", ('pause:'+row['project'],)).fetchone():
        raise ValueError('项目已暂停，尚未提交')
    budget.check(db,row['project'],row['provider'],row['price'],reserved=reserved)

def _set(jid,state,pct,text,receipt=None,results=None):
    fields={"status":state,"progress":max(0,min(100,int(pct))),"updated":time.time(),"message":safe(text)}
    if receipt is not None:
        fields['receipt']=s.js(receipt)
    if results is not None:
        fields['results']=s.js(results)
    with s.db() as db:
        if state=='submitting':
            # 预算或暂停可能在排队和准备素材期间改变。先取得提交权，再调用供应商。
            db.execute('begin immediate')
            row=db.execute("select * from jobs where id=?",(jid,)).fetchone()
            if row['status']!='checking':
                raise ValueError('任务状态已变化，已停止提交')
            _guard(db,row,reserved=True)
        if state=='failed':
            # 只给明确尚未进入提交阶段的任务释放占用。上游失败、退款提示均不释放。
            db.execute("update jobs set spec=json_set(spec,'$._unsent',1) where id=? and status in ('checking','queued')",(jid,))
        where="where id=? and status='checking'" if state=='checking' else "where id=?"
        changed=db.execute("update jobs set "+",".join(k+"=?" for k in fields)+" "+where,(*fields.values(),jid))
        if changed.rowcount!=1:
            raise ValueError('任务状态已变化，已停止提交')
        if state in ('completed','failed','unknown'):
            r=db.execute('select * from jobs where id=?',(jid,)).fetchone()
            spec=json.loads(r['spec'])
            logbook.emit(r['project'],'系统','生成',r['label']+' · '+{'completed':'已收片','unknown':'待核查','failed':'失败'}[state],
                         safe(text),spec.get('inputs',[]),results or [],spec['prompt'],summary(spec,r['price']),
                         status={'completed':'完成','unknown':'待核查','failed':'失败'}[state],job=jid,connection=db)

def summary(spec,price):
    out={'模型':spec['model'],'画幅':spec['ratio'],'清晰度':spec['resolution']}
    if price==0 and any(m['id']==spec['model'] for m in comfyui.catalog()):
        out['设备']='ComfyUI · 自托管'
        if 'seed' in spec.get('_prepared',{}):
            out['种子']=str(spec['_prepared']['seed'])
    if spec['duration']:
        out['时长']=str(spec['duration'])+' 秒'
    out['预估费用']=f'¥{price:.2f}' if price is not None else ('账号额度' if spec['model']=='codex-image' else '按服务商账单')
    return out

def public_job(r):
    out={k:v for k,v in r.items() if k not in ('receipt','results','spec')}
    out['results']=json.loads(r['results'])
    spec=json.loads(r['spec'])
    out['spec']={k:v for k,v in spec.items() if not k.startswith('_')}
    rec=json.loads(r["receipt"])
    if r['provider']=='comfyui' and rec.get('_milestones'):
        out['milestones']=[{'at':item['at'],'progress':item['progress'],'message':safe(item['message'])}
                           for item in rec['_milestones']]
    out['recoverable']=r["status"]=="unknown" and (hasattr(providers.get(r['provider']),'recover') or rec.get('status') in ('completed','queued','running'))
    return out

def history(pid):
    return [public_job(r) for r in s.all_rows("select * from jobs where project=? and status!='preview' order by created desc",pid)]

def _files(pid,spec):
    results=[]
    for aid in spec['inputs']:
        r=s.asset(aid,pid)
        if r['kind']!='image':
            raise ValueError("请先从视频截取静帧")
        path=Path(r['path'])
        if path.stat().st_size>64*1024**2:
            raise ValueError("参考图超过 64 MB，请使用较小的图片")
        results.append(path)
    return results

def _hashes(paths):
    return [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]

def validate_inputs(pid,spec,m):
    """只检查本机参数与参考图，供单镜及整批计划共用。"""
    p=m['provider']
    adapter=providers[p]
    if not spec['prompt'].strip():
        raise ValueError('请填写提示词')
    adapter.validate(spec)
    files=_files(pid,spec)
    if p=='mxb_image':
        adapter.validate_files(files,spec)
    elif hasattr(adapter,'validate_files'):
        adapter.validate_files(files)
    if p=='mxb_video':
        for path in files:
            mxb_video._frame_mime(path,spec)
    return files

def preflight(pid,spec):
    """得到私有参数快照与报价。此阶段不写任务，不上传、不提交。"""
    if any(k.startswith('_') for k in spec):
        raise ValueError('预检参数包含内部字段，请重新选择生成参数')
    spec=dict(spec)
    m=next((m for m in catalog() if m['id']==spec.get('model')),None)
    if not m:
        raise ValueError('未知型号，请重选模型')
    p=m['provider']
    adapter=providers[p]
    files=validate_inputs(pid,spec,m)
    key=auth.key(p)
    if p=='codex_local':
        if not adapter.available():
            raise ValueError('未检测到已登录的 Codex CLI，请检查本机登录')
    elif not key and p!='comfyui':
        raise ValueError('尚未配置密钥，请先打开连接设置')
    if hasattr(adapter,'quote'):
        price=adapter.quote(key,spec)
    else:
        price=m['prices'].get(spec['resolution'])
    return m,dict(spec,_hashes=_hashes(files)),price

def insert_preview(db,pid,m,spec,price,now):
    request=s.uid()
    db.execute("insert into jobs values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (request,pid,m['provider'],m["name"],s.js(spec),"preview",0,"",price,"{}","[]",now,now))
    return request

def preview(pid,spec):
    s.project(pid)
    m,spec,price=preflight(pid,spec)
    now=time.time()
    with s.db() as db:
        db.execute("delete from jobs where status='preview' and updated<?",(now-600,))
        hint=budget.check(db,pid,m['provider'],price)
        request=insert_preview(db,pid,m,spec,price,now)
    result={"id":request,"price":price,"expires":now+300}
    if m.get("source_label"):
        result["source_label"]=m["source_label"]
    if hint:
        result["budget_hint"]=hint
    return result

def _request_params(spec):
    # 提交准备数据、临时路径和进程级校验值会改变，不能用来区分两次生成意图。
    return {k:v for k,v in spec.items() if not k.startswith('_') or k=='_hashes'}

def approve(db,row,actor,now):
    """调用方持有写事务，提交事务后方可启动 worker。"""
    if row['status']!='preview' or row['created']<now-300:
        raise ValueError('报价已超过 5 分钟，请重新检查参数')
    spec=json.loads(row['spec'])
    params=_request_params(spec)
    pending=db.execute("""select spec from jobs
                          where project=? and status in ('queued','checking','submitting','running','downloading','unknown')""",
                       (row['project'],))
    if any(_request_params(json.loads(r['spec']))==params for r in pending):
        raise ValueError("完全相同的任务正在处理或等待核查，请先在任务队列中查询原单")
    _guard(db,row,reserved=False)
    db.execute("update jobs set status='queued',message='本地排队',updated=? where id=?",(now,row['id']))
    logbook.emit(row['project'],actor,'生成','提交 · '+row['label'],'已确认本次生成。',spec['inputs'],[],spec['prompt'],
                 summary(spec,row['price']),job=row['id'],connection=db)

def confirm(jid,actor='手动'):
    with s.db() as c:
        c.execute('begin immediate')
        now=time.time()
        row=c.execute("select * from jobs where id=?",(jid,)).fetchone()
        if not row:
            raise ValueError('确认单已过期，请重新检查参数')
        if row['status']!='preview':
            return public_job(dict(row))
        approve(c,row,actor,now)
    workers.submit(work,jid)
    return public_job(_get(jid))

def recover(jid):
    r=public_job(_get(jid))
    if not r['recoverable']:
        raise ValueError('没有可查询的原任务')
    with s.db() as db:
        if db.execute("update jobs set status='running',message='正在查询原单' where status='unknown' and id=?",(jid,)).rowcount!=1:
            raise ValueError('已在查单，请稍候')
    workers.submit(work,jid,True)
    return {"ok":True}

def work(jid,resume=False):
    if not resume:
        # 只允许一次从本地排队进入检查。重复调度或进程重启都不会重新发单。
        with s.db() as db:
            if db.execute("update jobs set status='checking',updated=? where id=? and status='queued'",
                          (time.time(),jid)).rowcount!=1:
                return
    r=_get(jid)
    adapter=providers[r['provider']]
    spec=json.loads(r['spec'])
    receipt=json.loads(r['receipt'])
    folder=s.DATA/'tasks'/jid
    sent=resume
    remote=r['provider']=='comfyui'
    milestones=receipt.pop('_milestones',[]) if remote else []
    high=r['progress']
    stream=None
    last_report=None

    def report(state,pct,text,current=None,results=None):
        nonlocal high,last_report
        if remote:
            # 查询重试和断线恢复时停在最后一个确知的阶段。100% 留给实际入库。
            high=pct=100 if state=='completed' else min(99,max(high,pct))
            text=safe(text)
            # 没有新节点或队列变化时不反复触发项目刷新，也不改写最后进展时间。
            update=(state,pct,text,current.get('status') if current else None)
            if state=='running' and update==last_report:
                return
            last_report=update
            if not milestones or (milestones[-1]['progress'],milestones[-1]['message'])!=(pct,text):
                milestones.append(dict(at=time.time(),progress=pct,message=text))
                del milestones[:-96]
            current={**(current or {}),'_milestones':milestones}
        _set(jid,state,pct,text,current,results)

    try:
        folder.mkdir(parents=True,exist_ok=True)
        spec['_workdir']=str(folder)
        key=auth.key(r['provider'])
        if not key and r['provider'] not in ('codex_local','comfyui'):
            raise ValueError('密钥不可用，请检查连接设置')
        if not resume:
            report('checking',2,'正在检查参考图和模型')
            with s.db() as db:
                db.execute('begin')
                _guard(db,r,reserved=True)
            paths=_files(r['project'],spec)
            if _hashes(paths)!=spec['_hashes']:
                raise ValueError('参考图已变更，请重新确认')
            if hasattr(adapter,'quote'):
                current_price=adapter.quote(key,spec)
            else:
                current=next((m for m in adapter.catalog() if m['id']==spec['model']),None)
                if not current:
                    raise ValueError('原型号已不可用，请重新选择')
                current_price=current["prices"].get(spec["resolution"])
            if current_price!=r['price']:
                raise ValueError('报价已变更，请重新确认')
            if hasattr(adapter,'prepare'):
                if remote and paths:
                    report('checking',4,f'正在准备并上传 {len(paths)} 张参考图')
                spec['_prepared']=adapter.prepare(key,spec,paths,jid)
                with s.db() as db:
                    if db.execute("update jobs set spec=? where id=? and status='checking'",(s.js(spec),jid)).rowcount!=1:
                        raise ValueError('任务状态已变化，已停止提交')
            # 先监听再发单，避免漏掉缓存命中时很快完成的前几个节点。
            if adapter is comfyui:
                stream=adapter.observe(spec,jid)
            report('submitting',5,'本机 Codex 正在绘制' if r['provider']=='codex_local' else '正在提交生成请求')
            sent=True
            receipt=adapter.submit(key,spec,paths,jid)
        elif receipt.get('status') not in ('completed','running','queued'):
            receipt=adapter.recover(key,spec,jid)
        if resume and adapter is comfyui and receipt.get('status') in ('queued','running'):
            stream=adapter.observe(spec,jid)
        stop=time.monotonic()+10800
        retry=0
        while True:
            state=receipt.get("status")
            pct=max(5,min(95,int(receipt.get("progress") or 5)))
            if state=='completed':
                break
            if state=='failed':
                report('failed',0,receipt.get('message') or '生成失败，请检查服务商记录',receipt)
                return
            if state not in ('queued','running') or time.monotonic()>stop:
                detail=receipt.get('message') or '回执未确认，未重新扣费提交'
                if remote and state in ('queued','running'):
                    detail='本次查单超时，已保留原单，可稍后继续查询'
                report('unknown',pct,detail,receipt)
                return
            message=receipt.get('message') or ('正在排队' if state=='queued' else '正在生成')
            if remote and state=='running' and (stream is None or stream.polling_only):
                message+='（最近进度，轮询中）' if pct>9 else '（轮询中）'
            report('running',pct,message,receipt)
            delay=max(4,int(receipt.get("retry_after") or 6),min(60,retry*10))
            if stream is None:
                time.sleep(delay)
            else:
                for progress,stage in stream.updates(delay):
                    message='ComfyUI · '+stage
                    if progress<high or (progress==high and message==receipt.get('message')):
                        continue
                    receipt.update(status='running',progress=progress,message=message)
                    report('running',progress,message,receipt)
            try:
                nxt=adapter.poll(key,receipt.copy())
                if not isinstance(nxt,dict):
                    raise ValueError()
                receipt=nxt
                retry=0
            except Exception:
                retry+=1
                if retry>=6:
                    report('unknown',pct,'查询暂不可用，已保留原单，请稍后查单',receipt)
                    return
        if stream is not None:
            stream.close()
        report('downloading',96,'正在从 ComfyUI 收片' if remote else '生成完成，正在保存原文件',receipt)
        dst=folder/'results'
        dst.mkdir(exist_ok=True)
        files=adapter.download(key,receipt,dst)
        if not files:
            raise ValueError('服务商未返回可下载的媒体')
        if remote:
            report('downloading',99,'正在检查文件并写入素材库',receipt)
        ids=[]
        for i,path in enumerate(files):
            path=Path(path).resolve(strict=True)
            if not path.is_relative_to(dst) or not path.is_file():
                raise ValueError('输出路径异常')
            title=f"{r['label']} · {time.strftime('%m%d %H%M')}" + (f' · {i+1}' if len(files)>1 else '')
            a=s.add_file(r['project'],path,title,'生成',r['label'],aid=f'{jid}-{i}')
            ids.append(a['id'])
        report('completed',100,'已存入素材库',receipt,ids)
    except Exception as e:
        detail=safe(e) if isinstance(e,ValueError) else ''
        if sent:
            detail=detail or ('下载未完成，可重新取回原结果' if receipt.get('status')=='completed' else '未能确认回执，请检查原单，未自动重新提交')
        else:
            detail=detail or '生成前检查失败，请检查网络、密钥权限或参考图'
        report('unknown' if sent else 'failed',0,detail,receipt)
    finally:
        if stream is not None:
            stream.close()

def startup():
    with s.db() as db:
        db.execute("update jobs set status='unknown',message='服务已重启，请查原单，不会自动重发' where status in ('submitting','running','downloading')")
        db.execute("update jobs set status='failed',message='服务重启，未提交生成',spec=json_set(spec,'$._unsent',1) where status in ('checking','queued')")
