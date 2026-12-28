import ctypes as C
import os
from pathlib import Path
import re


class Blob(C.Structure):
    _fields_ = [("size", C.c_uint32), ("data", C.c_void_p)]


def _dpapi(raw: bytes, decrypt: bool) -> bytes:
    if os.name != "nt":
        raise ValueError("请在 Windows 下保存，或使用环境变量")
    buf = C.create_string_buffer(raw)
    pin = Blob(len(raw), C.addressof(buf))
    out = Blob()
    crypt = C.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(C.byref(pin), None, None, None, None, 1, C.byref(out)):
        raise ValueError("当前 Windows 账号无法读取本机凭据")
    try:
        return C.string_at(out.data, out.size)
    finally:
        C.windll.kernel32.LocalFree(C.c_void_p(out.data))


def _file(service: str):
    if service not in ("mxb", "grsai"):
        raise ValueError("未知服务")
    return Path(os.getenv("LOCALAPPDATA", Path.home())) / "JingChang" / "secrets" / (service + ".dpapi")


def env_key(service: str):
    name = {"grsai": "GRSAI_API_KEY", "mxb": "MXB_API_KEY", "openai_image": "JINGCHANG_OPENAI_API_KEY"}.get(service)
    return os.environ.get(name, "").strip() if name else ""


def can_save(service: str):
    return os.name == "nt" and service in ("mxb","grsai")


def key(provider: str):
    service = {"mxb_video":"mxb","mxb_image":"mxb"}.get(provider, provider)
    value = env_key(service)
    if value or not can_save(service):
        return value
    try:
        raw = bytes.fromhex(_file(service).read_text(encoding="utf-8-sig").strip())
        return _dpapi(raw, True).decode("utf-16-le").strip()
    except (OSError, ValueError):
        return ""


def save(service: str, value: str):
    dest = _file(service)
    if env_key(service):
        raise ValueError("已使用环境变量，本机文件不会覆盖环境变量")
    if not re.fullmatch(r"[!-~]{10,512}", value.strip()):
        raise ValueError("请检查密钥格式")
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_suffix(".new")
    temp.write_text(_dpapi(value.strip().encode("utf-16-le"), False).hex(), encoding="ascii")
    temp.replace(dest)
