"""Offline, time-addressed technical checks on the first picture and sound tracks."""

from collections import OrderedDict
import math
from pathlib import Path
import subprocess
import tempfile
import threading

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import logbook, media, store


router = APIRouter()
MAX_SECONDS = 1200
MAX_FINDINGS = 500
TIMEOUT = 180
_KINDS = ("black", "freeze", "silence", "clipping")
_LABELS = ("黑场", "冻结", "静音", "削波风险")
_LOCK = threading.Lock()
_BUSY = set()
_CACHE = OrderedDict()
_SCAN_ERROR = "技术审片未完成，请检查视频、音轨和 FFmpeg 配置。"


class QualityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    asset: str = Field(min_length=1, max_length=256)
    black_seconds: float = Field(default=0.35, ge=0.1, le=60)
    freeze_seconds: float = Field(default=1.5, ge=0.1, le=60)
    silence_seconds: float = Field(default=1.0, ge=0.1, le=60)


def _frames(file):
    """Read filter metadata, never human-readable FFmpeg diagnostics or source tags."""
    if file.stat().st_size > 64 * 1024**2:
        raise ValueError("分析数据过多，请缩短片段后重试。")
    pts = None
    fields = {}
    with file.open(encoding="ascii") as stream:
        for row in stream:
            if row.startswith("frame:"):
                if pts is not None:
                    yield pts, fields
                pts = float(row.split("pts_time:", 1)[1].split()[0])
                if not math.isfinite(pts):
                    raise ValueError("时间戳不可用")
                fields = {}
            elif row.startswith("lavfi."):
                key, _, raw = row.strip().partition("=")
                value = float(raw)
                if not math.isfinite(value) and not (key.endswith("Peak_level") and value == -math.inf):
                    raise ValueError("元数据不可用")
                fields[key] = value
    if pts is not None:
        yield pts, fields


def _decode(path, info, options, folder):
    # A freeze continuing through EOF has no following frame to trigger detection.
    # Detect one frame earlier and apply the exact threshold to the completed span.
    freeze = max(0.001, options.freeze_seconds - 1 / float(info.rate) - 0.00001)
    vf = ("scale=w='min(960,iw)':h='min(960,ih)':force_original_aspect_ratio=decrease:"
          "force_divisible_by=2:flags=area,format=yuv420p,metadata=mode=delete,"
          "blackdetect=d=0:pic_th=0.98:pix_th=0.1,"
          f"freezedetect=n=-60dB:d={freeze:.6f},metadata=mode=print:file=video.txt")
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror",
           "-filter_threads", "2", *media._INPUT, "-threads", "2", "-t", f"{info.duration:.6f}",
           "-i", str(path), "-map", "0:V:0", "-vf", vf, "-fps_mode", "passthrough"]
    if info.audio:
        af = ("ametadata=mode=delete,aformat=sample_fmts=fltp,aresample=48000,"
              "asetnsamples=n=4800:p=0,"
              f"silencedetect=n=-50dB:d={options.silence_seconds:.6f},"
              "astats=metadata=1:reset=1:measure_perchannel=none:"
              "measure_overall=Peak_level+Number_of_samples,ametadata=mode=print:file=audio.txt")
        cmd += ["-map", "0:a:0", "-af", af, "-c:a", "pcm_f32le"]
    cmd += ["-abort_on", "empty_output_stream", "-f", "null", "-"]
    try:
        subprocess.run(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise ValueError("技术审片超时，请先截取较短的片段再试。") from None
    except (OSError, subprocess.CalledProcessError):
        raise ValueError(_SCAN_ERROR) from None


def _collect(folder, duration, audio, options):
    spans = {kind: [] for kind in _KINDS}
    pending = {}
    limits = dict(black=options.black_seconds, freeze=options.freeze_seconds, silence=options.silence_seconds)

    def add(kind, start, end):
        start, end = max(0, start), min(end, duration)
        if end <= start or end - start + 0.00001 < limits.get(kind, 0):
            return
        ranges = spans[kind]
        if kind == "clipping" and ranges and start <= ranges[-1][1] + 0.0001:
            ranges[-1][1] = max(ranges[-1][1], end)
        else:
            ranges.append([start, end])

    def markers(fields, kind, prefix):
        for tag, value in fields.items():
            if tag == prefix + "_start":
                pending[kind] = value
            elif tag == prefix + "_end" and kind in pending:
                add(kind, pending.pop(kind), value)

    for _, fields in _frames(folder / "video.txt"):
        markers(fields, "black", "lavfi.black")
        markers(fields, "freeze", "lavfi.freezedetect.freeze")
    peak = -math.inf
    audio_end = None
    if audio:
        for pts, fields in _frames(folder / "audio.txt"):
            markers(fields, "silence", "lavfi.silence")
            # A short final window and an audio track ending before the picture
            # must not be stretched to the end of the video.
            audio_end = pts + fields["lavfi.astats.Overall.Number_of_samples"] / 48000
            level = fields["lavfi.astats.Overall.Peak_level"]
            if pts >= duration or audio_end <= 0:
                continue
            peak = max(peak, level)
            if level >= -0.01:
                add("clipping", pts, audio_end)
        if audio_end is None:
            raise ValueError("音轨缺少可分析的采样。")
    for kind, start in pending.items():
        add(kind, start, audio_end if kind == "silence" else duration)

    summary = {kind: {"count": len(items), "seconds": round(sum(b-a for a, b in items), 6)}
               for kind, items in spans.items()}
    results = sorted((a, kind, b) for kind, items in spans.items() for a, b in items)
    findings = [{"kind": k, "start": round(a, 6), "end": round(b, 6)}
                for a, k, b in results[:MAX_FINDINGS]]
    return dict(findings=findings, total=len(results), truncated=len(results) > MAX_FINDINGS,
                summary=summary, peak_dbfs=round(peak, 4) if math.isfinite(peak) else None)


def _scan(path, options):
    info = media._probe(path)
    if info.duration > MAX_SECONDS:
        raise ValueError("单次技术审片最长 20 分钟，请先选段。")
    if info.width * info.height > 12_000_000 or info.duration * float(info.rate) > 144_000:
        raise ValueError("视频像素或帧数过多，请缩小尺寸或选段后再试。")
    with tempfile.TemporaryDirectory(dir=store.CACHE) as folder:
        _decode(path, info, options, folder)
        try:
            result = _collect(Path(folder), info.duration, info.audio, options)
        except (ValueError, IndexError, KeyError, OSError):
            raise ValueError(_SCAN_ERROR) from None
    return dict(asset=options.asset, duration=info.duration, fps=float(info.rate), audio=info.audio,
                thresholds=options.model_dump(exclude={"asset"}), **result)


def _stamp(path):
    try:
        stat = path.stat()
    except OSError:
        raise ValueError("本地原文件不可用，请重新检查素材。") from None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@router.post("/api/p/{pid}/quality")
def quality(pid: str, body: QualityRequest, request: Request):
    store.project(pid)
    asset = store.asset(body.asset, pid)
    if asset["kind"] != "video":
        raise ValueError("技术审片需要视频素材。")
    path = media._local(Path(asset["path"]).resolve())
    stamp = _stamp(path)
    key = (pid, body.asset, path, stamp, body.black_seconds, body.freeze_seconds, body.silence_seconds)
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return dict(_CACHE[key], cached=True)
        if key in _BUSY:
            raise HTTPException(409, "这条视频正在按相同条件审片，请稍后再试。")
        if len(_BUSY) >= 2:
            raise HTTPException(429, "已有两条视频在审片，请稍后再试。")
        _BUSY.add(key)
    try:
        report = _scan(path, body)
        if _stamp(path) != stamp:
            raise ValueError("审片期间原文件发生变化，请重新检查。")
        counts = report["summary"]
        note = "，".join(f"{label} {counts[kind]['count']} 段" for kind, label in zip(_KINDS, _LABELS)
                         if report["audio"] or kind in ("black", "freeze"))
        if not report["audio"]:
            note += "，无音轨"
        actor = "Codex" if request.headers.get("x-operator") == "codex" else "手动"
        logbook.emit(pid, actor, "审片", "视频技术检查", note, inputs=[body.asset],
                     params={"时长": f"{report['duration']:.3f} 秒", "帧率": f"{report['fps']:.3f} fps"})
        with _LOCK:
            _CACHE[key] = report
            if len(_CACHE) > 64:
                _CACHE.popitem(last=False)
        return dict(report, cached=False)
    finally:
        with _LOCK:
            _BUSY.discard(key)
