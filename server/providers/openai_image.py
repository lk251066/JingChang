"""可选的 OpenAI Images 兼容接口。预检离线，确认后只提交一次。"""

import base64
from contextlib import ExitStack
import hmac
from io import BytesIO
import json
from os import getenv
from pathlib import Path
import re
import secrets
from urllib.parse import unquote, urlsplit

import httpx
from PIL import Image


_OFFICIAL = "https://api.openai.com"
_MODEL = "gpt-image-2.6-flare"
_SIZES = {
    "1:1": "1024x1024", "3:2": "1536x1024", "2:3": "1024x1536",
    "16:9": "1536x864", "9:16": "864x1536",
}
_FORMATS = {"PNG": ("png", "image/png"), "JPEG": ("jpg", "image/jpeg"), "WEBP": ("webp", "image/webp")}
_MB = 1024 * 1024
_MAX_IMAGE = 32 * _MB
_MAX_INPUTS = 16
_SESSION = secrets.token_bytes(32)
_LOCAL = {"127.0.0.1", "[::1]", "localhost"}
_INVALID_URL = "请检查 OpenAI 兼容接口地址、协议及允许的来源"


def _origin(value: str) -> str:
    """只接受精确来源。解析后重新拼接，避免请求库以另一种方式解释地址。"""
    match = re.fullmatch(r"(https?)://(\[::1\]|[a-z0-9.-]+)(?::([1-9][0-9]{0,4}))?/?", value.lower())
    if not match:
        raise ValueError(_INVALID_URL)
    scheme, host, port = match.groups()
    if host not in _LOCAL:
        if scheme != "https" or not re.fullmatch(
            r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host
        ):
            raise ValueError(_INVALID_URL)
    if port and int(port) > 65535:
        raise ValueError(_INVALID_URL)
    if host == "localhost":
        host = "127.0.0.1"
    default = "443" if scheme == "https" else "80"
    return f"{scheme}://{host}" + (f":{port}" if port and port != default else "")


def _config() -> tuple[str, str, list[str], str]:
    raw = getenv("JINGCHANG_OPENAI_BASE_URL", _OFFICIAL + "/v1")
    match = re.fullmatch(r"(https?://[^/]+)((?:/[A-Za-z0-9_-]+)*/v1)/?", raw)
    if not match:
        raise ValueError("请将 JINGCHANG_OPENAI_BASE_URL 设为以 /v1 结尾的接口地址")
    origin = _origin(match[1])
    allowed = getenv("JINGCHANG_OPENAI_ALLOWED_ORIGIN", "")
    if allowed and _origin(allowed) != origin:
        raise ValueError("OpenAI 兼容接口地址与已授权来源不一致，请核对环境变量")
    if origin == _OFFICIAL:
        label = "OpenAI 官方"
    elif urlsplit(origin).hostname in ("127.0.0.1", "::1"):
        label = "本机回环接口"
    else:
        if not allowed:
            raise ValueError("请通过 JINGCHANG_OPENAI_ALLOWED_ORIGIN 明确授权自定义 HTTPS 服务")
        label = "自定义 HTTPS 接口"
    model = getenv("JINGCHANG_OPENAI_MODEL", _MODEL)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,159}", model) or "://" in model:
        raise ValueError("请检查 JINGCHANG_OPENAI_MODEL 模型标识")
    downloads = [origin]
    for item in getenv("JINGCHANG_OPENAI_DOWNLOAD_ORIGINS", "").split(","):
        if item.strip():
            extra = _origin(item.strip())
            if not extra.startswith("https://") or urlsplit(extra).hostname in ("127.0.0.1", "::1"):
                raise ValueError("额外的图片下载来源须为 HTTPS 域名")
            downloads.append(extra)
    return origin + match[2], model, downloads, label


def catalog() -> list[dict]:
    try:
        label = _config()[3]
    except ValueError:
        label = "请检查接口配置"
    return [{
        "id": "openai-image", "name": "OpenAI 兼容图片", "provider": "openai_image", "kind": "image",
        "ratios": list(_SIZES), "resolutions": ["1K"], "durations": [],
        "min_inputs": 0, "max_inputs": _MAX_INPUTS, "allows_last": False,
        "default_ratio": "1:1", "default_resolution": "1K", "prices": {}, "source_label": label,
        "note": "不选图时生成新图。添加图片后按顺序编辑或参考，实际能力与费用取决于配置的模型。",
    }]


def validate(spec: dict) -> None:
    if spec.get("model") != "openai-image" or spec.get("duration", 0) != 0:
        raise ValueError("请选择 OpenAI 兼容图片模型，不支持视频时长")
    if spec.get("ratio") not in tuple(_SIZES) or spec.get("resolution") != "1K":
        raise ValueError("该接口不支持所选画幅或清晰度")
    prompt = spec.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000:
        raise ValueError("请输入 1 至 32000 个字符的图片提示词")
    refs = spec.get("inputs")
    if not isinstance(refs, list) or len(refs) > _MAX_INPUTS or not all(isinstance(i, str) and i for i in refs):
        raise ValueError("请按顺序选择至多 16 张输入图")


def _image_format(source) -> str:
    with Image.open(source, formats=list(_FORMATS)) as image:
        if image.width * image.height > 40_000_000 or getattr(image, "is_animated", False):
            raise ValueError
        image.load()
        return image.format


def validate_files(files: list[Path]) -> list[str]:
    if len(files) > _MAX_INPUTS:
        raise ValueError("最多选择 16 张输入图")
    formats = []
    total = 0
    for i, path in enumerate(files, 1):
        try:
            size = path.stat().st_size
            total += size
            if size > _MAX_IMAGE or total > 64 * _MB:
                raise ValueError
            formats.append(_image_format(path))
        except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
            raise ValueError(f"请检查第 {i} 张图，需为静态 PNG、JPEG 或 WebP，单张至多 4000 万像素、32 MB，总计至多 64 MB") from None
    return formats


def _checked(key: str, spec: dict, *, preview: bool = False) -> tuple[str, str, list[str]]:
    validate(spec)
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,1024}", key):
        raise ValueError("请在服务端设置有效的 JINGCHANG_OPENAI_API_KEY")
    base, model, downloads, _ = _config()
    # 预检只保存本进程的校验值。切换账户、端点或参数后必须重新核对。
    payload = [key, base, model, downloads, spec["prompt"], spec["inputs"], spec["ratio"]]
    check = hmac.digest(_SESSION, json.dumps(payload).encode(), "sha256").hex()
    if preview and "_openai_check" not in spec:
        spec["_openai_check"] = check
    if spec.get("_openai_check") != check:
        raise ValueError("尚未预检或接口配置、生成参数已变化，请重新预检并确认")
    return base, model, downloads


def quote(key: str, spec: dict) -> None:
    _checked(key, spec, preview=True)
    return None


def prepare(key: str, spec: dict, files: list[Path], request_id: str) -> dict:
    _checked(key, spec)
    if not re.fullmatch(r"[0-9a-f]{32}", request_id) or len(spec["inputs"]) != len(files):
        raise ValueError("单次确认记录或输入图数量不符，请重新预检")
    return {"request": request_id, "formats": validate_files(files)}


def _client() -> httpx.Client:
    return httpx.Client(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(300, connect=12),
                        headers={"Accept-Encoding": "identity"})


def _read(response: httpx.Response, limit: int) -> bytearray:
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError
    if not 0 <= int(response.headers.get("content-length", "0")) <= limit:
        raise ValueError
    data = bytearray()
    for chunk in response.iter_bytes(65536):
        if len(data) + len(chunk) > limit:
            raise ValueError
        data.extend(chunk)
    return data


def _url(value: str, allowed: list[str], key: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,8192}", value) or "\\" in value or "#" in value:
        raise ValueError
    if key and (key in value or key in unquote(value)):
        raise ValueError
    if value.startswith("/") and not value.startswith("//"):
        value = allowed[0] + value
    link = urlsplit(value)
    origin = _origin(link.scheme + "://" + link.netloc)
    if origin not in allowed:
        raise ValueError
    return origin + link.path + ("?" + link.query if link.query else "")


def _save_image(data: bytes | bytearray, folder: Path) -> Path:
    if len(data) > _MAX_IMAGE:
        raise ValueError
    ext = _FORMATS[_image_format(BytesIO(data))][0]
    folder.mkdir(exist_ok=True)
    dest = folder / ("openai-image." + ext)
    part = dest.with_suffix(".part")
    part.write_bytes(data)
    part.replace(dest)
    return dest


def submit(key: str, spec: dict, files: list[Path], request_id: str) -> dict:
    base, model, downloads = _checked(key, spec)
    prepared = spec.get("_prepared") or {}
    formats = prepared.get("formats", [])
    if prepared.get("request") != request_id or len(files) != len(formats) or len(files) != len(spec["inputs"]):
        raise ValueError("缺少本次生成确认记录，请重新预检")
    workdir = Path(spec["_workdir"])
    fields = {"model": model, "prompt": spec["prompt"], "n": 1, "size": _SIZES[spec["ratio"]]}
    url = base + ("/images/edits" if files else "/images/generations")
    headers = {"Authorization": "Bearer " + key}
    unknown = {"status": "unknown", "message": "图片接口未返回有效结果，请核对服务记录与费用，未自动重发"}
    try:
        with ExitStack() as stack:
            args = {"json": fields}
            if files:
                parts = []
                for i, (path, fmt) in enumerate(zip(files, formats, strict=True), 1):
                    ext, mime = _FORMATS[fmt]
                    image = stack.enter_context(path.open("rb"))
                    parts.append(("image[]" if len(files) > 1 else "image", (f"image-{i:02}.{ext}", image, mime)))
                args = {"data": fields, "files": parts}
            client = stack.enter_context(_client())
            with client.stream("POST", url, headers=headers, **args) as response:
                status = response.status_code
                if 400 <= status < 500 and status != 408:
                    reason = "检查密钥与权限" if status in (401, 403) else "检查接口、模型、额度与参数"
                    return {"status": "failed", "message": f"图片接口拒绝请求（HTTP {status}），请{reason}"}
                if not response.is_success:
                    return unknown
                result = json.loads(_read(response, 48 * _MB))
        items = result.get("data") if isinstance(result, dict) else None
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
            return unknown
        inline = items[0].get("b64_json")
        if isinstance(inline, str) and inline:
            _save_image(base64.b64decode(inline, validate=True), workdir / "results")
        else:
            # 临时签名仅保存在此任务目录。入库失败时可重新取图，无需再次生成。
            link = _url(items[0].get("url"), downloads, key)
            with (workdir / ".openai-download").open("x", encoding="ascii") as ticket:
                ticket.write(link)
    except (httpx.HTTPError, OSError, ValueError, SyntaxError, Image.DecompressionBombError, RecursionError):
        return unknown
    return {"status": "completed", "message": "已收到图片结果"}


def poll(key: str, receipt: dict) -> dict:
    # Images 是同步接口，没有可供轮询的任务 ID。
    return receipt


def download(key: str, receipt: dict, folder: Path) -> list[Path]:
    if receipt.get("status") != "completed":
        raise ValueError("尚未获得图片回执")
    ticket = folder.parent / ".openai-download"
    try:
        for fmt, (ext, _) in _FORMATS.items():
            dest = folder / ("openai-image." + ext)
            if dest.is_file() and dest.stat().st_size <= _MAX_IMAGE and _image_format(dest) == fmt:
                ticket.unlink(missing_ok=True)
                return [dest]
        if ticket.stat().st_size > 8192:
            raise ValueError
        url = _url(ticket.read_text(encoding="ascii"), _config()[2], key)
        # 新客户端只下载图片，不转交密钥、Cookie 或源请求头。
        with _client() as client, client.stream("GET", url) as response:
            if response.status_code != 200:
                raise ValueError
            dest = _save_image(_read(response, _MAX_IMAGE), folder)
        ticket.unlink()
        return [dest]
    except (httpx.HTTPError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise ValueError("图片下载或校验失败，请检查下载来源及链接有效期，可重取原图，无需重新生成") from None
