"""漫小白图片接口。以工作台请求号提交一次，随后只查询该回执和任务。"""

import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import httpx
from PIL import Image


_HOST = "api.manxiaobai.online"
_API = f"https://{_HOST}/v1/images"
_MEDIA_HOSTS = {_HOST, "manxiaobai.top", "openpix.cc"}
_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
_MIB = 1 << 20
_MAX_DOWNLOAD = 64 * _MIB
_COMMON = ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3")
_WIDE = (*_COMMON, "4:5", "5:4", "21:9", "auto")
_GPT_RES = ("1K", "2K", "4K")
_GPT_NOTE = "质量、4K 权限和价格随令牌分组变化。工作台支持双参考图。"
_GPT26_NOTE = "静态图。五档全参组最多 14 张参考图，其他分组以实际权限为准。"


def _model(code, name, ratios, resolutions, refs, note, price=None):
    return {
        "id": f"mxb-{code}", "provider": "mxb_image", "name": name, "kind": "image",
        "ratios": list(ratios), "resolutions": list(resolutions), "durations": [],
        "default_ratio": ratios[0], "default_resolution": "2K",
        "min_inputs": 0, "max_inputs": refs, "allows_last": False,
        "prices": {r: price for r in resolutions} if price is not None else {},
        "note": note,
    }


def catalog() -> list[dict]:
    # 仅单一分组、普通与 SVIP 同价的型号有固定报价。每次 n=1。
    return [
        _model("gpt-image-2", "GPT Image 2", _COMMON, _GPT_RES, 2, _GPT_NOTE),
        *[_model(f"gpt-image-2.5-{variant}", f"GPT Image 2.5 · {variant.title()}",
                 _COMMON, _GPT_RES, 2, _GPT_NOTE) for variant in ("flare", "sunburst")],
        *[_model(f"gpt-image-2.6-{variant}", f"GPT Image 2.6 · {variant.title()}",
                 (*_WIDE, "1:3", "3:1"), _GPT_RES, 14, _GPT26_NOTE)
          for variant in ("flare", "sunburst")],
        _model("seedream-5.5", "Seedream 5.5",
               (*_WIDE, "4:1", "1:4", "8:1", "1:8", "10:1", "1:10"),
               ("1K", "1.5K", "2K"), 10,
               "画幅是构图提示，交付原图。参考图单张最多 3600 万像素，建议单张不超过 20 MiB，合计不超过 72 MiB。", 0.06),
        _model("kolors-4.0", "可灵 Kolors 4.0", ("auto",), ("2K",), 10,
               "仅支持 2K 自动画幅，可在提示词中描述构图。原图可能带 AI 标识。", 0.03),
    ]


def validate(spec: dict) -> None:
    model = next((m for m in catalog() if m["id"] == spec.get("model")), None)
    if not model:
        raise ValueError("不支持该漫小白图片型号")
    if spec.get("ratio") not in model["ratios"] or spec.get("resolution") not in model["resolutions"]:
        raise ValueError("图片比例或清晰度不在该型号的可选范围内")
    if spec.get("duration", 0) != 0:
        raise ValueError("图片任务不能设置时长")
    if not isinstance(spec.get("prompt"), str) or not spec["prompt"].strip():
        raise ValueError("请填写图片提示词")
    if not isinstance(spec.get("inputs"), list) or len(spec["inputs"]) > model["max_inputs"]:
        raise ValueError(f"该型号在工作台最多可用 {model['max_inputs']} 张参考图")


def _request_path(request_id):
    if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", request_id):
        raise ValueError("图片请求编号无效")
    return f"/requests/{request_id}"


def _api(key, path, **body):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key):
        raise ValueError("请检查漫小白令牌格式")
    method = "POST" if body else "GET"
    limit = 90 * _MIB if path.startswith("/tasks/") else 2 * _MIB
    content = bytearray()
    with httpx.stream(method, _API + path, headers={"Authorization": f"Bearer {key}"},
                      timeout=120 if body else 30, follow_redirects=False, **body) as response:
        for chunk in response.iter_bytes(64 * 1024):
            if len(content) + len(chunk) > limit:
                raise ValueError("漫小白图片响应超过工作台限制，请核对原单")
            content.extend(chunk)
    try:
        data = json.loads(content)
    except ValueError:
        data = {}
    return response.status_code, data if isinstance(data, dict) else {}


def prepare(key: str, spec: dict, files: list[Path], request_id: str) -> dict:
    """只读检查分组权限，不把提示词和素材发给目录接口。"""
    _request_path(request_id)
    validate_files(files, spec)
    model = spec["model"].removeprefix("mxb-")
    try:
        code, result = _api(key, "/models")
    except httpx.HTTPError:
        raise ValueError("暂时无法核对漫小白图片型号，尚未提交") from None
    if code in (401, 403):
        raise ValueError("漫小白鉴权失败，请检查令牌及分组")
    if code != 200 or not isinstance(result.get("data"), list):
        raise ValueError("未取得漫小白图片型号目录，尚未提交")
    if not any(isinstance(row, dict) and row.get("id") == model for row in result["data"]):
        raise ValueError("当前漫小白令牌未开通此图片型号，请检查分组")
    return {}


def validate_files(files: list[Path], spec: dict | None = None) -> None:
    with ExitStack() as stack:
        _build_body(stack, spec, files, verify=True)


def _build_body(stack, spec, files, *, verify=False):
    model = ""
    if spec is not None:
        validate(spec)
        if len(files) != len(spec["inputs"]):
            raise ValueError("参考图数量与请求不符，已停止提交")
        model = spec["model"].removeprefix("mxb-")
    parts = []
    for i, path in enumerate(files, 1):
        try:
            size = path.stat().st_size
            stream = stack.enter_context(path.open("rb"))
            with Image.open(stream, formats=list(_FORMATS)) as image:
                fmt = image.format
                oversized = model == "seedream-5.5" and image.width * image.height > 36_000_000
                if getattr(image, "is_animated", False):
                    raise ValueError
                if verify and not oversized:
                    image.load()
            stream.seek(0)
        except (OSError, Image.DecompressionBombError, ValueError, SyntaxError):
            raise ValueError(f"第 {i} 张参考图无法读取，请使用 PNG、JPEG 或 WebP 静态图片") from None
        if oversized:
            raise ValueError(f"第 {i} 张参考图超过 Seedream 的 3600 万像素上限")
        if model.startswith("gpt-image") and size > 50 * _MIB:
            raise ValueError("GPT 参考图单张最多 50 MiB")
        parts.append(("image[]", (f"ref-{i}.{_FORMATS[fmt]}", stream, Image.MIME[fmt])))
    if spec is None:
        return
    ratio_field = "aspect_ratio" if model == "gpt-image-2" or model.startswith("gpt-image-2.5-") else "size"
    fields = {"model": model, "prompt": spec["prompt"], "n": 1, ratio_field: spec["ratio"],
              "resolution": "2k" if model == "kolors-4.0" else spec["resolution"]}
    if not parts:
        return {"json": fields}
    body = {"data": fields, "files": parts}
    if model.startswith("gpt-image"):
        # 此处仅构造本地表单计算长度，含提示词、字段和 multipart 边界。
        size = httpx.Request("POST", _API, **body).headers.get("content-length")
        if not size or int(size) > 128 * _MIB:
            raise ValueError("GPT 参考图和提示词的整个表单最多 128 MiB")
    return body


def _error(data):
    error = data.get("error")
    code = data.get("reason_code") or data.get("error_code") or (error.get("code") if isinstance(error, dict) else "")
    return {
        "invalid_reference_image": "请检查参考图的格式、尺寸和数量",
        "model_access_denied": "令牌分组未开通该图片型号",
        "model_not_found": "当前分组没有可用的图片型号",
        "queue_busy": "图片队列繁忙，请核对原请求",
        "insufficient_quota": "漫小白额度不足",
    }.get(str(code), "请在漫小白核对原任务和令牌分组")


def _valid_task(task, key):
    return (isinstance(task, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", task)
            and key not in task)


def _accepted(key, request_id, code, data, *, submitting=False):
    receipt = {"request_id": request_id, "status": "unknown", "message": "图片受理结果未知，请查原请求，勿重复提交"}
    state = data.get("receipt_status") or data.get("state") or data.get("status")
    task = data.get("task_id") or data.get("remote_id")
    if (data.get("request_id", request_id) != request_id or data.get("submission_uncertain")
            or state in ("unknown", "unconfirmed")):
        return receipt
    if state in ("not_submitted", "rejected", "failed") or (submitting and code in (400, 401, 402, 403, 413, 415, 422)):
        receipt.update(status="failed", message="图片请求未受理，" + _error(data))
    elif 200 <= code < 300 and _valid_task(task, key):
        receipt.update(status="queued", task_id=task, message="漫小白已受理图片任务")
    elif 200 <= code < 300 and (state == "dispatching" or data.get("next_action") == "check_receipt"):
        receipt.update(status="queued", message="漫小白正在确认图片请求")
    elif code in (0, 408, 429) or code >= 500:
        if not submitting:
            raise RuntimeError("漫小白回执查询暂不可用")
        receipt.update(status="queued", message="尚未确认图片受理结果，正在查询原回执", retry_after=10)
    return receipt


def submit(key: str, spec: dict, files: list[Path], request_id: str) -> dict:
    path = _request_path(request_id)
    with ExitStack() as stack:
        body = _build_body(stack, spec, files)
        # 已进入提交阶段的工作目录只可续查，进程中断后也不重复上传或生成。
        marker = Path(spec["_workdir"]) / "mxb-image.sent"
        try:
            with marker.open("x", encoding="ascii") as stream:
                stream.write(request_id)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            if marker.read_text(encoding="ascii") != request_id:
                raise ValueError("此目录已有其他图片提交记录，请核对原请求") from None
            return recover(key, spec, request_id)
        try:
            code, result = _api(key, path, **body)
        except (httpx.HTTPError, OSError):
            code, result = 0, {}
    return _accepted(key, request_id, code, result, submitting=True)


def recover(key: str, spec: dict, request_id: str) -> dict:
    return _accepted(key, request_id, *_api(key, _request_path(request_id)))


def poll(key: str, receipt: dict) -> dict:
    if not receipt.get("task_id"):
        return recover(key, {}, receipt["request_id"])
    return _task(key, receipt)[0]


def _task(key, receipt):
    task = receipt.get("task_id")
    if not _valid_task(task, key):
        raise ValueError("图片任务编号无效")
    code, data = _api(key, f"/tasks/{task}")
    if code in (408, 429) or code >= 500:
        raise RuntimeError("漫小白图片查询暂不可用")
    result = {"task_id": task, "request_id": receipt["request_id"],
              "status": "unknown", "message": "无法确认图片状态，请用原令牌核对任务"}
    if code != 200 or data.get("submission_uncertain") or (data.get("task_id") or data.get("id")) != task:
        return result, []
    state = data.get("status") or data.get("state") or data.get("provider_status")
    if state in ("processing", "running", "in_progress", "queued", "pending"):
        if state in ("queued", "pending") or data.get("state") == "queued":
            result.update(status="queued", message="漫小白图片排队中")
        else:
            result.update(status="running", message="漫小白正在生成图片")
        interval = data.get("poll_after_ms")
        if type(interval) is int and 0 < interval <= 300_000:
            result["retry_after"] = (interval + 999) // 1000
    elif state in ("failed", "cancelled", "canceled", "expired"):
        result.update(status="failed", message="图片任务未完成，" + _error(data))
    elif state in ("completed", "succeeded"):
        items = data.get("data")
        if not items and isinstance(data.get("result"), dict):
            items = data["result"].get("data")
        if not isinstance(items, list) or not items or not all(
            isinstance(item, dict) and isinstance(value := item.get("url") or item.get("b64_json"), str)
            and value and key not in value for item in items
        ):
            result.update(status="failed", message="原任务已结束，但未返回完整图片，请核对原单")
        else:
            result.update(status="completed", progress=100, message="图片已生成，等待保存")
            return result, items
    return result, []


def _read_image(item, stream):
    if not item.get("url"):
        encoded = item["b64_json"]
        if not isinstance(encoded, str) or len(encoded) > 4 * ((_MAX_DOWNLOAD + 2) // 3):
            raise ValueError("返回的图片数据超出工作台限制")
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except ValueError:
            raise ValueError("返回的图片编码无效") from None
        if len(decoded) > _MAX_DOWNLOAD:
            raise ValueError("返回的图片超过工作台 64 MiB 限制")
        stream.write(decoded)
        return
    # 仅取文档列出的本站 HTTPS 地址。图片请求使用全新客户端，不带 API 令牌。
    try:
        url = httpx.URL(item["url"])
        if url.scheme != "https" or url.host not in _MEDIA_HOSTS or url.userinfo or url.port is not None:
            raise ValueError("图片地址不在已核实的漫小白下载域名内，请核对原任务")
        with httpx.stream("GET", url, timeout=120, follow_redirects=False) as response:
            mime = response.headers.get("content-type", "").lower().split(";")[0].strip()
            if response.status_code != 200 or mime not in ("image/png", "image/jpeg", "image/webp", "application/octet-stream"):
                raise ValueError("漫小白未返回可下载的原图，请核对链接有效期")
            for chunk in response.iter_bytes(64 * 1024):
                if stream.tell() + len(chunk) > _MAX_DOWNLOAD:
                    raise ValueError("返回的图片超过工作台 64 MiB 限制")
                stream.write(chunk)
    except (httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError):
        raise ValueError("漫小白原图下载失败，请核对原任务") from None


def download(key: str, receipt: dict, folder: Path) -> list[Path]:
    if receipt.get("status") != "completed":
        raise ValueError("图片任务尚无可下载的结果")
    # 只在取图时读取原单的临时链接或 Base64，避免把它们存进任务表。
    _, images = _task(key, receipt)
    if not images:
        raise ValueError("未取到原单图片，请确认原令牌和任务有效期")
    with ExitStack() as cleanup:
        paths = []
        for item in images:
            with NamedTemporaryFile(dir=folder, suffix=".part", delete=False) as stream:
                tmp = Path(stream.name)
                cleanup.callback(tmp.unlink, missing_ok=True)
                _read_image(item, stream)
            try:
                with Image.open(tmp, formats=list(_FORMATS)) as image:
                    if image.width * image.height > 36_000_000 or getattr(image, "is_animated", False):
                        raise ValueError
                    ext = _FORMATS[image.format]
                    image.verify()
                with Image.open(tmp, formats=list(_FORMATS)) as image:
                    image.load()
            except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
                raise ValueError("返回的文件不是完整可读的静态图片，已停止保存") from None
            path = tmp.with_suffix("." + ext)
            tmp.replace(path)
            cleanup.callback(path.unlink, missing_ok=True)
            paths.append(path)
        cleanup.pop_all()
    return paths
