"""One new project, three shots and two locally drawn takes per shot. No generation orders."""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import httpx
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.example import plate  # noqa: E402


SHOTS = [
    dict(title="最后一线余光", scene="西岸", seconds=4, framing="远景，左塔右日", movement="固定机位",
         intent="先让观众找到灯塔，再把视线引向海面。",
         prompt="落日被黑色圆影遮住，橘色天光从边缘漏出。左下方的灯塔亮起，光束沿山脊缓慢右移。"),
    dict(title="换岗", scene="海峡", seconds=5, framing="靠近塔顶的中远景", movement="反打，保持水平线高度",
         intent="日光降到最低时，灯塔接过照明。让观众看清扫过雾层的光束。",
         prompt="巨大的黑色日轮占据左上方，右侧灯室的光束从暗红雾气中扫过。光束接近镜头时稍亮一次。"),
    dict(title="归航", scene="东岸", seconds=3, framing="大远景，海面留白", movement="切回原轴线，静止收尾",
         intent="以冷色海面回应开场的暖色海面，保留同一座灯塔作为空间坐标。",
         prompt="潮水变成青蓝色，月牙般的日轮贴着群山。灯塔仍在左侧，信号灯最后扫过一次海面。"),
]
PROPOSAL = dict(
    source="agent",
    brief=dict(script="天光被日蚀吞没。岸边的信号灯接替落日，指向归航的水道。",
               duration=12, style="剪影插画。琥珀、绯红、深蓝依次换色。", goal="用一道光连接三次切换。"),
    plan=dict(title="日蚀灯塔 · 接过落日", summary="从左岸建立方向，反打靠近灯塔，回到左岸收束。", shots=SHOTS),
)


def animate(image: Path, target: Path, index: int, alternate: bool):
    """Animate a rotating beacon over the sample landscape. Take B has sea mist."""
    fps = 24
    with Image.open(image) as source:
        bg = source.convert("RGB")
    width, height = bg.size
    if alternate:
        bg = ImageEnhance.Contrast(bg).enhance(0.68).filter(ImageFilter.GaussianBlur(0.9))
    cx = round((1420 if index == 1 else 390) * width / 1920)
    cy = round((840 - (276, 389, 190)[index] - 26) * height / 1080)
    command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", f"{width}x{height}", "-framerate", str(fps), "-i", "pipe:0", "-an",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "3",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-n", str(target)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for frame in range(fps * SHOTS[index]["seconds"]):
            t = frame / (fps * SHOTS[index]["seconds"])
            phase = (t * 1.6 - .9) * (1 if index == 1 else -1)
            if alternate:
                phase *= -1
            dx = (-1 if index == 1 else 1) * width * (.89 - .36 * math.cos(phase))
            dy = height * (.10 + .26 * math.sin(phase))
            spread = height * (.025 + .038 * math.cos(phase))
            mask = Image.new("L", (width // 4, height // 4))
            draw = ImageDraw.Draw(mask)
            for step in range(12, 0, -1):
                fraction = step / 12
                x = (cx + dx * fraction) / 4
                y = (cy + dy * fraction) / 4
                edge = 1 + spread * fraction / 4
                intensity = (1 - fraction) * (74 + 34 * math.cos(phase))
                draw.polygon([(cx / 4, cy / 4 - 1), (x, y - edge), (x, y + edge),
                              (cx / 4, cy / 4 + 1)], fill=round(intensity))
            radius = 3 + 4 * math.exp(-120 * phase * phase)
            x, y = cx / 4, cy / 4
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=180)
            mask = mask.filter(ImageFilter.GaussianBlur(1.8)).resize(bg.size, Image.Resampling.BILINEAR)
            out = bg.copy()
            out.paste((255, 229, 160), (0, 0, width, height), mask)
            encoder.stdin.write(out.tobytes())
    if encoder.returncode:
        raise RuntimeError("本地候选片段编码失败")


def rehearse(client, folder: Path, engine: str):
    def consume(response):
        if not response.is_success:
            raise RuntimeError(f"{response.request.url.path} 请求失败 (HTTP {response.status_code})")
        return response.json()

    if consume(client.get("/api/health")).get("service") != "jingchang":
        raise RuntimeError("未连接到本机镜场")
    available = consume(client.get("/api/p/default/vision"))
    if engine not in available["engines"]:
        raise RuntimeError("请先配置 DINOv2，或选择 --engine baseline")
    project = consume(client.post("/api/projects", json={"name": "接过落日 · 导演与选片演示"}))
    prefix = "/api/p/" + project["id"]
    url = str(client.base_url).rstrip("/") + "/?project=" + project["id"]
    print("制作现场", url, flush=True)

    def post(route, **body):
        return consume(client.post(prefix + "/" + route, json=body))

    def upload(path):
        with path.open("rb") as fp:
            return consume(client.post(prefix + "/upload", files={"file": (path.name, fp)}))["id"]

    proposal = post("directing", **PROPOSAL)
    print("导演提案", url + "&direction=" + proposal["id"], flush=True)
    frames, bindings = [], []
    for i, shot in enumerate(SHOTS):
        path = folder / (shot["title"] + ".png")
        plate(i, path)
        frames.append(path)
        bindings.append({"index": i + 1, "first": upload(path)})
    applied = post("directing/" + proposal["id"] + "/apply", board_rev=0, assignments=bindings)
    ids = applied["card_ids"]
    routing = post("routing/draft", rev=applied["board_rev"], shots=ids, strategy="priority",
                   candidates=[dict(model="kling-v4.5-preview-line-b1080", ratio="16:9", resolution="1080p"),
                               dict(model="h3-preview", ratio="16:9", resolution="480p")],
                   max_cents=560, allow_unpriced=False, locks={ids[1]: "h3-preview"})
    print("只读调度计划", url + "&batch=" + routing["id"], flush=True)
    if any(item["error"] for item in routing["items"]):
        raise RuntimeError("模型目录或预算已变化。请查看只读计划。")
    post("event", stage="生成", title="绘制候选片段", status="进行中",
         note="全部在本机绘制。A 版天气清晰，B 版为带雾的反向扫光。上面的调度计划只用于说明如何分配生成任务。")
    groups = []
    for i, shot in enumerate(SHOTS):
        clips = []
        for version in ("A", "B"):
            video = folder / (shot["title"] + " · " + version + ".mp4")
            animate(frames[i], video, i, version == "B")
            clips.append(upload(video))
        groups.append(dict(shot=ids[i], title=shot["title"], assets=clips,
                           seconds=shot["seconds"], intent="auto", reference=bindings[i]["first"]))
    post("event", stage="生成", title="绘制候选片段", status="完成",
         inputs=[b["first"] for b in bindings], outputs=[aid for g in groups for aid in g["assets"]],
         note="本机程序绘制 6 条候选。没有请求云端模型。")
    visual = post("vision", reference=groups[1]["reference"], candidates=groups[1]["assets"],
                  engine=engine, samples=7, threshold=85)
    print("视觉对比", url + "&vision=" + visual["id"], flush=True)
    report = post("selections", groups=groups, engine=engine)
    print("选片报告", url + "&selection=" + report["id"], flush=True)
    applied = post("selections/" + report["id"] + "/append", rev=0, selection_rev=report["rev"])
    cut = consume(client.get(prefix + "/doc/cut"))
    if cut["rev"] != applied["rev"] or len(cut["value"]) != len(groups):
        raise RuntimeError("剪辑已更改，请在剪辑台核对。")
    movie = post("concat", clips=cut["value"], name="接过落日 · 12 秒预演")
    if abs(movie["duration"] - 12) > .10 or len(consume(client.get(prefix))["jobs"]):
        raise RuntimeError("预演时长或任务记录与离线示例不符，请在制作现场检查。")
    post("quality", asset=movie["id"])
    post("event", stage="交付", title=movie["name"], outputs=[movie["id"]],
         inputs=[part["asset"] for part in cut["value"]],
         note="第 4 秒切至日轮近景，第 9 秒回到海岸。此演示为本机绘制的无声预演。未提交模型生成。")
    print("成片预演", url + "&asset=" + movie["id"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("baseline", "dinov2"), default="baseline")
    parser.add_argument("--operator", choices=("manual", "codex"), default="manual")
    args = parser.parse_args()
    port = int(os.getenv("JINGCHANG_PORT", "8741"))
    headers = {"X-Studio": "1", "X-Operator": args.operator}
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=300, trust_env=False,
                      follow_redirects=False, headers=headers) as client, TemporaryDirectory() as tmp:
        rehearse(client, Path(tmp), args.engine)


if __name__ == "__main__":
    main()
