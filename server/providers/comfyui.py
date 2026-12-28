"""本机 ComfyUI 客户端。只提交内置工作流，不启动服务、管理隧道或下载模型。"""

import io
import os
import re
import uuid

import httpx
from PIL import Image, ImageOps

from . import comfy_images, h3, pi_h3
from ._comfy_progress import ProgressStream


def _address():
    # 只信任进程环境。固定解析 localhost，避免经过 DNS 或代理。
    value = os.environ.get("JINGCHANG_COMFY_URL", "http://127.0.0.1:8188")
    match = re.fullmatch(r"http://(127\.0\.0\.1|localhost|\[::1\]):([1-9][0-9]{0,4})/?",
                         value, flags=re.IGNORECASE | re.ASCII)
    if not match or int(match[2]) > 65535:
        raise ValueError("JINGCHANG_COMFY_URL 只允许带端口的本机 HTTP 地址，例如 http://127.0.0.1:8188")
    host = "[::1]" if match[1] == "[::1]" else "127.0.0.1"
    return f"http://{host}:{match[2]}"


def _client():
    return httpx.Client(base_url=_address(), timeout=httpx.Timeout(80, connect=4),
                        trust_env=False, follow_redirects=False)


def _get(c, path, timeout, shape):
    response = c.get(path, timeout=timeout)
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, shape):
        raise ValueError("ComfyUI 接口返回异常，请核对服务和端口")
    return data


def _stats(c):
    stats = _get(c, "/system_stats", 5, dict)
    system = stats.get("system")
    version = system.get("comfyui_version") if isinstance(system, dict) else None
    if not isinstance(version, str) or not version.strip():
        raise ValueError("未识别到 ComfyUI，请核对服务和端口")
    return stats


def _link():
    # 在传送提示词、参考图或查询任务前，先确认端口对应的服务。
    try:
        with _client() as c:
            _stats(c)
    except httpx.HTTPError:
        raise ValueError("无法访问 ComfyUI，请先启动服务并核对端口") from None


def _alive():
    try:
        _link()
        return True
    except ValueError:
        return False


def catalog():
    return comfy_images.catalog() + pi_h3.catalog() + h3.catalog()


def _flow(mid):
    for flow in (comfy_images, h3, pi_h3):
        if any(m["id"] == mid for m in flow.catalog()):
            return flow
    raise ValueError("不支持此 ComfyUI 型号")


def validate(spec):
    _flow(spec.get("model")).validate(spec)


def _required(graph):
    fields = {"unet_name": "diffusion_models", "clip_name": "text_encoders",
              "vae_name": "vae", "lora_name": "loras", "adapter_name": "loras"}
    return {(folder, node["inputs"][field]) for node in graph.values()
            for field, folder in fields.items() if field in node["inputs"]}


def _inventory(c):
    files = set()
    for group in ("diffusion_models", "text_encoders", "vae", "loras"):
        names = _get(c, "/models/" + group, 18, list)
        files.update((group, n) for n in names if isinstance(n, str))
    types = set(_get(c, "/object_info", 35, dict))
    return files, types


def _availability(spec, files, types):
    names = ["reference.png"] * len(spec.get("inputs", []))
    graph = _flow(spec["model"]).graph(spec, names, 1, "jingchang/inventory")
    missing = [n for _, n in sorted(_required(graph) - files)]
    nodes = sorted({node["class_type"] for node in graph.values()} - types)
    return {"ready": not (missing or nodes), "files": missing, "nodes": nodes}


def info(start=False):
    """探测默认工作流。兼容旧调用中的 start 参数，始终只发 GET 请求。"""
    with _client() as c:
        stats = _stats(c)
        files, types = _inventory(c)
    models = {}
    for m in catalog():
        spec = dict(model=m["id"], prompt="配置清单", inputs=["reference"] * m["min_inputs"],
                    ratio=m["default_ratio"], duration=m.get("default_duration", 0),
                    resolution=m["default_resolution"])
        models[m["id"]] = _availability(spec, files, types)
    devices = stats.get("devices")
    device = devices[0] if isinstance(devices, list) and devices and isinstance(devices[0], dict) else {}
    name = device.get("name")
    vram = device.get("vram_total")
    return dict(ready=True, version=stats["system"]["comfyui_version"], models=models,
                device=name if isinstance(name, str) else "",
                vram=vram if type(vram) is int and vram > 0 else 0)


def validate_files(files):
    for path in files:
        try:
            with Image.open(path, formats=["PNG", "JPEG", "WEBP"]) as im:
                if im.width * im.height > 36_000_000:
                    raise ValueError("ComfyUI 参考图片不能超过 3600 万像素")
                im.verify()
        except (OSError, SyntaxError, Image.DecompressionBombError):
            raise ValueError("请选择有效的 PNG、JPEG 或 WebP 格式参考图，尺寸不超过 3600 万像素") from None


def quote(key, spec):
    validate(spec)
    # 逐单核对实际分支。例如文生视频不依赖首尾帧使用的 ImageScale。
    try:
        with _client() as c:
            _stats(c)
            record = _availability(spec, *_inventory(c))
    except httpx.HTTPError:
        raise ValueError("未能读取 ComfyUI 清单，请核对服务和端口") from None
    if not record["ready"]:
        missing = "、".join(record["files"] + record["nodes"])
        raise ValueError("未提交。ComfyUI 缺少所需模型或节点 " + missing)
    return 0.0


def _id(value):
    return str(uuid.UUID(value))


def _client_id(request_id):
    return "jingchang-" + uuid.UUID(request_id).hex


def prepare(key, spec, files, request_id):
    request = uuid.UUID(request_id)
    validate_files(files)
    _link()
    prepared = []
    with _client() as c:
        for i, path in enumerate(files):
            # 上传统一编码的 RGB 图片，排除原文件名、EXIF 和附带工作流。
            with Image.open(path) as im:
                data = io.BytesIO()
                image = ImageOps.exif_transpose(im).convert("RGB")
                image.info.clear()
                image.save(data, "PNG")
            stem = f"jc_{request}_{i}"
            response = c.post("/upload/image",
                              data={"type": "input", "subfolder": "jingchang", "overwrite": "false"},
                              files={"image": (stem + ".png", data.getvalue(), "image/png")})
            if response.status_code != 200:
                raise ValueError("参考图未能写入 ComfyUI，尚未开始计算")
            out = response.json()
            name = out.get("name") if isinstance(out, dict) else None
            if (not isinstance(name, str) or out.get("subfolder") != "jingchang"
                    or not re.fullmatch(re.escape(stem) + r"(?: \(\d+\))?\.png", name)):
                raise ValueError("参考图回执不匹配，已停止提交")
            prepared.append("jingchang/" + name)
    return dict(images=prepared, seed=int(request.hex[:13], 16), job=request_id, client_id=_client_id(request_id))


def _graph(spec, request_id):
    p = spec["_prepared"]
    if p.get("job") != request_id:
        raise ValueError("准备信息与本次请求不符")
    prefix = "jingchang/" + uuid.UUID(request_id).hex
    return _flow(spec["model"]).graph(spec, p["images"], p["seed"], prefix)


def observe(spec, request_id):
    # 只订阅当前任务的专属 ID。缺少专属 ID 的回执继续使用 HTTP 轮询。
    client_id = _client_id(request_id)
    if spec.get("_prepared", {}).get("client_id") != client_id:
        return None
    try:
        graph = _graph(spec, request_id)
    except (ValueError, KeyError, TypeError):
        return None  # 旧工作流可能已下线，仍允许按原编号轮询
    url = _address().replace("http:", "ws:", 1) + "/ws?clientId=" + client_id
    stream = ProgressStream(url, _id(request_id), graph, _alive)
    stream.open()
    return stream


def submit(key, spec, files, request_id):
    graph = _graph(spec, request_id)
    rid = _id(request_id)
    _link()
    with _client() as c:
        response = c.post("/prompt", json={"prompt": graph, "client_id": _client_id(request_id), "prompt_id": rid})
        if response.status_code in (400, 422):
            return {"status": "failed", "message": "ComfyUI 拒绝工作流，请核对模型文件和节点版本"}
        if response.status_code != 200 or response.json().get("prompt_id") != rid:
            return {"status": "unknown", "message": "ComfyUI 未确认受理，请查询原任务"}
    return {"status": "queued", "id": rid, "progress": 6, "message": "已加入 ComfyUI 队列"}


def recover(key, spec, request_id):
    return poll("", {"id": _id(request_id)})


def _matches_output(rid, name):
    return isinstance(name, str) and re.fullmatch(uuid.UUID(rid).hex + r"_[\w-]+\.(png|mp4)", name)


def poll(key, receipt):
    rid = _id(receipt["id"])
    _link()
    with _client() as c:
        item = _get(c, "/history/" + rid, 80, dict).get(rid)
        if not item:
            q = _get(c, "/queue", 80, dict)
            for group, status, pct, name in (("queue_running", "running", 9, "计算中"),
                                             ("queue_pending", "queued", 6, "排队中")):
                if any(len(row) > 1 and row[1] == rid for row in q.get(group, [])):
                    if receipt.get("progress", 0) > pct:
                        return {**receipt, "status": status}
                    return {"id": rid, "status": status, "progress": pct, "message": "ComfyUI · " + name}
            # 任务可能刚好在两次查询之间移入历史。
            item = _get(c, "/history/" + rid, 80, dict).get(rid)
            if not item:
                return {"id": rid, "status": "unknown", "message": "未查到 ComfyUI 队列记录，请按原编号查询"}
    if item.get("status", {}).get("status_str") == "error":
        return {"id": rid, "status": "failed", "message": "ComfyUI 计算失败，请检查显存与工作流版本"}
    if item.get("status", {}).get("completed"):
        for node in item.get("outputs", {}).values():
            for group in ("images", "videos", "gifs"):
                for file in node.get(group, []):
                    name = file.get("filename")
                    if (file.get("type") == "output" and file.get("subfolder") == "jingchang"
                            and _matches_output(rid, name)):
                        return {"id": rid, "status": "completed", "progress": 100, "filename": name}
        return {"id": rid, "status": "unknown", "message": "ComfyUI 计算完成，未找到匹配的原件"}
    if receipt.get("progress", 0) > 9:
        return {**receipt, "status": "running"}
    return {"id": rid, "status": "running", "progress": 9, "message": "ComfyUI · 生成中"}


def download(key, receipt, folder):
    name = receipt["filename"]
    if not _matches_output(receipt["id"], name):
        raise ValueError("收片文件名不匹配")
    _link()
    path = folder / name
    partial = folder / (name + ".part")
    params = {"type": "output", "subfolder": "jingchang", "filename": name}
    with _client() as c, c.stream("GET", "/view", params=params) as response:
        response.raise_for_status()
        try:
            with partial.open("wb") as out:
                for chunk in response.iter_bytes(512 * 1024):
                    out.write(chunk)
                    if out.tell() > 1024 ** 3:
                        raise ValueError("ComfyUI 产物超过 1 GiB")
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
    return [path]
