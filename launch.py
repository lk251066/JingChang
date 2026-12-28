"""在本机后台启动镜场，重复打开只会复用已运行的实例。"""
import os, sys, time, subprocess, webbrowser, urllib.request, json
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout

ROOT=Path(__file__).resolve().parent
PORT=int(os.getenv('JINGCHANG_PORT','8741'))
URL=f'http://127.0.0.1:{PORT}'
DATA=Path(os.getenv("JINGCHANG_DATA",ROOT/'data')).resolve()
def active():
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(URL+'/api/health',timeout=2) as r:
            return json.load(r)['service']=='jingchang'
    except Exception:
        return False
def start():
    DATA.mkdir(exist_ok=True,parents=True)
    weights=ROOT/'models'/'dinov2-small'/'model.onnx'
    if 'JINGCHANG_DINOV2_ONNX' not in os.environ and weights.is_file():
        os.environ['JINGCHANG_DINOV2_ONNX']=str(weights)
    if not (ROOT/'web'/'dist'/'index.html').is_file():
        raise SystemExit('请先在 web 目录执行 npm ci 和 npm run build。')
    if '--serve' in sys.argv:
        in_container = '--container' in sys.argv and os.getenv('JINGCHANG_CONTAINER')=='1'
        bind_addr = '0.0.0.0' if in_container else '127.0.0.1'
        if '--container' in sys.argv and not in_container:
            raise SystemExit('容器参数只能用于容器镜像。')
        with (DATA/'service.log').open('a',encoding='utf-8') as f,redirect_stdout(f),redirect_stderr(f):
            import uvicorn
            from server.app import app
            uvicorn.run(app,host=bind_addr,port=PORT,access_log=False,proxy_headers=False,log_config=None,log_level='warning')
        return
    if not active():
        flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
        subprocess.Popen([sys.executable,'-B','-X','utf8',str(Path(__file__).resolve()),'--serve'],cwd=ROOT,creationflags=flags,start_new_session=os.name!='nt',stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
        for _ in range(60):
            if active():
                break
            time.sleep(.35)
        else:
            raise SystemExit(f'镜场启动失败，请检查端口和 {DATA / "service.log"}')
    if '--headless' not in sys.argv:
        webbrowser.open(URL)
    print(URL)
if __name__=='__main__':
    start()
