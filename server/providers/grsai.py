"""GRSAI 国内节点。一次付费提交，之后只用服务端任务 ID 查询。

https://qmy27nhsd9.apifox.cn/452392911e0   Nano Banana
https://qmy27nhsd9.apifox.cn/452409160e0   GPT Image
https://qmy27nhsd9.apifox.cn/452409577e0   结果生成后查询有效期 2 小时
"""

import base64
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from PIL import Image


_API = "https://grsai.dakka.com.cn/v1/api"
_SIZES = ("1K", "2K", "4K")
_NANO_RATIOS = ("auto", "1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "5:4", "4:5", "21:9")
# GPT 高画质通道不接收比例字符串，以下是接口文档中逐档给出的像素值。
_PIXELS = {
    "1:1": ("1024x1024", "2048x2048", "2880x2880"),
    "16:9": ("1280x720", "2048x1152", "3840x2160"),
    "4:3": ("1152x864", "2304x1728", "3264x2448"),
    "3:2": ("1536x1024", "2048x1360", "3504x2336"),
    "5:4": ("1120x896", "2240x1792", "3200x2560"),
    "21:9": ("1456x624", "2912x1248", "3840x1648"),
    "2:1": ("1536x768", "3072x1536", "3840x1920"),
}
_PIXELS.update({
    ":".join(ratio.split(":")[::-1]): tuple("x".join(size.split("x")[::-1]) for size in sizes)
    for ratio, sizes in _PIXELS.items() if ratio != "1:1"
})

# 按次人民币参考价，https://grsai.com/zh/models，2026-12-28。
# 2.6 的 Flare / Sunburst 通道仅生成 GIF，不列入静态图工作台。
_MODELS = {
    "nano-banana-pro": ("Nano Banana Pro", 0.09, "文生图、多图参考，支持 1K 至 4K。"),
    "nano-banana-2": ("Nano Banana 2", 0.06, "可用超宽或超长比例。"),
    "nano-banana-2.1": ("Nano Banana 2.1", 0.06, "可用超宽或超长比例。"),
    "nano-banana-3": ("Nano Banana 3", 0.07, "可在提示词中要求透明背景或图层拆分，结果逐张保存。"),
    "gpt-image-2": ("GPT Image 2", 0.03, "1K，自动画质。"),
    "gpt-image-2-vip": ("GPT Image 2 VIP", 0.13, "高画质，按所选比例和档位指定像素。"),
    "gpt-image-2.5": ("GPT Image 2.5", 0.03, "1K，自动画质。"),
    "gpt-image-2.5-flare": ("GPT Image 2.5 Flare", 0.13, "高画质，按所选比例和档位指定像素。"),
    "gpt-image-2.5-sunburst": ("GPT Image 2.5 Sunburst", 0.14, "最高画质，按所选比例和档位指定像素。"),
    "gpt-image-2.6": ("GPT Image 2.6", 0.03, "1K，输出 PNG 静态图。"),
}
_QUALITY = {"gpt-image-2-vip": "high", "gpt-image-2.5-flare": "high", "gpt-image-2.5-sunburst": "max"}
_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
_MB = 1024 * 1024


def _model(model: str) -> dict:
    name, price, note = _MODELS[model]
    nano = model.startswith("nano-")
    if nano:
        ratios = _NANO_RATIOS if model == "nano-banana-pro" else (*_NANO_RATIOS, "1:4", "4:1", "1:8", "8:1")
    else:
        ratios = tuple(_PIXELS) if model in _QUALITY else ("auto", *_PIXELS)
    sizes = _SIZES if nano or model in _QUALITY else ("1K",)
    return {
        "id": model, "name": name, "provider": "grsai", "kind": "image",
        "ratios": list(ratios), "resolutions": list(sizes), "durations": [],
        "min_inputs": 0, "max_inputs": 14 if nano else 5, "allows_last": False,
        "default_ratio": "16:9", "default_resolution": "2K" if "2K" in sizes else "1K",
        "prices": dict.fromkeys(sizes, price), "note": note,
    }


def catalog() -> list[dict]:
    return [_model(model) for model in _MODELS]


def validate(spec: dict) -> None:
    model = spec.get("model")
    if not isinstance(model, str) or model not in _MODELS:
        raise ValueError("不支持该 GRSAI 图片模型")
    entry = _model(model)
    if spec.get("ratio") not in entry["ratios"]:
        raise ValueError("该 GRSAI 模型不支持此画面比例")
    if spec.get("resolution") not in entry["resolutions"]:
        raise ValueError("该 GRSAI 模型不支持此分辨率")
    if spec.get("duration", 0) != 0:
        raise ValueError("GRSAI 静态图不支持视频时长")
    if not isinstance(spec.get("prompt"), str) or not spec["prompt"].strip():
        raise ValueError("请填写图片提示词")
    if not isinstance(spec.get("inputs"), list) or len(spec["inputs"]) > entry["max_inputs"]:
        raise ValueError(f"该模型在工作台最多可选 {entry['max_inputs']} 张参考图")


def validate_files(files: list[Path]) -> list[str]:
    """只读本地图片头，供报价、提交前检查及组装请求时使用。"""
    mimes = []
    total = 0
    for index, path in enumerate(files, 1):
        try:
            total += path.stat().st_size
            if total > 64 * _MB:
                raise ValueError("工作台单次 GRSAI 参考图总大小上限为 64 MB，请减少或压缩图片")
            with Image.open(path, formats=list(_FORMATS)) as image:
                mimes.append(Image.MIME[image.format])
        except (OSError, SyntaxError, Image.DecompressionBombError):
            raise ValueError(f"第 {index} 张参考图无法读取，请使用 PNG、JPEG 或 WebP 图片") from None
    return mimes


def prepare(key: str, spec: dict, files: list[Path], request_id: str) -> dict:
    _headers(key)
    validate_files(files)
    return {}


def _references(files: list[Path]) -> list[str]:
    mimes = validate_files(files)
    return [
        f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"
        for path, mime in zip(files, mimes, strict=True)
    ]


def _client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(90, connect=12), trust_env=False, follow_redirects=False)


def _headers(key: str) -> dict:
    if not key or not re.fullmatch(r"[!-~]+", key):
        raise ValueError("请检查 GRSAI 密钥，勿包含空格或换行")
    return {"Authorization": f"Bearer {key}"}


def _valid_id(value, key: str) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value)) and key not in value


def _failure_message(code: int, data: dict) -> str:
    error = str(data.get("error", "")).lower()
    if data.get("status") == "violation":
        return "GRSAI 内容审核未通过，请检查提示词和参考图"
    if code in (401, 403) or "api key" in error or "unauthorized" in error:
        return "GRSAI 鉴权失败，请检查密钥和模型权限"
    if code == 402 or any(word in error for word in ("insufficient", "balance", "余额不足", "积分不足")):
        return "GRSAI 积分不足，请检查账户余额"
    if code == 413:
        return "GRSAI 拒绝了过大的请求，请减少或压缩参考图"
    if code == 429:
        return "GRSAI 请求过于频繁，请稍后再试"
    if code == 404 or "not found" in error:
        return "GRSAI 未找到任务，结果生成后仅可查询 2 小时"
    if code in (400, 422) and data.get("status") != "failed":
        return "GRSAI 参数校验失败，请检查模型、提示词和参考图"
    return "GRSAI 生成失败，请在服务商控制台查看详情"


def _receipt(response: httpx.Response, key: str, expected_id: str = "") -> dict:
    # 仅提取可保存的回执字段。上游错误可能包含提示词、请求头或 URL。
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        data = {}
    code = response.status_code
    if code >= 500 or code == 408 or 300 <= code < 400 or (expected_id and code in (401, 403, 429)):
        raise ValueError("GRSAI 查询暂不可用，请检查网络和密钥后重查")
    task_id = data.get("id") or expected_id
    if expected_id and task_id != expected_id:
        raise ValueError("GRSAI 返回的任务编号不匹配，已保留原任务")
    result = {"id": task_id} if _valid_id(task_id, key) else {}
    status = data.get("status")
    if code >= 400 or status in ("failed", "violation"):
        return {**result, "status": "failed", "message": _failure_message(code, data)}
    if not result:
        raise ValueError("GRSAI 未返回有效任务编号")
    if status in ("queued", "running"):
        progress = data.get("progress")
        if isinstance(progress, int):
            result["progress"] = min(99, max(0, progress))
        return {**result, "status": status, "message": "GRSAI 排队中" if status == "queued" else "GRSAI 正在生成图片"}
    rows = data.get("results")
    try:
        if status != "succeeded":
            raise ValueError("GRSAI 未返回有效任务状态")
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
            raise ValueError("GRSAI 已报告成功，但未返回图片列表，请重查原任务")
        urls = [row.get("url") for row in rows]
        _check_urls(urls, key)
    except ValueError:
        # 首次 POST 拿到了编号但回执不完整，保留编号供后续 GET 核对。
        if expected_id:
            raise
        return {**result, "status": "queued", "message": "已收到 GRSAI 任务编号，正在核对状态"}
    return {**result, "status": "completed", "progress": 100, "message": "GRSAI 已出图", "urls": urls}


def submit(key: str, spec: dict, files: list[Path], request_id: str) -> dict:
    validate(spec)
    if len(files) != len(spec["inputs"]):
        raise ValueError("GRSAI 参考图数量与所选素材不一致")
    headers = _headers(key)
    model, ratio, size = spec["model"], spec["ratio"], spec["resolution"]
    body = {
        "model": model, "prompt": spec["prompt"], "images": _references(files),
        "replyType": "async", "aspectRatio": ratio,
    }
    if model.startswith("nano-"):
        body["imageSize"] = size
    else:
        body.update(quality=_QUALITY.get(model, "auto"), outputFormat="png")
        if model in _QUALITY:
            body["aspectRatio"] = _PIXELS[ratio][_SIZES.index(size)]
    # GRSAI 不提供以本地 request_id 去重或查回的接口。未确认受理结果时不能重发。
    try:
        with _client() as client:
            response = client.post(f"{_API}/generate", headers=headers, json=body)
        return _receipt(response, key)
    except (httpx.HTTPError, ValueError):
        return {"status": "unknown", "message": "GRSAI 提交结果不明，未自动重发。请先到服务商控制台核对，以免重复扣费"}


def poll(key: str, receipt: dict) -> dict:
    task_id = receipt.get("id")
    if not _valid_id(task_id, key):
        raise ValueError("缺少有效的 GRSAI 任务编号，无法查询")
    try:
        with _client() as client:
            response = client.get(f"{_API}/result", headers=_headers(key), params={"id": task_id})
    except httpx.HTTPError:
        raise ValueError("GRSAI 查询暂时失败，可稍后重查原任务") from None
    return _receipt(response, key, task_id)


def _check_urls(urls, key: str) -> None:
    if not isinstance(urls, list) or not 1 <= len(urls) <= 64:
        raise ValueError("GRSAI 返回的图片数量异常，请检查原任务")
    for url in urls:
        if (not isinstance(url, str) or len(url) > 4096 or (key and key in url)
                or not re.fullmatch(r"https://file[0-9]+\.aitohumanize\.com/file/[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9]+)?(?:\?[!-~]+)?", url)):
            raise ValueError("GRSAI 返回的图片地址不在受信范围内，已停止下载")


def download(key: str, receipt: dict, folder: Path) -> list[Path]:
    urls = receipt.get("urls")
    _check_urls(urls, key)
    total = 0
    files = []
    # 独立客户端不带 API 凭证。所有结果均校验通过后才交给素材库。
    with TemporaryDirectory(dir=folder) as staging, _client() as client:
        for index, url in enumerate(urls, 1):
            path = Path(staging) / f"grsai-{index:02d}"
            try:
                with client.stream("GET", url) as response:
                    if response.status_code != 200:
                        raise ValueError("GRSAI 图片下载失败，请检查原任务或结果是否过期")
                    with path.open("xb") as out:
                        for chunk in response.iter_bytes(64 * 1024):
                            total += len(chunk)
                            if out.tell() + len(chunk) > 64 * _MB or total > 256 * _MB:
                                raise ValueError("GRSAI 图片超过工作台下载大小上限")
                            out.write(chunk)
            except httpx.HTTPError:
                raise ValueError("GRSAI 图片下载中断，请重试下载原结果") from None
            try:
                with Image.open(path, formats=list(_FORMATS)) as image:
                    if image.width * image.height > 40_000_000:
                        raise ValueError("GRSAI 返回的图片像素过大")
                    image.load()
                    suffix = _FORMATS[image.format]
            except (OSError, SyntaxError, Image.DecompressionBombError):
                raise ValueError("GRSAI 返回的文件不是有效的 PNG、JPEG 或 WebP 图片") from None
            files.append((path, folder / f"{path.name}.{suffix}"))
        return [path.replace(target) for path, target in files]
