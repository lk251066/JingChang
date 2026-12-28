from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal,Any
import json,os,threading,shutil,time,re,tempfile
from fastapi import FastAPI,Request,HTTPException,UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse,JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel,Field,ConfigDict,field_validator
from . import store as s, jobs, logbook as log, media, auth, archive, budget, animatic, batches, quality, continuity, mixing
from . import directing, vision, selection, routing

PORT=int(os.getenv("JINGCHANG_PORT","8741"))
DIST=s.BASE/'web'/'dist'

@asynccontextmanager
async def lifespan(_):
    s.init()
    log.init()
    batches.init()
    directing.init()
    vision.init()
    selection.init()
    jobs.startup()
    yield

app=FastAPI(lifespan=lifespan,docs_url=None,openapi_url=None,redoc_url=None)
app.include_router(batches.router)
app.include_router(quality.router)
app.include_router(continuity.router)
app.include_router(mixing.router)
app.include_router(directing.router)
app.include_router(vision.router)
app.include_router(selection.router)
app.include_router(routing.router)


@app.middleware("http")
async def gate(req:Request,call_next):
    h=req.headers
    host=h.get('host','')
    if (host not in {f'localhost:{PORT}',f'127.0.0.1:{PORT}'} or
        h.get('origin',f'http://{host}')!=f'http://{host}' or h.get('sec-fetch-site')=='cross-site' or
        (req.url.path.startswith('/api/') and req.url.path!='/api/health' and h.get('x-studio')!='1')):
        return JSONResponse({'detail':'此服务仅限本机工作台访问'},403)
    limit = 4*1024**2
    if req.url.path.endswith('/upload'):
        limit = 1024**3 + 65536
    if req.url.path.endswith('/mix/sources'):
        limit = 256*1024**2 + 65536
    if req.url.path == '/api/restore':
        limit = archive.MAX_ARCHIVE_BYTES + 65536
    if req.method in ('POST','PUT','PATCH') and not h.get('content-length','').isdigit():
        return JSONResponse({'detail':'请使用已知长度的请求体'},411)
    if int(h.get('content-length','0'))>limit:
        return JSONResponse({'detail':'文件或请求超过大小限制'},413)
    response=await call_next(req)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Cross-Origin-Resource-Policy']='same-origin'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Content-Security-Policy']="default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    if req.url.path.startswith('/api/') or req.url.path=='/':
        response.headers['Cache-Control']='no-store'
    return response

@app.exception_handler(ValueError)
async def bad(_,exc):
    return JSONResponse({'detail':jobs.safe(exc)},400)
@app.exception_handler(RequestValidationError)
async def invalid(_,exc):
    return JSONResponse({'detail':'输入内容或参数格式有误，请检查后重试'},422)
@app.exception_handler(Exception)
async def error(_,exc):
    return JSONResponse({'detail':'本地服务处理失败，请检查素材、磁盘空间或网络'},500)

def actor(req):
    return 'Codex' if req.headers.get('x-operator')=='codex' else '手动'

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
class Name(Strict):
    name:str=Field(min_length=1,max_length=120)
class SavePrompt(Strict):
    id:str=Field(default='',max_length=100)
    title:str=Field(min_length=1,max_length=180)
    text:str=Field(min_length=1,max_length=100000)
    category:str=Field(default="我的提示词",max_length=80)
class Note(Strict):
    stage:str
    title:str=Field(min_length=1,max_length=160)
    note:str=Field(default='',max_length=6000)
    text:str=Field(default='',max_length=100000)
    params:dict[str,str]={}
    status:Literal['进行中','完成','待确认','失败','采用','弃用','待核查','计划']='完成'
    inputs:list[str]=Field(default=[],max_length=120)
    outputs:list[str]=Field(default=[],max_length=120)
class Capture(Strict):
    asset:str
    time:float=Field(ge=0)
    role:Literal['first','last','save']='save'
class Clip(Strict):
    asset:str
    start:float=Field(ge=0)
    end:float=Field(gt=0)
class Edit(Name):
    clips:list[Clip]=Field(min_length=1,max_length=32)
class Spec(Strict):
    model:str
    ratio:str
    resolution:str
    duration:int=0
    prompt:str=Field(min_length=1,max_length=60000)
    inputs:list[str]=Field(default=[],max_length=16)
class Hold(Strict):
    paused:bool
class Budget(Strict):
    limit_cents:int|None=Field(ge=0,le=10000000000,strict=True)
    block_unpriced:bool=Field(strict=True)
class Render(Strict):
    rev:int=Field(ge=1)
class Agree(Strict):
    approved:Literal[True]

    @field_validator("approved",mode="before")
    @classmethod
    def must_approve(cls,value):
        if value is not True:
            raise ValueError("请明确确认本次调用")
        return value
class Document(Strict):
    rev:int=Field(ge=0)
    value:Any
class Auth(Strict):
    service:Literal['mxb','grsai']
    value:str=Field(max_length=512)

def connections():
    return {'codex':{'ready':jobs.codex_local.available(),'env':False},
            **{p:{'ready':bool(auth.key(p)),'env':bool(auth.env_key(p)),'can_save':auth.can_save(p)}
               for p in ['mxb','grsai','openai_image']}}

@app.get('/api/health')
def health():
    return {'service':'jingchang','version':log.revision()}

@app.get('/api/init')
def init():
    return {'version':log.revision(),'projects':s.all_rows("select * from projects order by created"),'stages':log.STAGES,'models':jobs.catalog(),'connections':connections()}

@app.post('/api/auth')
def credential(data:Auth):
    auth.save(data.service,data.value)
    return connections()

@app.get('/api/remote')
def remote_info():
    try:
        return jobs.comfyui.info()
    except Exception:
        return {'ready':False,'models':{}}

@app.post('/api/projects')
def create(data:Name,req:Request):
    pid=s.uid()
    if not data.name.strip():
        raise ValueError('请填写项目名')
    with s.db() as c:
        c.execute("insert into projects values (?,?,?)",(pid,data.name.strip(),time.time()))
        log.emit(pid,actor(req),'策划','创建项目 · '+data.name.strip(),connection=c)
    return s.project(pid)

P='/api/p/{pid}'

@app.post('/api/demo')
def demo(req:Request):
    from .example import create_demo
    return create_demo(actor(req))

@app.post('/api/restore')
def restore(file:UploadFile):
    if not file.size or file.size > archive.MAX_ARCHIVE_BYTES:
        raise ValueError('项目包为空或超过大小上限')
    with tempfile.TemporaryDirectory(dir=s.DATA) as temp:
        path=Path(temp)/'in.zip'
        size=0
        with path.open('xb') as out:
            while chunk:=file.file.read(1024*1024):
                size+=len(chunk)
                if size>archive.MAX_ARCHIVE_BYTES:
                    raise ValueError('项目包超过大小上限')
                out.write(chunk)
        return archive.restore(path)

@app.get(P+'/archive')
def download_project(pid:str):
    s.project(pid)
    path=archive.create(pid)
    return FileResponse(path,media_type='application/zip',filename=f'jingchang-{pid}.zip',
                        background=BackgroundTask(path.unlink,missing_ok=True))

@app.get(P+'/budget')
def read_budget(pid:str):
    s.project(pid)
    return budget.read(pid)

@app.post(P+'/budget')
def set_budget(pid:str,body:Budget,req:Request):
    s.project(pid)
    return budget.set_limit(pid,body.limit_cents,body.block_unpriced,actor(req))

@app.post(P+'/animatic')
def export_board(pid:str,body:Render,req:Request):
    return animatic.render(pid,body.rev,actor(req))

@app.get(P)
def state(pid:str):
    return {'version':log.revision(),'project':s.project(pid),'assets':[a for a in s.list_assets(pid) if a['kind']!='audio'],'events':log.list_events(pid),
            'prompts':s.all_rows("select id,title,text,category from prompts where project=? order by updated desc",pid),
            'jobs':jobs.history(pid),'paused':log.paused(pid)}

@app.post(P+'/event')
def record(pid:str,body:Note,req:Request):
    s.project(pid)
    for aid in body.inputs+body.outputs:
        s.asset(aid,pid)
    return {'seq':log.emit(pid,actor(req),**body.model_dump())}

@app.post(P+'/pause')
def hold(pid:str,body:Hold,req:Request):
    s.project(pid)
    with s.db() as c:
        c.execute("insert or replace into prefs values (?,?)",('pause:'+pid,str(int(body.paused))))
        log.emit(pid,actor(req),'生成','暂停新生成' if body.paused else '允许继续生成','已受理的任务仍会查询和收片。',connection=c)
    return {'paused':body.paused}

@app.post(P+'/prompts')
def save_prompt(pid:str,p:SavePrompt,req:Request):
    s.project(pid)
    p.id=p.id or s.uid()
    if not re.fullmatch(r'[\w-]{1,100}',p.id) or not p.title.strip() or not p.text.strip():
        raise ValueError('请检查标题和正文')
    with s.db() as c:
        c.execute("insert or replace into prompts values (?,?,?,?,?,?)",(pid,p.id,p.title,p.text,p.category,time.time()))
        log.emit(pid,actor(req),'策划','保存提示词 · '+p.title,text=p.text,params={'分类':p.category},connection=c)
    return p

@app.delete(P+'/prompts/{key}')
def remove_prompt(pid:str,key:str,req:Request):
    p=s.one("select * from prompts where project=? and id=?",pid,key)
    with s.db() as c:
        c.execute("delete from prompts where project=? and id=?",(pid,key))
        log.emit(pid,actor(req),'策划','移出提示词库 · '+p['title'],text=p['text'],connection=c)
    return {'ok':True}

@app.get(P+'/doc/{key}')
def doc(pid:str,key:str):
    s.project(pid)
    items=s.all_rows("select * from docs where project=? and key=?",pid,key)
    return {'value':json.loads(items[0]['value']),'rev':items[0]['rev']} if items else {'value':None,'rev':0}

@app.post(P+'/doc/{key}')
def update_doc(pid:str,key:str,d:Document,req:Request):
    s.project(pid)
    if not re.fullmatch(r'board|cut|review-[\w-]{1,180}',key):
        raise ValueError('未知文档')
    stage='分镜' if key=='board' else ('剪辑' if key=='cut' else '审片')
    v=d.value
    if key=='board':
        if not isinstance(v,dict) or not isinstance(v.get('graph'),dict) or not all(isinstance(v['graph'].get(k),list) for k in ['cards','links']):
            raise ValueError("分镜文档格式不正确")
        if not all(isinstance(card,dict) and all(f in card for f in ('id','kind','title','text','seconds','position')) and isinstance(card['text'],str) and isinstance(card['title'],str) and isinstance(card['position'],dict) for card in v['graph']['cards']):
            raise ValueError("请检查分镜节点格式")
    elif not isinstance(v,list) or not all(isinstance(item,dict) for item in v):
        raise ValueError("请检查标记或剪辑序列格式")
    elif key=='cut':
        for x in v:
            Clip.model_validate(x)
    elif not all(isinstance(x.get('time'),(float,int)) and isinstance(x.get('text'),str) and isinstance(x.get('id'),str) for x in v):
        raise ValueError('请检查审片标记')
    raw=s.js(v)
    with s.db() as c:
        c.execute('begin immediate')
        old=c.execute("select rev,value from docs where project=? and key=?",(pid,key)).fetchone()
        if old and old['value']==raw:
            return {'rev':old['rev']}
        if d.rev!=(old['rev'] if old else 0):
            raise HTTPException(409,detail='文档更新冲突，已载入服务器版本。本地修改保存在浏览器备份中。')
        c.execute("insert or replace into docs values (?,?,?,?)",(pid,key,raw,d.rev+1))
        before=json.loads(old['value']) if old else None
        snap=note=''
        if key=='board':
            def script(g):
                return [{k:v for k,v in z.items() if k!='position'} for z in g['graph']['cards']],g['graph']['links']
            if before and script(v)==script(before):
                return {'rev':d.rev+1}
            cards=v['graph']['cards']
            snap='\n\n'.join(str(x['title'])+'  '+str(x['seconds'])+'s\n'+x['text'] for x in cards)
            note=f"共 {len(cards)} 个节点"
        elif key=='cut':
            snap='\n'.join(f"{x['asset']}  {x['start']} – {x['end']} 秒" for x in v)
            note=f"共 {len(v)} 个片段"
        else:
            snap='\n'.join(f"{x['time']:.2f} 秒  {x['text']}" for x in v)
            note=f"共 {len(v)} 个标记"
        if old or actor(req)=='Codex' or note not in ('共 0 个节点','共 0 个标记','共 0 个片段'):
            log.emit(pid,actor(req),stage,{'分镜':'更新镜头设计','审片':'更新审片笔记','剪辑':'调整剪辑序列'}[stage],note,text=snap,params={'文档':key,'版本':str(d.rev+1)},connection=c)
    return {'rev':d.rev+1}

def folder(pid,sub):
    s.project(pid)
    target=s.DATA/'projects'/pid/sub
    target.mkdir(parents=True,exist_ok=True)
    return target

@app.post(P+'/upload')
def upload(pid:str,file:UploadFile,req:Request):
    name=Path(file.filename or '未命名')
    ext=name.suffix.lower()
    images=('.png','.webp','.jpg','.jpeg')
    if ext not in (*images,'.mp4','.mov','.webm','.m4v'):
        raise ValueError('支持 PNG、JPEG、WebP、MP4、MOV、WebM')
    if not file.size or file.size>(64*1024**2 if ext in images else 1024**3):
        raise ValueError('文件为空或超过上限，图片上限 64 MB，视频 1 GB')
    dest=folder(pid,'imports')/(s.uid()+ext)
    with dest.open('xb') as f:
        shutil.copyfileobj(file.file,f)
    try:
        if (media.inspect_file(dest)['kind']=='image')!=(ext in images):
            raise ValueError('文件格式与扩展名不符')
        a=s.add_file(pid,dest,name.stem[:120],'导入','本地导入')
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    log.emit(pid,actor(req),'设定' if a['kind']=='image' else '生成','导入 · '+a['name'],outputs=[a['id']])
    return a

@app.post(P+'/capture')
def frame(pid:str,b:Capture,req:Request):
    src=s.asset(b.asset,pid)
    if src['kind']!='video' or b.time>src['duration']+0.5:
        raise ValueError('请检查视频和截取时间')
    dest=folder(pid,'frames')/(s.uid()+'.png')
    media.capture(Path(src['path']),dest,b.time)
    cat={'first':'首帧','last':'尾帧','save':'截帧'}[b.role]
    code=min(b.time,src['duration'])
    label=f"{src['name']} · {code:.2f}s"
    a=s.add_file(pid,dest,label,cat,'视频取帧')
    log.emit(pid,actor(req),'分镜','提取'+cat+' · '+src['name'],f'{code:.3f} 秒，原画幅 PNG。',[src['id']],[a['id']],params={'时间':f'{code:.3f} 秒','用途':cat})
    return a

@app.post(P+'/concat')
def cut(pid:str,e:Edit,req:Request):
    clips=[]
    for x in e.clips:
        a=s.asset(x.asset,pid)
        if a['kind']!='video' or x.start>=x.end or x.end>a['duration']+0.1:
            raise ValueError('请检查视频入点、出点')
        clips.append((Path(a['path']),x.start,min(a['duration'],x.end)))
    dest=folder(pid,'exports')/(s.uid()+'.mp4')
    inputs=[x.asset for x in e.clips]
    detail={f'片段 {i+1}':f'{x.asset}  {x.start:.3f} – {x.end:.3f} 秒' for i,x in enumerate(e.clips)}
    title='导出 · '+e.name
    log.emit(pid,actor(req),'剪辑',title,'本机 FFmpeg 编码中',inputs,params=detail,status='进行中')
    try:
        media.concat(clips,dest)
        a=s.add_file(pid,dest,e.name,'剪辑','本机导出',min(1,clips[0][2]-clips[0][1]))
    except Exception:
        log.emit(pid,actor(req),'剪辑',title,'导出失败，原素材未变更',inputs,status='失败')
        raise
    log.emit(pid,actor(req),'剪辑',title,f"{len(clips)} 个片段 · {a['duration']:.2f} 秒",inputs,[a['id']],params=detail)
    return a

@app.post(P+'/preview')
def preview(pid:str,spec:Spec,req:Request):
    r=jobs.preview(pid,spec.model_dump())
    desc=jobs.summary(spec.model_dump(),r['price'])
    log.emit(pid,actor(req),'生成','核对参数 · '+spec.model,'只检查参数与费用，未提交。',spec.inputs,[],spec.prompt,desc,'待确认',r['id'])
    return r

@app.get('/api/jobs/{jid}')
def get_job(jid:str):
    return jobs.public_job(jobs._get(jid))

@app.post('/api/jobs/{jid}/confirm')
def confirm(jid:str,d:Agree,req:Request):
    return jobs.confirm(jid,actor(req))

@app.post('/api/jobs/{jid}/recover')
def recover(jid:str,req:Request):
    r=jobs.recover(jid)
    log.emit(jobs._get(jid)['project'],actor(req),'生成','查询原单','仅按原任务号查询或下载。',job=jid)
    return r

_locks=[threading.Lock() for i in range(32)]
@app.get('/media/{aid}')
def original(aid:str,download:bool=False):
    a=s.asset(aid)
    path=Path(a['path'])
    name=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',a['name'])+path.suffix if download else None
    return FileResponse(path,filename=name)

def render(aid,typ):
    a=s.asset(aid)
    path=Path(a['path'])
    out=s.CACHE/f"{a['id']}_{typ}_{path.stat().st_mtime_ns}.jpg"
    with _locks[hash(aid)%32]:
        if not out.exists():
            if typ=='strip':
                if a['kind']!='video':
                    raise ValueError('需要视频素材')
                media.strip(path,out,12)
            else:
                media.thumbnail(path,out,a['focus'],1080 if typ=='large' else 480)
    return FileResponse(out,headers={'Cache-Control':'private, max-age=86400'})

@app.get('/thumb/{aid}')
def thumb(aid:str):
    return render(aid,'thumb')
@app.get('/poster/{aid}')
def poster(aid:str):
    return render(aid,'large')
@app.get('/strip/{aid}')
def strip(aid:str):
    return render(aid,'strip')

app.mount('/', StaticFiles(directory=DIST,html=True,check_dir=False),name='ui')
