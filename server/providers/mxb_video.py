"""漫小白视频统一接口。收费只走一次带编号的 POST，其余阶段沿原编号操作。"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
import time
from copy import deepcopy
from email.utils import parsedate_to_datetime
from pathlib import Path
from uuid import uuid4

import httpx
from PIL import Image


_API = "https://api.manxiaobai.online"
_B = "kling-v4.5-preview-line-b1080"
_T = "kling-v4.5-preview-line-t"
_STANDARD = "kling-v4.5-preview"
_SEED = "seedance-2.6-flash-line-p"
_RATIOS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9", "3:2", "2:3"]
_ROLES = ("first_frame", "last_frame")
_MIB = 1024 * 1024
_LIMIT = 512 * _MIB

# /v1/videos/models 与 /docs/kling.html。离线目录不读取用户凭据。
_MODELS = {
    _B: dict(name="可灵 4.5 · B 线", ratios=_RATIOS, durations=list(range(3, 46)),
             resolutions=["480p", "1080p"], prices={"480p": 1.30, "1080p": 2.80},
             min_inputs=1, max_inputs=2, default_resolution="1080p", default_duration=45,
             note="必须上传首帧，可加尾帧。画幅方向需与首帧一致，声音由模型决定。"),
    _T: dict(name="可灵 4.5 · T 线", ratios=_RATIOS[:5], durations=list(range(4, 30)),
             resolutions=["480p"], prices={"480p": 2.00},
             min_inputs=0, max_inputs=2, default_resolution="480p", default_duration=10,
             note="支持文生、首帧或首尾帧。有首帧时画幅跟随首帧，时长不加价。"),
    _STANDARD: dict(name="可灵 4.5 · 普通线", ratios=_RATIOS[:3], durations=[16],
                    resolutions=["480p"], prices={"480p": 0.10},
                    min_inputs=0, max_inputs=1, default_resolution="480p", default_duration=16,
                    note="文生或单首帧，固定 16 秒，带声音。画幅跟随首帧，可能等待半小时以上。"),
    _SEED: dict(name="Seedance 2.6 Flash · P 线", ratios=_RATIOS[:6], durations=list(range(4, 31)),
                resolutions=["480p", "720p", "1080p"], prices={},
                min_inputs=0, max_inputs=2, default_resolution="720p", default_duration=5,
                note="即梦官渠速刷分组，按秒计费。支持文生、首帧或首尾帧，画幅跟随首帧。"),
}


def catalog() -> list[dict]:
    return [dict(id=mid, provider="mxb_video", kind="video", default_ratio="16:9",
                 allows_last=m["max_inputs"] == 2, **deepcopy(m)) for mid, m in _MODELS.items()]


def validate(spec: dict) -> None:
    model = _MODELS.get(spec.get("model"))
    if not model:
        raise ValueError("请选择支持的漫小白视频型号")
    if type(spec.get("duration")) is not int or spec["duration"] not in model["durations"]:
        raise ValueError("所选视频型号不支持该时长")
    if spec.get("resolution") not in model["resolutions"] or spec.get("ratio") not in model["ratios"]:
        raise ValueError("所选视频型号不支持该分辨率或画幅")
    inputs = spec.get("inputs", [])
    if not isinstance(inputs, list) or any(not isinstance(i, str) or not i.strip() for i in inputs):
        raise ValueError("请先选择首帧，再选择尾帧")
    if len(inputs) < model["min_inputs"]:
        raise ValueError("可灵 B 线必须上传一张首帧")
    if len(inputs) > model["max_inputs"]:
        raise ValueError("可灵普通线不支持尾帧" if model["max_inputs"] == 1 else "最多上传首帧和尾帧各一张")


def _client() -> httpx.Client:
    return httpx.Client(follow_redirects=False, timeout=httpx.Timeout(120, connect=15))


def _auth(key: str) -> dict:
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("请检查漫小白密钥")
    return {"Authorization": "Bearer " + key}


def _retry_after(value: str) -> int:
    if not value:
        return 0
    try:
        return max(0, int(value) if value.isdigit() else int(parsedate_to_datetime(value).timestamp() - time.time()) + 1)
    except (ValueError, TypeError, OverflowError):
        return 0


def _request(client, verb, path, key="", *, body=None, chunk=None):
    """仅供固定 API 路径调用。保留非 2xx 回执中的任务号，不透传上游报错文本。"""
    headers = {} if path == "/api/pricing" else _auth(key)
    if chunk is not None:
        headers["Content-Type"] = "application/octet-stream"
    client.cookies.clear()
    try:
        response = client.request(verb, _API + path, headers=headers, json=body, content=chunk,
                                  timeout=30 if verb == "GET" else 120)
    except httpx.HTTPError:
        return 0, {}, 0
    try:
        value = response.json()
    except ValueError:
        value = {}
    return response.status_code, value if isinstance(value, dict) else {}, _retry_after(response.headers.get("Retry-After"))


def _find(data: dict, field: str, mid: str) -> dict:
    rows = data.get("data")
    if isinstance(rows, list):
        matches = [x for x in rows if isinstance(x, dict) and x.get(field) == mid]
        if len(matches) == 1:
            return matches[0]
    return {}


# 仅识别核实过的计费式，不执行站点返回的表达式。价表或倍率变化时暂停发单。
_BILLING = {
    _B: 'u("resolution") == "480p" ? tier("480p", 1.30) : tier("1080p", 2.80)',
    _T: 'tier("request", 2.00)',
    _STANDARD: 'tier("request", 0.10)',
    _SEED: ('u("resolution") == "1080p" ? tier("1080p", u("seconds") * 0.34) : '
            'u("resolution") == "480p" ? tier("480p", u("seconds") * 0.06) : tier("720p", u("seconds") * 0.08)'),
}


def quote(key: str, spec: dict) -> float:
    validate(spec)
    mid = spec["model"]
    group = "即梦官渠速刷分组" if mid == _SEED else "视频分组"
    with _client() as client:
        code, data, _ = _request(client, "GET", "/api/pricing")
    if code != 200 or not data.get("success"):
        raise ValueError("无法获取漫小白视频报价，请稍后重试")
    item = _find(data, "model_name", mid)
    variants = item.get("billing_plugin_variants", [])
    groups, ratios = data.get("usable_group"), data.get("group_ratio")
    if (item.get("enable_groups") != [group] or not isinstance(groups, dict) or group not in groups
            or not isinstance(ratios, dict) or ratios.get(group) != 1 or item.get("billing_mode") != "tiered_expr"
            or item.get("billing_expr") != _BILLING[mid]
            or any(item.get(k) for k in ("group_model_prices", "group_quality_prices", "group_token_prices"))
            or not isinstance(variants, list)
            or any(not isinstance(v, dict) or v.get("billing_expr") != _BILLING[mid] for v in variants)):
        raise ValueError("漫小白视频报价规则或可用分组已变化，请重新核对后再生成")
    if mid == _SEED:
        # 本工作台只发送文字和帧图片，没有需额外计时的参考视频。
        return {"480p": 6, "720p": 8, "1080p": 34}[spec["resolution"]] * spec["duration"] / 100
    return _MODELS[mid]["prices"][spec["resolution"]]


def _identifier(value: str, *, request=False) -> str:
    pattern = r"[a-fA-F0-9]{32}" if request else r"[A-Za-z0-9_-]{1,200}"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("漫小白任务或上传编号异常，请核对原单")
    return value


def _check_inputs(spec, files, request_id):
    _identifier(request_id, request=True)
    validate(spec)
    if not isinstance(spec.get("prompt"), str) or not spec["prompt"].strip():
        raise ValueError("请填写视频提示词")
    if len(files) != len(spec.get("inputs", [])):
        raise ValueError("首尾帧文件与所选素材不一致")


def _frame_mime(path: Path, spec: dict) -> str:
    if not 0 < path.stat().st_size <= 20 * _MIB:
        raise ValueError("首尾帧每张不得超过 20 MiB，且不能为空")
    try:
        with Image.open(path, formats=("JPEG", "PNG", "WEBP")) as image:
            mime = Image.MIME.get(image.format)
            w, h = image.size
            if image.getexif().get(274) in (5, 6, 7, 8):
                w, h = h, w
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise ValueError("无法读取首尾帧图片，请使用 JPG、PNG 或 WebP") from None
    if mime not in ("image/jpeg", "image/png", "image/webp"):
        raise ValueError("首尾帧仅支持 JPG、PNG 或 WebP")
    x, y = map(int, spec["ratio"].split(":"))
    if spec["model"] == _B and (x - y) * (w - h) < 0:
        raise ValueError("可灵 B 线画幅与首尾帧的横竖方向不一致")
    return mime


def _media_url(url: str) -> str:
    # 只接收本站分块上传接口产生的临时图片地址，永不让客户端指定远程素材。
    if not isinstance(url, str) or not re.fullmatch(
        r"https://(?:api\.manxiaobai\.online|manxiaobai\.top|openpix\.cc)/v[12]/video-inputs/[a-zA-Z0-9_-]+", url
    ):
        raise ValueError("漫小白临时素材地址异常，未发起生成")
    return url


def _upload(client, key, path, mime, expected_hash):
    with path.open("rb") as file:
        size = os.fstat(file.fileno()).st_size
        digest = hashlib.file_digest(file, "sha256").hexdigest()
        if expected_hash is not None and digest != expected_hash:
            raise ValueError("首尾帧在确认后发生变化，请重新确认")
        code, reply, _ = _request(client, "POST", "/v1/video-uploads", key,
                                  body={"sha256": digest, "bytes": size, "mime": mime})
        uid, step = reply.get("id"), reply.get("chunk_bytes")
        previous = -1
        while code in (200, 201, 202):
            if reply.get("url"):
                return _media_url(reply["url"])
            offset = reply.get("offset")
            if (type(offset) is not int or not previous < offset < size or type(step) is not int
                    or not 0 < step <= 4 * _MIB or reply.get("id", uid) != uid):
                raise ValueError("漫小白分块上传进度异常，未发起生成")
            file.seek(offset)
            previous = offset
            code, reply, _ = _request(client, "PUT", f"/v1/video-uploads/{_identifier(uid)}/{offset}",
                                      key, chunk=file.read(step))
    raise ValueError("漫小白上传首尾帧失败，未发起生成")


def prepare(key: str, spec: dict, files: list[Path], request_id: str) -> dict:
    _check_inputs(spec, files, request_id)
    _auth(key)
    mimes = [_frame_mime(path, spec) for path in files]
    with _client() as client:
        code, data, _ = _request(client, "GET", "/v1/models", key)
        if code != 200 or not _find(data, "id", spec["model"]):
            raise ValueError("无法确认漫小白密钥有该视频型号的权限，请检查网络、密钥和分组")
        hashes = spec.get("_hashes", [None] * len(files))
        if len(hashes) != len(files):
            raise ValueError("首尾帧与确认的素材不一致，请重新确认")
        media = [{"role": _ROLES[i], "url": _upload(client, key, file, mimes[i], hashes[i])}
                 for i, file in enumerate(files)]
    return {"request_id": request_id, "media": media}


def _payload(spec: dict, files: list[Path], request_id: str) -> dict:
    _check_inputs(spec, files, request_id)
    body = {k: spec[k] for k in ("model", "duration", "resolution", "prompt")}
    if not files or spec["model"] == _B:
        body["aspect_ratio"] = spec["ratio"]
    if files:
        prepared = spec.get("_prepared") or {}
        media = prepared.get("media")
        if (prepared.get("request_id") != request_id or not isinstance(media, list) or len(media) != len(files)
                or any(not isinstance(m, dict) or m.get("role") != _ROLES[i] for i, m in enumerate(media))):
            raise ValueError("首尾帧尚未上传或对应关系异常，未发起生成")
        body["media"] = [{"role": m["role"], "url": _media_url(m.get("url"))} for m in media]
    if len(json.dumps(body, ensure_ascii=False).encode("utf-8")) > _MIB:
        raise ValueError("视频请求超过 1 MiB，请缩短提示词")
    return body


def _failure(data: dict) -> str:
    error = data.get("error")
    reason = data.get("reason_code") or data.get("error_code") or (error.get("code") if isinstance(error, dict) else "")
    message = {
        "insufficient_quota": "漫小白额度不足",
        "permission_denied": "请核对令牌和视频分组权限",
        "model_not_found": "当前分组没有该视频型号",
        "media_unavailable": "漫小白无法读取首尾帧",
        "precharge_failed": "预扣失败，请检查账户额度",
        "content_policy_violation": "内容审核未通过",
    }.get(str(reason), "请检查原任务")
    billing = {"refunded": "平台显示已退款", "not_charged": "平台显示未扣费"}
    return message + "，" + billing.get(str(data.get("billing_status")), "费用请核对原单账单")


def _transient(code):
    return code in (0, 408, 429) or 500 <= code < 600


def _receipt(mid, request_id, code, data, delay, *, submitting=False):
    out = dict(model=mid, request_id=request_id, status="unknown", message="漫小白受理结果待核对，请查原单，勿重复提交")
    if data.get("request_id", request_id) != request_id or data.get("model", mid) != mid:
        return out
    if delay:
        out["retry_after"] = delay
    state = data.get("state") or data.get("receipt_status")
    action = data.get("next_action")
    error = data.get("error")
    details = error.get("data") if isinstance(error, dict) else None
    tid = data.get("remote_id") or data.get("task_id") or (details.get("task_id") if isinstance(details, dict) else None)
    if tid:
        try:
            out["task_id"] = _identifier(tid)
        except ValueError:
            return out
    if state in ("rejected", "not_submitted", "failed"):
        out.update(status="failed", message="视频未受理，" + _failure(data))
    elif tid:
        # unconfirmed 仍可能给出可查询的原任务号。
        out.update(status="queued", message="已取得视频任务号，等待查询")
    elif action == "check_receipt" or state == "dispatching":
        out.update(status="queued", message="正在确认漫小白视频回执")
    elif state in ("unknown", "unconfirmed") or action in ("contact_support", "review_request"):
        return out
    elif submitting and code in (400, 401, 402, 403, 413, 415, 422):
        out.update(status="failed", message="视频请求被拒绝，" + _failure(data))
    elif submitting or _transient(code):
        out.update(status="queued", message="暂未确认提交结果，正在查原回执", retry_after=max(delay, 10))
    return out


def submit(key: str, spec: dict, files: list[Path], request_id: str) -> dict:
    payload = _payload(spec, files, request_id)
    _auth(key)
    # 主服务先持久化请求号，工作目录再用独占文件防止并发或重启后重复 POST。
    marker = Path(spec["_workdir"]) / "mxb-video.sent"
    try:
        with marker.open("x", encoding="ascii") as stream:
            stream.write(request_id)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        if marker.read_text(encoding="ascii") != request_id:
            raise ValueError("此任务已有提交记录，请查原单，勿重复提交") from None
        return recover(key, spec, request_id)
    with _client() as client:
        response = _request(client, "POST", f"/v1/videos/requests/{request_id}", key, body=payload)
    return _receipt(spec["model"], request_id, *response, submitting=True)


def recover(key: str, spec: dict, request_id: str) -> dict:
    _identifier(request_id, request=True)
    with _client() as client:
        response = _request(client, "GET", f"/v1/videos/requests/{request_id}", key)
    return _receipt(spec["model"], request_id, *response)


def poll(key: str, receipt: dict) -> dict:
    if not receipt.get("task_id"):
        return recover(key, receipt, receipt["request_id"])
    tid = _identifier(receipt["task_id"])
    mid = receipt["model"]
    out = dict(model=mid, task_id=tid, request_id=receipt["request_id"],
               status="unknown", message="无法确认视频状态，请核对原任务和令牌权限")
    with _client() as client:
        code, data, delay = _request(client, "GET", f"/v1/videos/{tid}", key)
    if _transient(code):
        out.update(status="running", message="视频进度查询暂不可用，稍后继续查询",
                   retry_after=max(delay, 15), progress=receipt.get("progress", 0))
        return out
    if code != 200 or (data.get("id") or data.get("task_id")) != tid or data.get("model", mid) != mid:
        return out
    status = data.get("status")
    if status in ("queued", "pending", "submitted"):
        out.update(status="queued", message="漫小白视频排队中")
    elif status in ("in_progress", "processing", "running"):
        out.update(status="running", message="正在生成视频")
    elif status in ("failed", "failure", "error", "cancelled", "canceled", "expired"):
        out.update(status="failed", message="视频生成失败，" + _failure(data))
    elif status in ("completed", "succeeded", "success", "done"):
        out.update(status="completed", message="视频已生成，等待下载", progress=100)
    if out["status"] in ("queued", "running"):
        progress = data.get("progress")
        if type(progress) is int and 0 <= progress <= 100:
            out["progress"] = progress
        if delay:
            out["retry_after"] = delay
    return out


def _redirect(response):
    # 只处理原单 content 返回的 HTTPS 跳转。拒绝 IP、非公网主机、用户信息和自定义端口。
    url = response.url.join(response.headers.get("Location", ""))
    if (url.scheme != "https" or url.userinfo or url.port is not None or not url.host
            or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", url.host)):
        raise ValueError("视频下载跳转地址不安全，已停止下载")
    if url.host not in ("api.manxiaobai.online", "manxiaobai.top", "openpix.cc"):
        addrs = socket.getaddrinfo(url.host, 443, type=socket.SOCK_STREAM)
        if not addrs or any(not ipaddress.ip_address(addr[4][0]).is_global for addr in addrs):
            raise ValueError("视频下载跳转指向非公网地址，已停止下载")
    return url


def _stream_video(response, partial: Path, offset: int) -> bool:
    """返回是否收齐全部分段。200 覆写未完成文件，206 仅追加匹配的区间。"""
    mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if mime and not mime.startswith("video/") and mime not in ("application/mp4", "application/octet-stream", "application/binary"):
        raise ValueError("下载返回的内容不是视频，请核对原任务")
    length = response.headers.get("Content-Length")
    if length is not None and not re.fullmatch(r"[0-9]{1,16}", length):
        raise ValueError("视频长度异常，已停止下载")
    expected = int(length) if length is not None else None
    if response.status_code == 206:
        span = re.fullmatch(r"bytes (\d{1,16})-(\d{1,16})/(\d{1,16})", response.headers.get("Content-Range", ""))
        if not span:
            raise ValueError("视频分段缺少有效长度，请重新下载原任务")
        first, last, total = map(int, span.groups())
        if first != offset or not first <= last < total or expected not in (None, last - first + 1):
            raise ValueError("视频续传位置或长度不一致，已停止拼接")
        expected = last + 1
    else:
        offset = 0
        total = expected
    if total is not None and total > _LIMIT:
        raise ValueError("视频超过工作台 512 MiB 下载上限")
    with partial.open("ab" if offset else "wb") as file:
        for chunk in response.iter_bytes(chunk_size=256 * 1024):
            if file.tell() + len(chunk) > min(_LIMIT, expected if expected is not None else _LIMIT):
                raise ValueError("视频超出预期长度，已停止下载")
            file.write(chunk)
        done = file.tell()
    if expected is not None and done != expected:
        raise ValueError("视频下载中断，请继续下载原任务")
    return total is None or done == total


def _fetch(client, source: httpx.URL, key: str, partial: Path):
    offset = partial.stat().st_size if partial.exists() else 0
    url = source
    redirects = 0
    # 分段由响应的 Content-Range 推进。失效断点最多回到文件开头一次。
    can_reset = offset > 0
    while True:
        headers = {"Accept-Encoding": "identity"}
        if url == source:
            headers.update(_auth(key))
        if offset:
            headers["Range"] = f"bytes={offset}-"
        client.cookies.clear()
        with client.stream("GET", url, headers=headers) as response:
            if response.is_redirect and redirects < 5 and response.headers.get("Location"):
                url = _redirect(response)
                redirects += 1
                continue
            if response.status_code == 416 and can_reset:
                offset, can_reset = 0, False
                continue
            if response.status_code not in (200, 206):
                raise ValueError("暂时无法下载视频，请从原任务恢复，勿重复生成")
            if _stream_video(response, partial, offset):
                return
            offset = partial.stat().st_size


def download(key: str, receipt: dict, folder: Path) -> list[Path]:
    if receipt.get("status") != "completed":
        raise ValueError("视频尚未生成完成")
    tid = _identifier(receipt.get("task_id"))
    source = httpx.URL(f"{_API}/v1/videos/{tid}/content")
    partial = folder / f"mxb-{tid}.mp4.part"
    try:
        with _client() as client:
            _fetch(client, source, key, partial)
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise ValueError("视频下载中断，请从原任务继续下载，勿重复生成") from None
    with partial.open("rb") as file:
        valid = file.read(12)[4:8] == b"ftyp" and partial.stat().st_size >= 10240
    if not valid:
        partial.unlink()
        raise ValueError("返回视频过短或缺少 MP4 文件头，请重新下载原任务")
    path = folder / f"mxb-{uuid4().hex}.mp4"
    partial.rename(path)
    return [path]
