"""Optional UI acceptance test. Uses disposable data and blocks provider calls."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import parse_qs, unquote, urlsplit
import wave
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
def forbidden(*args, **kwargs):
    raise AssertionError("Provider actions are disabled in the browser smoke test")
jobs.preview = jobs.preflight = jobs.confirm = jobs.recover = forbidden
uvicorn.run(app, host="127.0.0.1", port=int(os.environ["JINGCHANG_PORT"]), access_log=False)
"""


def read_project(page, base, suffix=""):
    """Only inspect the disposable project's persisted data, never drive edits by API."""
    pid, = parse_qs(urlsplit(page.url).query)["project"]
    assert re.fullmatch(r"[a-f0-9]{32}", pid)
    response = page.request.get(f"{base}/api/p/{pid}{suffix}", headers={"X-Studio": "1"}, max_redirects=0)
    assert response.ok, (response.status, suffix)
    return response.json()


def posted(page, suffix, action):
    with page.expect_response(lambda r: r.request.method == "POST" and urlsplit(r.url).path.endswith(suffix),
                              timeout=45000) as event:
        action()
    response = event.value
    assert response.ok, (response.status, suffix)
    return response.json()


def check_plans(page, base, click, shot, cli):
    board = read_project(page, base, "/doc/board")
    cards = board["value"]["graph"]["cards"]
    frames = [card["first"] for card in cards]
    assert [card["seconds"] for card in cards] == [3, 2, 3]
    assert len(set(frames)) == 3
    click("批量制片")
    model = page.get_by_label("批量模型", exact=True)
    expect(model).to_have_value("kling-v4.5-preview-line-b1080")
    invalid = posted(page, "/batches/plan", lambda: click("检查计划"))
    expect(page.locator(".batch-plan")).to_contain_text("个镜头需要调整")
    assert [item["number"] for item in invalid["items"] if item["error"]] == [2]
    assert "时长" in invalid["items"][1]["error"]
    shot("batch-duration")
    model.select_option(value="codex-image")
    plan = posted(page, "/batches/plan", lambda: click("检查计划"))
    expect(page.locator(".batch-plan")).to_contain_text("离线检查通过")
    assert plan["rev"] == board["rev"] and plan["model"] == "codex-image"
    assert plan["status"] == "plan" and plan["codex_quota"] == 3
    for item, card in zip(plan["items"], cards, strict=True):
        assert item["shot"] == card["id"] and item["title"] == card["title"]
        assert item["inputs"] == [card["first"]] and card["text"] in item["prompt"]
        assert not (item["job"] or item["results"] or item["error"])
    assert not read_project(page, base)["jobs"]
    assert not read_project(page, base, "/batches")["batches"]
    shot("batch-plan")
    saved = posted(page, "/batches/draft", lambda: click("保存计划"))
    assert saved["status"] == "draft" and saved["id"]
    expect(page.locator(".batch-plan")).to_contain_text("只读记录")
    pid, = parse_qs(urlsplit(page.url).query)["project"]
    shared = cli("-p", pid, "batch-plan", "kling-v4.5-preview-line-b1080", "--save")
    assert shared["web_url"] == f"{base}/?project={pid}&batch={shared['id']}"
    expect(page.locator(".batch-history button")).to_have_count(2, timeout=12000)
    assert saved["id"] in page.url  # Following activity must not interrupt the draft under review.
    page.goto(shared["web_url"])
    expect(page.locator(".batch-error-text")).to_contain_text("时长")
    assert not read_project(page, base)["jobs"]
    assert read_project(page, base)["events"][0]["actor"] == "Codex"
    shot("batch-shared")
    return frames


def check_continuity(page, base, frames, shot):
    by_id = page.get_by_test_id
    by_id("continuity-open").click()
    by_id("continuity-location").click()
    for i in (1, 2, 3):
        by_id(f"continuity-row-{i}").get_by_role("checkbox").set_checked(i != 2)
    by_id("continuity-asset").select_option(value=frames[0])
    bind = by_id("continuity-bind")
    posted(page, "/doc/board", bind.click)
    report = read_project(page, base, "/continuity")
    assert [i["order"] for i in report["issues"] if i["code"] == "reference_gap"] == [2]
    gap = by_id("continuity-row-2").locator(".jco-issue").filter(has_text="缺少前后镜共用的场景图")
    expect(gap).to_be_visible()
    shot("continuity-gap")
    by_id("continuity-all").check()
    by_id("continuity-asset").select_option(value=frames[0])
    posted(page, "/doc/board", bind.click)
    report = read_project(page, base, "/continuity")
    assert [s["first"] for s in report["shots"]] == frames
    assert all(s["references"] == [{"kind": "location", "assetId": frames[0]}] for s in report["shots"])
    assert not any(i["code"] == "reference_gap" for i in report["issues"])
    expect(by_id("continuity-row-2").locator(".jco-images img")).to_have_count(1)
    expect(gap).to_have_count(0)
    shot("continuity-bound")
    by_id("continuity-close").click()


def check_quality(page, click, shot, download):
    click("智能审片")
    threshold = page.get_by_label("画面冻结阈值（秒）")
    threshold.fill("0")
    expect(page.locator(".jcq-scan")).to_be_disabled()
    threshold.fill("1.5")
    report = posted(page, "/quality", lambda: click("开始检查"))
    assert not report["audio"] and abs(report["duration"] - 9) < .05
    assert any(f["kind"] == "freeze" and f["end"] - f["start"] >= 1.49 for f in report["findings"])
    expect(page.locator(".jcq-row")).to_have_count(len(report["findings"]))
    page.locator(".jcq-locate").last.click()
    shot("quality")
    convert = page.locator(".jcq footer button")
    expect(convert).to_contain_text("全部转为批注")
    convert.click()
    expect(page.locator(".jcr-note.is-editing textarea")).to_have_value(re.compile("【技术疑点】"))
    srt = download(lambda: click("SRT"), "quality.srt").read_text(encoding="utf-8-sig")
    assert "检查灯塔亮度" in srt and "画面冻结" in srt
    assert srt.count("【技术疑点】") == len(report["findings"])
    shot("quality-notes")
    click("智能审片")
    expect(convert).to_be_disabled()
    expect(convert).to_contain_text("已全部写入时间笔记")
    click("关闭智能审片")
    return report


def local_media(page, base, aid):
    assert re.fullmatch(r"[a-f0-9]{32}", aid)
    response = page.request.get(base + "/media/" + aid, max_redirects=0)
    assert response.ok
    return response.body()


def check_bounce(path):
    """Decode actual exported audio, including silence outside the two-second tone."""
    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_streams", "-of", "json", path
    ], timeout=15)
    streams = {s["codec_type"]: s for s in json.loads(probe)["streams"]}
    video, audio = streams["video"], streams["audio"]
    assert (video["codec_name"], video["width"], video["height"]) == ("h264", 1280, 720)
    assert (audio["codec_name"], audio["sample_rate"], audio["channels"]) == ("aac", "48000", 2)
    assert all(abs(float(s["duration"]) - 9) < .05 for s in (audio, video))
    pcm = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", path,
        "-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"
    ], timeout=20)
    samples = [v for v, in struct.iter_unpack("<h", pcm)]
    assert max(map(abs, samples[2000:6000] + samples[30000:34000])) < 16
    middle = samples[12000:20000]  # 1.50–2.50 s at 8 kHz, away from fades and AAC priming.
    assert max(map(abs, middle)) > 500
    assert 437 <= sum(a <= 0 < b for a, b in zip(middle, middle[1:])) <= 443


def check_mixer(page, base, root, click, shot, video):
    sound = root / "测试音 440Hz.wav"
    # Repeat a 100 ms block containing exactly 44 cycles, with no phase discontinuity.
    block = struct.pack("<4800h", *(round(6400 * math.sin(math.tau * 440 * n / 48000)) for n in range(4800)))
    with wave.open(str(sound), "wb") as output:
        output.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        output.writeframes(block * 20)

    original = hashlib.sha256(local_media(page, base, video)).digest()
    click("混音台")
    mixer = page.locator(".jc-mixer")
    mixer.get_by_label("选择视频素材", exact=True).select_option(value=video)
    upload = mixer.locator('input[type="file"]')
    source = posted(page, "/mix/sources", lambda: upload.set_input_files(sound))
    assert source["duration"] == 2
    expect(mixer.locator(".jcm-clip")).to_have_count(1)
    for field, value in (("视频起点", "1"), ("淡入", "0.1"), ("淡出", "0.2")):
        mixer.get_by_label(field + "秒数").fill(value)
    name = mixer.get_by_label("成片名称")
    name.fill("")
    expect(mixer.locator(".jcm-primary")).to_be_disabled()
    name.fill("日蚀灯塔 · 混音验收")
    saved = posted(page, "/mix", lambda: click("保存工程"))
    doc = read_project(page, base, "/mix")
    assert doc["rev"] == saved["rev"] and doc["value"]["video"] == video
    track, = doc["value"]["tracks"]
    assert (track["asset"], track["offset"], track["fade_in"], track["fade_out"]) == (source["id"], 1, .1, .2)
    expect(mixer.locator(".jcm-status")).to_contain_text("已保存")
    shot("mix")
    result = posted(page, "/mix/render", lambda: click("渲染新版本"))
    assert result["kind"] == "video" and result["id"] != video
    expect(page.locator(".jc-player video")).to_have_attribute("src", result["url"], timeout=30000)
    assert hashlib.sha256(local_media(page, base, video)).digest() == original
    mixed = root / "mixed.mp4"
    mixed.write_bytes(local_media(page, base, result["id"]))
    check_bounce(mixed)
    shot("mix-render")
    return result, source, original


def check_restored(page, base, root, frames, report, evidence, click, shot):
    result, source, original = evidence
    state = read_project(page, base)
    assert not state["jobs"]
    report_copy = read_project(page, base, "/continuity")
    stills = [s["first"] for s in report_copy["shots"]]
    assert len(set(stills)) == 3 and set(stills).isdisjoint(frames)
    assert all(s["references"] == [{"kind": "location", "assetId": stills[0]}] for s in report_copy["shots"])
    videos = {a["id"]: a for a in state["assets"] if a["kind"] == "video"}
    assert len(videos) == 3 and result["id"] not in videos and report["asset"] not in videos
    version, = [key for key, a in videos.items() if a["name"] == result["name"]]
    assert local_media(page, base, version) == (root / "mixed.mp4").read_bytes()
    clips = sorted(set(videos) - {version})
    notes = read_project(page, base, "/doc/review-" + "-".join(clips))["value"]
    text = "\n".join(n["text"] for n in notes)
    assert "检查灯塔亮度" in text and text.count("【技术疑点】") == len(report["findings"])
    assert all(not n.get("asset") or n["asset"] in clips for n in notes)
    mix = read_project(page, base, "/mix")["value"]
    assert mix["video"] in clips and hashlib.sha256(local_media(page, base, mix["video"])).digest() == original
    track, = mix["tracks"]
    sound, = read_project(page, base, "/mix/sources")["sources"]
    assert track["offset"] == 1 and track["asset"] == sound["id"] != source["id"]
    assert local_media(page, base, sound["id"]) == (root / "测试音 440Hz.wav").read_bytes()
    click("混音台")
    expect(page.get_by_label("选择视频素材", exact=True)).to_have_value(mix["video"])
    page.locator(".jcm-clip").press("Enter")
    expect(page.get_by_label("视频起点秒数")).to_have_value("1")
    shot("mix-restored")
    page.get_by_title("关闭混音", exact=True).click()


def exercise(pw, base, root, captures, channel, cli):
    errors = []
    browser=pw.chromium.launch(channel=channel,headless=True,args=['--no-proxy-server','--disable-gpu','--mute-audio'])
    page=browser.new_page(viewport={'width':1600,'height':960},accept_downloads=True)
    page.set_default_timeout(20000)
    def guard(route):
        u=route.request.url
        if u==base+'/api/remote':
            return route.fulfill(json={'ready':False,'models':{}})
        path=unquote(urlsplit(u).path)
        if (u.startswith(base+'/') and not re.search('/(auth|preview|confirm|recover|remote)(/|$)',path)) or u.startswith(('blob:', 'data:')):
            return route.continue_()
        errors.append('Blocked request')
        return route.abort()
    page.context.route('**/*',guard)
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
        src=parse_qs(urlsplit(page.url).query)["project"]

        shot('studio',4500)
        page.keyboard.press('Space')
        page.wait_for_timeout(950)
        assert page.locator('.jc-player video').evaluate("v=>v.currentTime")>.25
        page.keyboard.press('Space')
        frames=check_plans(page,base,click,shot,cli)
        page.locator('.jc-dock').get_by_role('button',name='分镜画布',exact=True).click()
        page.locator('.react-flow__node').first.wait_for()
        shot('board',1150)
        check_continuity(page,base,frames,shot)
        page.locator('.jb-duration input').fill('4')
        click('预演')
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
        report=check_quality(page,click,shot,download)
        click('剪辑台')
        click('添加片段')
        click('交接文件')
        xml=download(lambda:page.get_by_text('FCP 7 XML',exact=False).first.click(),'edit.xml')
        assert 'xmeml' in xml.read_text(encoding='utf-8-sig')
        shot('cut')
        page.keyboard.press('Escape')
        page.keyboard.press('Escape')
        evidence=check_mixer(page,base,root,click,shot,report["asset"])
        click('预演')
        arc=download(lambda:click('导出项目包'),'check.zip')
        with zipfile.ZipFile(arc) as z: assert not z.testzip()
        page.locator('input[accept=".zip"]').set_input_files(arc)
        page.wait_for_url(lambda url:parse_qs(urlsplit(url).query).get("project") not in (None,src),timeout=30000)
        page.locator('.jc-player video').wait_for()
        shot('restore')
        check_restored(page,base,root,frames,report,evidence,click,shot)
        page.goto(base+'/?project=default')
        page.locator('.first-tools').get_by_text('导入剧本').click()
        click('试用格式示例')
        page.get_by_text('2 场 · 3 镜头 · 12 秒').wait_for()
        shot('import')
        click('追加 3 个镜头')
        click('预演')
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
            def cli(*argv):
                out = subprocess.check_output([args.server_python, "-B", "director.py", *argv],
                                              cwd=REPO, env=env, timeout=30)
                return json.loads(out)

            with sync_playwright() as pw:
                exercise(pw, base, root, args.screenshots, args.channel, cli)
        finally:
            process.terminate()
            process.wait(timeout=20)


if __name__ == "__main__":
    main()
