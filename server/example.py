"""Build an original, deterministic, offline storyboard. No bundled user assets."""
from pathlib import Path
from random import Random
import math
import time
import shutil
from PIL import Image, ImageDraw, ImageFilter

from . import store as s, animatic, logbook


def _color(a,b,k):
    k=max(0,min(k,1))
    return tuple(round(x*(1-k)+y*k) for x,y in zip(a,b))


def plate(index:int,path:Path):
    """Layered landscape illustration for the sample, drawn from primitives."""
    rng=Random(404+index)
    w,h=1920,1080
    horizon=744
    top,low,sun=[
        ((11,19,46),(247,122,79),(255,205,117)),
        ((13,12,41),(203,71,71),(255,160,78)),
        ((6,29,55),(110,173,185),(246,231,175)),
    ][index]
    scene=Image.new('RGB',(w,h))
    d=ImageDraw.Draw(scene)
    for y in range(h):
        k=(y/horizon)**1.6 if y<horizon else .58*(1-(y-horizon)/(h-horizon))
        d.line((0,y,w,y),fill=_color(top,low,k))
    cx,cy,rad=[(1270,424,249),(750,565,485),(1010,580,110)][index]
    for _ in range(900):
        x,y=rng.randrange(w),rng.randrange(620)
        d.point((x,y),fill=_color(top,(255,255,245),rng.uniform(.3,1)))
    glow=Image.new('L',(w//3,h//3))
    ImageDraw.Draw(glow).ellipse(((cx-rad)//3,(cy-rad)//3,(cx+rad)//3,(cy+rad)//3),fill=230)
    for blur in (72,19,4):
        mask=glow.filter(ImageFilter.GaussianBlur(blur)).resize((w,h))
        scene.paste(sun,(0,0,w,h),mask)
    d.ellipse((cx-rad,cy-rad,cx+rad,cy+rad),fill=sun)
    size=int(rad*.976)
    offset=(20,-9,16)[index]
    d.ellipse((cx-size+offset,cy-size-20,cx+size+offset,cy+size-20),fill=_color(top,(0,0,0),.55))
    for r in (rad+53,rad+63,rad+280):
        d.arc((cx-r,cy-r,cx+r,cy+r),16,292,fill=_color(sun,top,.38),width=1)
    for _ in range(200):
        y=rng.randint(470,745)
        x=rng.randint(-250,w)
        if abs(cx-x)<rad and y<cy+rad-48:
            continue
        d.line((x,y,x+rng.randint(40,370),y),fill=_color(low,sun,rng.uniform(.04,.43)))
    def ridge(x1, y1, x2, y2, noise):
        if x2-x1<6:return [(x1,y1)]
        x=(x1+x2)//2
        y=round((y1+y2)/2+rng.uniform(-noise,noise))
        return ridge(x1,y1,x,y,noise*.61)+ridge(x,y,x2,y2,noise*.61)
    for z in range(6):
        color=_color(low,top,.38+.115*z)
        base=585+z*24
        profile=[]
        for i in range(4):
            def level(j):
                return int(base-(abs(j-2)**1.8)*(65-z*4)+(65 if j%2 else 0))
            profile+=ridge(i*480,level(i),(i+1)*480,level(i+1),153-z*15)
        profile.append((w,level(4)))
        d.polygon(profile+[(w,horizon),(0,horizon)],fill=color)
        for (x,y),(x2,y2) in zip(profile,profile[1:]):
            if (x-cx)*(y2-y)>0:
                d.polygon([(x,y),(x2,y2),(x+rng.randint(-7,7),y+abs(y2-y)*2)],fill=_color(color,sun,.19))
    for _ in range(2900):
        y=rng.randrange(horizon,h)
        x=rng.randrange(w)
        dy=(y-horizon)/(h-horizon)
        lit=abs(x-cx+dy*163)<rng.uniform(6,65+dy*145)
        d.line((x,y,x+rng.randint(2,int(22+dy*80)),y),fill=_color(top,sun if lit else low,rng.uniform(.14,.88) if lit else rng.uniform(.13,.37)),width=1+int(dy*2))
    ink=(6,10,22)
    flip=index==1
    x0=1420 if flip else 390
    for i in range(3):
        y=820+i*97
        pts=ridge(0,y+(-103 if not flip else 109),w,y+(100 if not flip else -109),102)
        d.polygon(pts+[(w,h),(0,h)],fill=_color(top,ink,.47+i*.26))
    base=840
    tower=[276,389,190][index]
    y=base-tower
    d.polygon([(x0-34,base),(x0-16,y),(x0+17,y),(x0+34,base)],fill=ink)
    for dp in range(0,tower,27):
        d.line((x0-18,y+dp,x0+18,y+dp),fill=_color(ink,low,.2),width=3)
    d.rectangle((x0-38,y-9,x0+38,y+2),fill=ink)
    d.rectangle((x0-25,y-40,x0+25,y-9),fill=ink)
    d.rectangle((x0-22,y-34,x0+22,y-18),fill=sun)
    d.line((x0,y-34,x0,y-18),fill=ink,width=4)
    d.polygon([(x0-35,y-40),(x0,y-71),(x0+35,y-40)],fill=ink)
    d.line((x0,y-90,x0,y-50),fill=ink,width=4)
    d.ellipse((x0-2,y-94,x0+2,y-90),fill=sun)
    for _ in range(9):
        x,y=rng.randrange(680,1160),rng.randrange(360,530)
        b=rng.randint(7,22)
        d.line([(x-b,y-3),(x-4,y),(x,y+4),(x+4,y),(x+b,y-6)],fill=ink,width=3)
    for _ in range(1400):
        x,y=rng.randint(0,w),rng.randint(0,h)
        d.point((x,y),fill=_color(scene.getpixel((min(x,w-1),min(y,h-1))),sun,.23))
    scene.resize((1280,720),Image.Resampling.LANCZOS).save(path)


def create_demo(actor='手动'):
    pid=s.uid()
    folder=s.DATA/'projects'/pid
    name='日蚀灯塔 · 离线样片'
    folder.mkdir(parents=True)
    try:
        with s.db() as db:
            db.execute('insert into projects values(?,?,?)',(pid,name,time.time()))
        logbook.emit(pid,actor,'策划','日蚀灯塔','三镜无声短片。看守人等来一次日全食，旧灯塔成为海岸唯一的光。')
        cards=[]
        for i,(title,sec,text) in enumerate([
            ('余晖',3,'暮色海湾全景。灯塔在左，太阳在右，层叠的山脊把视线引向海面。'),
            ('暗潮',2,'切换至低角度，黑色日轮逼近海面，信号灯仍亮着。'),
            ('回光',3,'天光转冷。鸟群飞离灯塔，在潮声来临前停留三秒。')
        ]):
            path=folder/f'plate-{i+1}.png'
            plate(i,path)
            a=s.add_file(pid,path,title,'场景','镜场程序绘制',rank=i+1)
            logbook.emit(pid,'系统','设定',title,'由本机程序绘制的原创示例图。',outputs=[a['id']],text=text)
            cards.append(dict(id=f'shot-{i}',kind='shot',title=title,text=text,seconds=sec,
                              position={'x':48+440*i,'y':60},first=a['id'],scene='海岸'))
        links=[dict(id=f'link-{i}',source=cards[i]['id'],target=cards[i+1]['id']) for i in range(2)]
        board=dict(graph=dict(cards=cards,links=links),active=cards[0]['id'])
        with s.db() as db:
            db.execute('insert into docs values(?,?,?,1)',(pid,'board',s.js(board)))
            db.execute('insert into prompts values(?,?,?,?,?,?)',(pid,s.uid(),'日蚀灯塔 · 视觉基调',
                       '海岸灯塔与黑色日轮。大面积留白，剪影层次清晰，琥珀色反光与深蓝阴影形成对比。','场景',time.time()))
        logbook.emit(pid,'系统','分镜','三个镜头 · 8 秒','可在分镜画布修改画面和时长，再从预演页渲染新版本。',
                     inputs=[c['first'] for c in cards],params={'文档':'board','版本':'1'})
        asset=animatic.render(pid,1,'系统')
        aid=asset['id']
        logbook.emit(pid,'系统','审片','检查切点','3 秒切至日蚀特写，5 秒切回黎明。点击时间可定位画面。',inputs=[aid])
        logbook.emit(pid,'系统','交付','日蚀灯塔 · 离线样片','三张静帧按分镜时长合成。全程离线，无付费任务。',outputs=[aid],inputs=[c['first'] for c in cards])
        return s.project(pid)
    except Exception:
        with s.db() as db:
            for table in ('events','assets','docs','prompts'):
                db.execute(f'delete from {table} where project=?',(pid,))
            db.execute('delete from projects where id=?',(pid,))
        shutil.rmtree(folder,ignore_errors=True)
        raise
