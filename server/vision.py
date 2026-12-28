"""Project-scoped appearance checks. No network, face matching or remote inference."""

from bisect import bisect_left
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import logbook, media, store

router = APIRouter()
LIMITS = {"candidates": 12, "samples": 12, "frames": 72}
MAX_SECONDS = 300
TIMEOUT = 120
MODEL_ENV = "JINGCHANG_DINOV2_ONNX"
MODEL_SHA = "83141175ec78b4ff9a2bb58a4c7c264ba0054d1c2e122e5a8114b79a8d4179ea"
_FULL = (0., 0., 1., 1.)
_BUSY = threading.BoundedSemaphore(1)
_MODEL_LOCK = threading.Lock()
_MODEL_ERROR = "本机 DINOv2 模型不可用，请核对 ONNX 文件和运行库，或明确选择基础算法。"
_DECODE_ERROR = "无法解码画面，请核对图片、视频和 FFmpeg。"
_CACHE = OrderedDict()

AssetId = Annotated[str, Field(min_length=1, max_length=256)]
Region = Annotated[list[float], Field(min_length=4, max_length=4)]


class Options(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    candidates: list[AssetId] = Field(min_length=1, max_length=LIMITS["candidates"])
    samples: int = Field(default=5, ge=2, le=LIMITS["samples"])
    threshold: float = Field(default=60, ge=0, le=100)
    engine: Literal["auto", "baseline", "dinov2"] = "auto"
    roi: Region | None = None
    reference_roi: Region | None = None

    @field_validator("candidates")
    @classmethod
    def unique(cls, ids):
        if len(set(ids)) != len(ids):
            raise ValueError("候选素材不能重复")
        return ids

    @field_validator("roi", "reference_roi")
    @classmethod
    def region(cls, value):
        if value is None:
            return None
        x, y, w, h = value
        if min(x, y) < 0 or min(w, h) < .05 or max(x + w, y + h) > 1 + 1e-9:
            raise ValueError("选区需在画面内，宽高至少占 5%")
        return value


class VisionRequest(Options):
    reference: AssetId


def init():
    with store.db() as db:
        db.executescript("""
            create table if not exists vision_reports(
                id text primary key, project text not null, created real not null, value text not null);
            create index if not exists vision_by_project on vision_reports(project,created);
        """)


def _stamp(path):
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True)
class _Model:
    session: object
    np: object
    digest: str

    def embed(self, rgb):
        # The BitImageProcessor scales the shorter edge to 256, then takes 224
        # central pixels. Resample that box directly to avoid huge panorama buffers.
        w, h = rgb.size
        sw, sh = w * 256 // min(w, h), h * 256 // min(w, h)
        x, y = (sw - 224) // 2, (sh - 224) // 2
        box = (x * w / sw, y * h / sh, (x + 224) * w / sw, (y + 224) * h / sh)
        crop = rgb.resize((224, 224), Image.Resampling.BICUBIC, box=box)
        np = self.np
        try:
            values = np.asarray(crop, dtype=np.float32) / 255.
            values -= np.array([.485, .456, .406], dtype=np.float32)
            values /= np.array([.229, .224, .225], dtype=np.float32)
            pixels = np.ascontiguousarray(values.transpose(2, 0, 1)[None])
            result = self.session.run(["last_hidden_state"], {"pixel_values": pixels})[0]
            if result.shape != (1, 257, 384):
                raise ValueError
            return _unit(result[0, 0].tolist())
        except Exception:
            raise ValueError(_MODEL_ERROR) from None


def _unit(values):
    norm = math.sqrt(math.sumprod(values, values))
    if not math.isfinite(norm) or norm < 1e-8:
        raise ValueError(_MODEL_ERROR)
    return tuple(v / norm for v in values)


class _DigestMismatch(ValueError):
    pass


@lru_cache(maxsize=1)
def _load_model(path, stamp, expected):
    # Bytes, not an operator-controlled path. No adjacent ONNX external-data files.
    with path.open("rb") as handle:
        raw = handle.read(128 * 1024**2 + 1)
    if len(raw) != stamp[1] or _stamp(path) != stamp:
        raise ValueError
    if hashlib.sha256(raw).hexdigest() != expected:
        raise _DigestMismatch("DINOv2 模型 SHA256 校验失败，已拒绝加载。请核对来源和服务器配置。")
    import numpy as np
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.log_severity_level = 4
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = ort.InferenceSession(raw, sess_options=options, providers=["CPUExecutionProvider"])
    inputs = session.get_inputs()
    if (len(inputs) != 1 or inputs[0].name != "pixel_values" or inputs[0].type != "tensor(float)"
            or "last_hidden_state" not in (o.name for o in session.get_outputs())):
        raise ValueError
    model = _Model(session, np, expected)
    model.embed(Image.new("RGB", (224, 224), "#999999"))
    return model


def _model(engine):
    if engine == "baseline":
        return None
    configured = os.environ.get(MODEL_ENV, "").strip()
    if not configured and engine == "auto":
        return None
    try:
        path = Path(configured)
        if (not path.is_absolute() or configured.startswith(("\\\\", "//"))
                or path.suffix.lower() != ".onnx"):
            raise ValueError
        path = path.resolve(strict=True)
        if str(path).startswith(("\\\\", "//")) or not path.is_file():
            raise ValueError
        stamp = _stamp(path)
        if not 0 < stamp[1] <= 128 * 1024**2:
            raise ValueError
        with _MODEL_LOCK:
            return _load_model(path, stamp, os.environ.get("JINGCHANG_DINOV2_SHA256", MODEL_SHA).strip().lower())
    except _DigestMismatch:
        raise
    except Exception:
        raise ValueError(_MODEL_ERROR) from None


@dataclass(frozen=True)
class _Source:
    project: str
    asset: str
    kind: str
    path: Path
    stamp: tuple


def _source(pid, aid):
    # Validate the whole selection against this project before consulting a cache.
    row = store.one("select path,kind from assets where project=? and id=?", pid, aid)
    path = Path(row["path"])
    root = store.DATA.resolve()
    if (row["kind"] not in ("image", "video") or not path.is_relative_to(root)
            or str(path).startswith(("\\\\", "//"))):
        raise ValueError("请选择项目内的本机图片或视频。")
    path = path.resolve(strict=True)
    if not path.is_relative_to(root):
        raise ValueError("原文件已移出数据目录。")
    stamp = _stamp(media._local(path))
    if not 0 < stamp[1] <= (64 * 1024**2 if row["kind"] == "image" else 1024**3):
        raise ValueError("所选文件为空或超过大小限制。")
    return _Source(pid, aid, row["kind"], path, stamp)


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise ValueError("外观检查超时，请减少候选或采样帧数。")
    return left


def _box(size, region):
    width, height = size
    x, y, w, h = region
    left, top = min(width - 1, round(x * width)), min(height - 1, round(y * height))
    return left, top, max(left + 1, round((x + w) * width)), max(top + 1, round((y + h) * height))


def _image(path, region):
    with media._picture(path) as image:
        if image is None or image.width * image.height > 24_000_000 or max(image.size) > 16_384:
            raise ValueError("请选择不超过 2400 万像素、最长边 16384 的图片。")
        image = ImageOps.exif_transpose(image)
        crop = image.crop(_box(image.size, region))
        if crop.has_transparency_data:
            rgba = crop.convert("RGBA")
            crop = Image.new("RGB", rgba.size, "#191a1e")
            crop.paste(rgba, mask=rgba.getchannel("A"))
        return crop.convert("RGB")


@lru_cache(maxsize=6)
def _probe(source):
    info = media._probe(source.path)
    if (info.duration > MAX_SECONDS or info.width * info.height > 12_000_000
            or max(info.width, info.height) > 8192):
        raise ValueError("单条视频最长 300 秒，最多 1200 万像素，最长边 8192。")
    # Timestamp the actual packet sequence, including reordered B frames and
    # variable frame rate. Limit the packet scan separately from pixel decoding.
    raw = media._run(["ffprobe", "-v", "error", "-select_streams", "V:0", "-read_intervals", "%+#72001",
                      "-show_entries", "packet=pts_time:format=start_time", "-of", "default=nw=1",
                      *media._INPUT, "-i", str(source.path)], _DECODE_ERROR, 12)
    fields = raw.splitlines()
    pts = [float(line[9:]) for line in fields if line.startswith(b"pts_time=") and line != b"pts_time=N/A"]
    if len(pts) > 72_000:
        raise ValueError("视频采样范围超过 72000 个视频包，请先缩短片段。")
    start = next((float(line[11:]) for line in fields
                  if line.startswith(b"start_time=") and line != b"start_time=N/A"), 0.)
    points = sorted({round(t - start, 6) for t in pts if 0 <= t - start <= MAX_SECONDS})
    if not points:
        raise ValueError("视频没有有效的时间戳，请先转为带时间戳的视频。")
    return info, points


def _times(points, samples):
    if len(points) <= samples:
        return points
    # Snap to nearby real presentation times without sampling a frame twice.
    chosen = []
    low = 0
    for i in range(samples):
        target = points[0] + (points[-1] - points[0]) * i / (samples - 1)
        index = min(bisect_left(points, target, lo=low), len(points) - samples + i)
        if index > low and target - points[index-1] < points[index] - target:
            index -= 1
        chosen.append(points[index])
        low = index + 1
    return chosen


def _video(path, info, t, region, deadline):
    x, y, right, bottom = _box((info.width, info.height), region)
    w, h = right - x, bottom - y
    ratio = min(1., 768 / max(w, h))
    width, height = max(1, round(w * ratio)), max(1, round(h * ratio))
    filters = f"crop=w={w}:h={h}:x={x}:y={y}:exact=1,scale={width}:{height}:flags=bicubic"
    args = [*media._FFMPEG, *media._INPUT, "-threads", "2", "-max_pixels", "12000000",
            "-ss", f"{t:.6f}", "-i", str(path), "-map", "0:V:0", "-frames:v", "1",
            "-vf", filters, "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    raw = media._run(args, _DECODE_ERROR, min(20, _remaining(deadline)))
    if len(raw) != width * height * 3:
        raise ValueError(_DECODE_ERROR)
    return Image.frombytes("RGB", (width, height), raw)


@dataclass(frozen=True)
class _Features:
    rgb: bytes
    gray: bytes
    color: bytes
    edges: tuple
    texture: tuple
    sharpness: float
    exposure: float


def _percent(value):
    return round(100 * max(0., min(1., value)), 2)


def _features(image):
    """Small spatial color grid, luminance, oriented gradients and local binary patterns."""
    thumb = image.resize((64, 64), Image.Resampling.LANCZOS)
    gray = thumb.convert("L")
    data = gray.tobytes()
    gradients = [0.] * (4 * 4 * 8)
    texture = [0] * 256
    differences = 0
    # Ignore the border and very small variations from compression or scaling.
    for y in range(2, 62):
        for x in range(2, 62):
            p = y * 64 + x
            c = data[p]
            dx, dy = data[p+1] - data[p-1], data[p+64] - data[p-64]
            energy = math.hypot(dx, dy)
            if energy >= 6:
                cell = ((y - 2) // 15 * 4 + (x - 2) // 15) * 8
                angle = (math.atan2(dy, dx) % math.pi) * (8 / math.pi)
                index = math.floor(angle)
                gradients[cell + index % 8] += energy * (1 - (angle - index))
                gradients[cell + (index + 1) % 8] += energy * (angle - index)
            code = 0
            for offset in (-65, -64, -63, 1, 65, 64, 63, -1):
                code = (code << 1) | (data[p+offset] > c + 4)
            texture[code] += 1
            differences += (4*c - data[p-1] - data[p+1] - data[p-64] - data[p+64]) ** 2
    sharpness = _percent(1 - math.exp(-math.sqrt(differences / 3600) / 25))
    exposure = _percent(sum(gray.histogram()[9:247]) / len(data))
    small = thumb.resize((32, 32), Image.Resampling.BOX)
    return _Features(small.tobytes(), small.convert("L").tobytes(),
                     small.resize((8, 8), Image.Resampling.BOX).tobytes(),
                     tuple(math.sqrt(g) for g in gradients), tuple(texture), sharpness, exposure)


def _structure(a, b):
    # SSIM-inspired luminance/contrast/covariance comparison on sixteen 8×8 cells.
    total = 0.
    for y in range(0, 32, 8):
        for x in range(0, 32, 8):
            start = 32 * y + x
            left = b"".join(a[p:p+8] for p in range(start, start + 256, 32))
            right = b"".join(b[p:p+8] for p in range(start, start + 256, 32))
            u, v = sum(left)/64, sum(right)/64
            va = math.sumprod(left, left)/64 - u*u
            vb = math.sumprod(right, right)/64 - v*v
            cov = math.sumprod(left, right)/64 - u*v
            total += ((2*u*v + 6.5025) / (u*u + v*v + 6.5025)
                      * (2*cov + 58.5225) / (va + vb + 58.5225))
    return max(0., total / 16)


def _rmse(a, b):
    return math.sqrt(sum((x-y)**2 for x, y in zip(a, b)) / len(a))


def _compare(left, right):
    a, va = left
    b, vb = right
    na, nb = math.hypot(*a.edges), math.hypot(*b.edges)
    edges = math.sumprod(a.edges, b.edges) / (na * nb) if na and nb else float(na == nb)
    texture = sum(map(min, a.texture, b.texture)) / 3600
    parts = dict(color=_percent(1 - _rmse(a.color, b.color) / 150),
                 structure=_percent(_structure(a.gray, b.gray)),
                 edges=_percent(edges), texture=_percent(texture))
    # Blank fields have neither gradients nor reliable texture evidence.
    flat = not (na or nb)
    weights = (dict(color=.7, structure=.3, edges=0., texture=0.) if flat else
               dict(color=.2, structure=.35, edges=.3, texture=.15))
    if va is not None and vb is not None:
        parts["neural"] = _percent(math.sumprod(va, vb))
        contribution = .25 if flat else .6
        weights = {k: round(v*(1-contribution), 4) for k, v in weights.items()}
        weights["neural"] = contribution
    score = round(sum(parts[k] * weight for k, weight in weights.items()), 2)
    return dict(score=score, parts=parts, weights=weights)


def _frame(source, info, t, region, model, deadline):
    # This cache is only accessed inside the bounded analysis section. Never
    # persist an embedding, thumbnail or model input in a report or on disk.
    key = (source, t, region)
    entry = _CACHE.get(key)
    features, vector, digest = entry or (None, None, None)
    if features is None or (model and model.digest != digest):
        image = (_image(source.path, region) if info is None
                 else _video(source.path, info, t, region, deadline))
        with image:
            if features is None:
                features = _features(image)
            if model is not None:
                vector = model.embed(image)
                digest = model.digest
        _CACHE[key] = (features, vector, digest)
        if len(_CACHE) > 160:
            _CACHE.popitem(last=False)
    _CACHE.move_to_end(key)
    return features, vector if model is not None else None


def _duplicates(samples):
    """Near-identical cropped pixels throughout a pair, not just a similar subject."""
    found = []
    for (a, da, left), (b, db, right) in itertools.combinations(samples, 2):
        if a == b or (da and db and abs(da-db) > max(.1, .03 * max(da, db))):
            continue
        n = max(len(left), len(right))
        scores = []
        for i in range(n):
            x = left[round(i * (len(left)-1) / max(1, n-1))][0]
            y = right[round(i * (len(right)-1) / max(1, n-1))][0]
            pixel = 1 - _rmse(x.rgb, y.rgb) / 255
            if pixel < .95:
                break
            scores.append(.7 * pixel + .3 * _structure(x.gray, y.gray))
        if len(scores) == n and min(scores) >= .95 and sum(scores) / n >= .975:
            found.append(dict(a=a, b=b, score=_percent(sum(scores)/n)))
    return found


def _item(source, info, points, samples, reference, threshold):
    frames, motion = [], []
    for i, (point, sample) in enumerate(zip(points, samples)):
        f = sample[0]
        if i:
            prev = samples[i-1][0].gray
            motion.append(sum(abs(x - y) for x, y in zip(f.gray, prev)) / (255 * len(prev)))
        comparison = (_compare(reference, sample) if reference is not None
                      else dict(score=None, parts={}, weights={}))
        frames.append(dict(time=round(point, 6), exposure=f.exposure, sharpness=f.sharpness, **comparison))
    worst = min(frames, key=lambda row: row["score"]) if reference else None
    return dict(asset=source.asset, kind=source.kind, duration=info.duration if info else 0.,
                motion=_percent(sum(motion) / max(1, len(motion))),
                score=round(sum(f["score"] for f in frames)/len(frames), 2) if reference else None,
                minimum=worst["score"] if worst else None, worstAt=worst["time"] if worst else None,
                drift=[f["time"] for f in frames if reference and f["score"] < threshold], frames=frames)


def analyze(pid, reference, candidates, *, samples=5, engine="auto", roi=None, threshold=60,
            reference_roi=None):
    """Shared selection/vision computation. Only internal selection may omit reference."""
    options = Options(candidates=candidates, samples=samples, engine=engine, roi=roi,
                      threshold=threshold, reference_roi=reference_roi)
    store.project(pid)
    if not _BUSY.acquire(blocking=False):
        raise HTTPException(429, "正在进行其他外观检查，请稍后再试。")
    deadline = time.monotonic() + TIMEOUT
    try:
        ref = _source(pid, reference) if reference is not None else None
        if ref and ref.kind != "image":
            raise ValueError("参考素材必须是图片。")
        sources = [_source(pid, aid) for aid in options.candidates]
        frames = sum(samples if a.kind == "video" else 1 for a in sources)
        if frames > LIMITS["frames"]:
            raise ValueError("候选采样超过 72 帧，请减少素材或采样数量。")
        model = _model(engine)
        region = tuple(options.roi or _FULL)
        ref_region = tuple(options.reference_roi or region)
        _remaining(deadline)
        anchor = _frame(ref, None, 0., ref_region, model, deadline) if ref else None
        rows, groups = [], []
        if ref and reference not in candidates:
            groups.append((reference, 0., [anchor]))
        for source in sources:
            _remaining(deadline)
            info, timeline = _probe(source) if source.kind == "video" else (None, [0.])
            points = _times(timeline, options.samples)
            extracted = []
            for point in points:
                _remaining(deadline)
                extracted.append(_frame(source, info, point, region, model, deadline))
            item = _item(source, info, points, extracted, anchor, options.threshold)
            rows.append(item)
            groups.append((source.asset, item["duration"], extracted))
        duplicates = _duplicates(groups)
        for source in ([ref] if ref else []) + sources:
            if _source(pid, source.asset) != source:
                raise ValueError("检查期间素材发生变化，请重新检查。")
        _remaining(deadline)
        return dict(reference=reference, engine="dinov2" if model else "baseline",
                    model_sha256=model.digest if model else None, version=1,
                    samples=samples, threshold=options.threshold, roi=list(region),
                    reference_roi=list(ref_region), items=rows, duplicates=duplicates)
    except (OSError, RuntimeError, SyntaxError, Image.DecompressionBombError):
        raise ValueError(_DECODE_ERROR) from None
    finally:
        _BUSY.release()


@router.get("/api/p/{pid}/vision")
def reports(pid: str):
    store.project(pid)
    engines = ["baseline"]
    error = None
    try:
        if _model("auto") is not None:
            engines.append("dinov2")
    except ValueError as exc:
        error = str(exc)
    rows = store.all_rows("""select id, created, json_extract(value,'$.reference') as reference,
                           json_extract(value,'$.engine') as engine, json_extract(value,'$.actor') as actor,
                           json_array_length(value,'$.items') as count from vision_reports
                           where project=? order by created desc limit 100""", pid)
    return dict(engines=engines, default=engines[-1], limits=LIMITS, modelError=error, reports=rows)


@router.get("/api/p/{pid}/vision/{report_id}")
def detail(pid: str, report_id: str):
    store.project(pid)
    rows = store.all_rows("select value from vision_reports where project=? and id=?", pid, report_id)
    if not rows:
        raise HTTPException(404, "找不到本项目的视觉报告。")
    return json.loads(rows[0]["value"])


@router.post("/api/p/{pid}/vision")
def compare(pid: str, body: VisionRequest, request: Request):
    result = analyze(pid, **body.model_dump())
    actor = "Codex" if request.headers.get("x-operator") == "codex" else "手动"
    report = dict(id=store.uid(), created=time.time(), actor=actor, **result)
    count = len(report["items"])
    drift = sum(len(item["drift"]) for item in report["items"])
    notes = f"检查 {count} 条候选，{drift} 个采样点低于阈值，{len(report['duplicates'])} 组近重复。"
    with store.db() as db:
        db.execute("insert into vision_reports(id,project,created,value) values(?,?,?,?)",
                   (report["id"], pid, report["created"], store.js(report)))
        logbook.emit(pid, actor, "审片", "外观一致性检查", notes, connection=db,
                     inputs=list(dict.fromkeys([body.reference, *body.candidates])),
                     params={"视觉报告": report["id"], "算法": report["engine"],
                             "阈值": str(body.threshold), "每段采样上限": str(body.samples)})
    return report
