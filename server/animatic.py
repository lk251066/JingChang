"""Render a timing proof from a specific saved board revision. No provider or network calls."""
from pathlib import Path
import json
import math
import tempfile
import threading

from PIL import Image, ImageOps

from . import store as s, logbook, media


_BUSY = set()
_LOCK = threading.Lock()
FPS = 24


def plan(pid, rev):
    s.project(pid)
    rows = s.all_rows("select value,rev from docs where project=? and key='board'",pid)
    if not rows or rows[0]['rev'] != rev:
        raise ValueError('分镜版本已变化，请更新制片页后重试')
    cards = json.loads(rows[0]['value'])['graph']['cards']
    shots = [c for c in cards if c.get('kind') == 'shot']
    if not 1 <= len(shots) <= 32:
        raise ValueError('动态分镜支持 1 到 32 个镜头')
    steps, elapsed, total = [], 0.0, 0
    for n, shot in enumerate(shots, 1):
        seconds = shot.get('seconds')
        if type(seconds) not in (float,int) or not 0.25 <= seconds <= 60 or not math.isfinite(seconds):
            raise ValueError(f'第 {n} 镜的时长需在 0.25 到 60 秒之间')
        elapsed += seconds
        if elapsed > 180:
            raise ValueError('动态分镜一次最多导出 180 秒')
        ids = []
        for key in ('first','last'):
            aid = shot.get(key)
            if not aid or aid in ids:
                continue
            if not isinstance(aid,str):
                raise ValueError(f'第 {n} 镜的素材编号有误')
            if s.asset(aid,pid)['kind'] != 'image':
                raise ValueError(f'请先从第 {n} 镜的视频中截取画面')
            ids.append(aid)
        if not ids:
            raise ValueError(f'请先为第 {n} 镜指定首帧或尾帧')
        frames = round(elapsed*FPS)-total
        steps.append((ids,frames))
        total += frames
    return steps


def _video(pid, steps, dest):
    """Image files are decoded by Pillow. FFmpeg only receives normalized local PNGs."""
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        folder=Path(folder)
        plates={}
        segments=[]
        for n,(ids,frames) in enumerate(steps):
            for aid in ids:
                if aid in plates:
                    continue
                plate=folder/f'plate-{len(plates)}.png'
                with Image.open(s.asset(aid,pid)['path'],formats=['PNG','JPEG','WEBP']) as image:
                    if image.width*image.height>36_000_000:
                        raise ValueError('分镜图不能超过 3600 万像素')
                    image=ImageOps.exif_transpose(image).convert('RGB')
                    ImageOps.pad(image,(1280,720),method=Image.Resampling.LANCZOS,color='#08090b').save(plate)
                plates[aid]=plate
            args=[*media._FFMPEG, '-filter_complex_threads','2']
            for aid in ids:
                args += ['-threads','1','-framerate',str(FPS),'-i',str(plates[aid])]
            def hold(i):
                return (f'[{i}:v]format=yuv420p,loop=loop={frames-1}:size=1:start=0,'
                        f'setpts=N/({FPS}*TB)[v{i}]')
            if len(ids)==1:
                graph=hold(0)
                label='[v0]'
            else:
                # A dissolve between boards communicates endpoint intent, without inventing motion.
                graph=(hold(0)+';'+hold(1)+';'
                       f"[v0][v1]blend=all_expr='A+(B-A)*clip((N-1)/{frames-1}*2-0.5,0,1)'[out]")
                label='[out]'
            segment=folder/f'{n:02}.mp4'
            media._run([*args,'-filter_complex',graph,'-map',label,'-an','-frames:v',str(frames),
                        '-r',str(FPS),'-c:v','libx264','-threads','3','-preset','veryfast',
                        '-crf','17','-pix_fmt','yuv420p',str(segment)],'分镜编码失败，请检查 FFmpeg 和图片格式',180)
            segments.append(segment)
        playlist=folder/'order.txt'
        playlist.write_text(''.join(f"file '{p.name}'\n" for p in segments),encoding='ascii')
        media._run([*media._FFMPEG,'-f','concat','-safe','1','-i',str(playlist),'-c','copy',
                    '-movflags','+faststart',str(dest)],'分镜连接失败',120)


def render(pid,rev,actor='手动'):
    with _LOCK:
        if pid in _BUSY:
            raise ValueError('本项目已有分镜正在导出')
        _BUSY.add(pid)
    try:
        steps=plan(pid,rev)
        inputs=[k for ids,_ in steps for k in ids]
        params={'版本':str(rev),'镜头':str(len(steps)),'时长':f'{sum(f for _,f in steps)/FPS:.2f} 秒','帧率':'24 fps'}
        title='动态分镜 · V'+str(rev)
        folder=s.DATA/'projects'/pid/'exports'
        folder.mkdir(exist_ok=True,parents=True)
        target=folder/(s.uid()+'.mp4')
        logbook.emit(pid,actor,'剪辑',title,'本机渲染中',inputs=inputs,params=params,status='进行中')
        try:
            _video(pid,steps,target)
            asset=s.add_file(pid,target,title,'分镜','本机 FFmpeg',focus=0)
        except Exception:
            target.unlink(missing_ok=True)
            logbook.emit(pid,actor,'剪辑',title,'渲染未完成，原分镜保留。',inputs=inputs,params=params,status='失败')
            raise ValueError('动态分镜渲染失败，请检查图片及 FFmpeg 配置') from None
        logbook.emit(pid,actor,'剪辑',title,'静帧按镜头时长排列，双帧镜头以叠化过渡。无声预演，未调用生成模型。',inputs,[asset['id']],params=params)
        return asset
    finally:
        with _LOCK:
            _BUSY.discard(pid)
