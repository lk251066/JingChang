"""Optional UI acceptance test. Uses disposable data and blocks provider calls."""
import argparse
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from playwright.sync_api import sync_playwright, expect

REPO = Path(__file__).resolve().parents[1]
# Never inherit account access or connect to an existing service.
SERVER = """
import os, uvicorn
from server import auth, jobs
from server.app import app
auth.key = lambda name: ""
auth.env_key = lambda name: ""
jobs.codex_local.available = lambda: False
uvicorn.run(app, host="127.0.0.1", port=int(os.environ["JINGCHANG_PORT"]), access_log=False)
"""


def exercise(pw, base, root, captures, channel):
    errors = []
    browser=pw.chromium.launch(channel=channel,headless=True,args=['--no-proxy-server','--disable-gpu','--mute-audio'])
    page=browser.new_page(viewport={'width':1600,'height':960},accept_downloads=True)
    page.set_default_timeout(20000)
    def guard(route):
        u=route.request.url
        if u==base+'/api/remote':
            return route.fulfill(json={'ready':False,'models':{}})
        if (u.startswith(base+'/') and not re.search('/(auth|preview|confirm|recover|remote)(/|$)',u)) or u.startswith(('blob:', 'data:')):
            return route.continue_()
        errors.append('Blocked request')
        return route.abort()
    page.route('**/*',guard)
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('response',lambda r:errors.append(f'HTTP {r.status} '+r.url.split('/')[-1]) if r.status>=400 else None)
    def btn(label):return page.get_by_role('button',name=label,exact=True)
    def click(label):btn(label).click()
    def shot(name,ms=450):
        page.mouse.move(7,8)
        page.wait_for_timeout(ms)
        if captures:
            page.screenshot(path=captures/(name+'.jpg'),quality=93)
        print(name,errors,flush=True)
    def download(action,name):
        with page.expect_download() as item:action()
        path=root/name
        item.value.save_as(path)
        return path
    try:
        page.goto(base+'/?project=default')
        btn('体验离线样片').wait_for()
        shot('welcome')
        click('体验离线样片')
        page.locator('.jc-player video').wait_for(timeout=45000)
        expect(page.locator('.jc-player video')).to_have_js_property('duration',8)
        src=page.url

        shot('studio',4500)
        page.keyboard.press('Space')
        page.wait_for_timeout(950)
        assert page.locator('.jc-player video').evaluate("v=>v.currentTime")>.25
        page.keyboard.press('Space')
        click('分镜画布')
        page.locator('.react-flow__node').first.wait_for()
        shot('board',1150)
        page.locator('.jb-duration input').fill('4')
        click('制片')
        expect(btn('生成动态分镜')).to_be_enabled()
        expect(page.locator('.proof-stats')).to_contain_text('9 秒')
        shot('proof')
        click('生成动态分镜')
        page.locator('.jc-player video').wait_for(timeout=35000)
        expect(page.locator('.jc-player video')).to_have_js_property('duration',9)
        click('对比审片')
        page.locator('.jcr-mark').click()
        page.get_by_placeholder('添加审看意见…').fill('检查灯塔亮度')
        srt=download(lambda:click('SRT'),'markers.srt')
        assert '检查灯塔亮度' in srt.read_text(encoding='utf-8-sig')
        shot('review')
        click('剪辑台')
        click('添加片段')
        click('交接文件')
        xml=download(lambda:page.get_by_text('FCP 7 XML',exact=False).first.click(),'edit.xml')
        assert 'xmeml' in xml.read_text(encoding='utf-8-sig')
        shot('cut')
        page.keyboard.press('Escape')
        page.keyboard.press('Escape')
        click('制片')
        arc=download(lambda:click('导出项目包'),'check.zip')
        with zipfile.ZipFile(arc) as z: assert not z.testzip()
        page.locator('input[accept=".zip"]').set_input_files(arc)
        page.wait_for_url(lambda url:url!=src,timeout=30000)
        page.locator('.jc-player video').wait_for()
        shot('restore')
        page.goto(base+'/?project=default')
        page.locator('.first-tools').get_by_text('导入剧本').click()
        click('试用格式示例')
        page.get_by_text('2 场 · 3 镜头 · 12 秒').wait_for()
        shot('import')
        click('追加 3 个镜头')
        click('制片')
        page.get_by_text('3 个镜头需要补充信息。').wait_for()
        expect(btn('生成动态分镜')).to_be_disabled()
        page.keyboard.press('Escape')
        page.keyboard.press('Control+z')
        page.locator('.jb-empty').wait_for()
        click('提示词')
        shot('prompts')
        click('生成工坊')
        shot('generate')
        page.locator('.worklist').click()
        page.locator('.cr-budget button').first.click()
        page.get_by_label('报价上限（元）').fill('0')
        page.get_by_label('拦截未报价任务').check()
        click('保存预算')
        btn('编辑预算').wait_for()
        shot('budget')
        page.keyboard.press('Escape')
        page.get_by_title('模型连接',exact=True).first.click()
        shot('connections')
        assert not errors,errors
    except Exception:
        shot('failed')
        print(page.locator('body').inner_text()[-600:])
        raise
    finally:
        browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default=None, help="e.g. msedge, chrome")
    parser.add_argument("--server-python", default=sys.executable, help="Python with server dependencies")
    parser.add_argument("--screenshots", type=Path, help="Empty output directory for optional screenshots")
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(exist_ok=False, parents=True)
    if not (REPO / "web/dist/index.html").is_file():
        raise SystemExit("Build the web client first")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "PATHEXT", "TEMP", "TMP"}}
        env.update(JINGCHANG_PORT=str(port), JINGCHANG_DATA=str(root / "data"),
                   HOME=folder, USERPROFILE=folder, LOCALAPPDATA=folder, PYTHONUTF8="1")
        process = subprocess.Popen([args.server_python, "-B", "-c", SERVER], env=env, cwd=REPO)
        try:
            local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Test server did not start")
                try:
                    with local.open(base + "/api/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Health check timed out")
            with sync_playwright() as pw:
                exercise(pw, base, root, args.screenshots, args.channel)
        finally:
            process.terminate()
            process.wait(timeout=20)


if __name__ == "__main__":
    main()
