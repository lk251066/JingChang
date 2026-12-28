"""Project-local audio sources, a revisioned mix and a non-destructive MP4 bounce."""

import json
import math
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import logbook, media, store as s


router = APIRouter(prefix="/api/p/{pid}/mix")
MAX_SOURCE_BYTES = 256 * 1024**2
AUDIO_FORMATS = {".wav": "wav", ".mp3": "mp3", ".m4a": "mov,mp4,m4a,3gp,3g2,mj2", ".flac": "flac"}
_RATE = 48000
_INVALID = "音频无法读取，请检查文件格式及完整性。"
_LOCK = threading.Lock()
_BUSY = set()
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")]
Gain = Annotated[float, Field(ge=-60, le=12)]


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Track(_Strict):
    id: Identifier
    asset: Identifier
    label: str = Field(default="音轨", max_length=80)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    offset: float = Field(default=0, ge=0)
    gain_db: Gain = 0
    fade_in: float = Field(default=0, ge=0)
    fade_out: float = Field(default=0, ge=0)
    muted: bool = False


class Mix(_Strict):
    video: Identifier
    original_db: Gain = 0
    muted: bool = False
    tracks: list[Track] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def unique_tracks(self):
        if len(set(t.id for t in self.tracks)) != len(self.tracks):
            raise ValueError("混音轨道编号不能重复。")
        return self

    def check_times(self, durations):
        duration = durations[self.video]
        if not 0.001 <= duration <= 7200:
            raise ValueError("混音视频时长须在 2 小时以内。")
        for i, t in enumerate(self.tracks, 1):
            if not t.label.strip() or "\0" in t.label:
                raise ValueError(f"请填写第 {i} 轨的名称。")
            end = min(t.end, durations[t.asset])
            span = min(end - t.start, duration - t.offset)
            if span < 0.001 - 1e-9 or t.end > end + 0.001:
                raise ValueError(f"第 {i} 轨超出片长或音频范围，有效片段至少为 1 毫秒。")
            if t.fade_in + t.fade_out > span + 0.001:
                raise ValueError(f"第 {i} 轨淡入和淡出总长超过实际播放时长。")


class Save(_Strict):
    rev: int = Field(ge=0)
    value: Mix


class Render(_Strict):
    rev: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=120)


def _actor(request):
    return "Codex" if request.headers.get("x-operator") == "codex" else "手动"


def _audio_input(path):
    suffix = path.suffix.lower()
    if suffix not in AUDIO_FORMATS:
        raise ValueError("请选择 WAV、MP3、M4A 或 FLAC 音频。")
    # Use the same narrow demuxer list for probing and decoding. MOV external
    # tracks stay disabled. Never infer playlists or allow network protocols.
    return ["-protocol_whitelist", "file", "-format_whitelist", AUDIO_FORMATS[suffix]]


def inspect_audio(path: Path):
    path = media._local(path)
    if not 0 < path.stat().st_size <= MAX_SOURCE_BYTES:
        raise ValueError("音频文件为空或超过 256 MiB。")
    raw = media._run(["ffprobe", "-v", "error", "-of", "json", "-show_entries",
                      "stream=codec_type,channels,sample_rate,duration:stream_disposition=attached_pic:"
                      "format=duration", *_audio_input(path), "-i", str(path)], _INVALID, 20)
    try:
        info = json.loads(raw)
        streams = [item for item in info["streams"] if not item.get("disposition", {}).get("attached_pic")]
        audio, = streams
        duration = float(audio.get("duration") or info["format"]["duration"])
        if (audio["codec_type"] != "audio" or not 1 <= audio["channels"] <= 8
                or not 1000 <= int(audio["sample_rate"]) <= 384000 or not math.isfinite(duration)
                or not 0.001 <= duration <= 86400):
            raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError):
        raise ValueError("请选择一条有效音频，最长 24 小时，不可包含视频轨道。") from None
    return dict(kind="audio", width=0, height=0, duration=duration, fps=0.0)


def _new_file(pid, folder, suffix):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", pid):
        raise ValueError("项目编号无效。")
    root = s.DATA / "projects" / pid / folder
    if root.resolve() != root:
        raise ValueError("项目目录不能指向外部位置。")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=root, suffix=suffix, delete=False) as file:
        return Path(file.name)


def _register(pid, path, meta, name, actor, title, note, inputs=(), params=None):
    audio = meta["kind"] == "audio"
    item = dict(meta, id=s.uid(), project=pid, path=str(path), name=name,
                category="音频" if audio else "混音", source="本地导入" if audio else "本机 FFmpeg",
                created=time.time(), focus=0, rank=0)
    with s.db() as db:
        db.execute("""insert into assets(id,project,path,name,kind,category,width,height,duration,fps,
                      source,created,focus,rank) values(:id,:project,:path,:name,:kind,:category,:width,
                      :height,:duration,:fps,:source,:created,:focus,:rank)""", item)
        logbook.emit(pid, actor, "剪辑", title, note, inputs, [item["id"]], params=params, connection=db)
    return item


def _source(row):
    return dict(id=row["id"], name=row["name"], duration=row["duration"], url="/media/" + row["id"])


@router.get("/sources")
def sources(pid: str):
    s.project(pid)
    rows = s.all_rows("select id,name,duration from assets where project=? and kind='audio' order by created desc", pid)
    return {"sources": [_source(r) for r in rows]}


@router.post("/sources")
def upload(pid: str, file: UploadFile, request: Request):
    s.project(pid)
    name = Path((file.filename or "").replace("\\", "/"))
    _audio_input(name)
    if not file.size or file.size > MAX_SOURCE_BYTES:
        raise ValueError("音频文件为空或超过 256 MiB。")
    path = _new_file(pid, "audio", name.suffix.lower())
    try:
        with path.open("wb") as out:
            while chunk := file.file.read(1024**2):
                if out.tell() + len(chunk) > MAX_SOURCE_BYTES:
                    raise ValueError("音频文件超过 256 MiB。")
                out.write(chunk)
        meta = inspect_audio(path)
        label = name.stem.strip()[:120] or "音频"
        item = _register(pid, path, meta, label, _actor(request), "导入音频 · " + label,
                         f"{meta['duration']:.3f} 秒 · {path.suffix[1:].upper()}")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return _source(item)


@router.get("")
def read(pid: str):
    s.project(pid)
    rows = s.all_rows("select rev,value from docs where project=? and key='mix'", pid)
    if not rows:
        return {"rev": 0, "value": None}
    return {"rev": rows[0]["rev"], "value": json.loads(rows[0]["value"])}


def _resolve(pid, mix):
    video = s.asset(mix.video, pid)
    if video["kind"] != "video":
        raise ValueError("请先选择当前项目中的视频。")
    assets = {mix.video: video}
    for track in mix.tracks:
        if track.asset not in assets:
            assets[track.asset] = s.asset(track.asset, pid)
        if assets[track.asset]["kind"] != "audio":
            raise ValueError("混音轨道只能使用本项目导入的音频。")
    mix.check_times({k: a["duration"] for k, a in assets.items()})
    return assets


def _conflict():
    raise HTTPException(409, "混音版本冲突，请重新读取当前方案。")


@router.post("")
def save(pid: str, data: Save, request: Request):
    s.project(pid)
    assets = _resolve(pid, data.value)
    raw = s.js(data.value.model_dump())
    with s.db() as db:
        db.execute("begin immediate")
        old = db.execute("select value,rev from docs where project=? and key='mix'", (pid,)).fetchone()
        if data.rev != (old["rev"] if old else 0):
            _conflict()
        if old and old["value"] == raw:
            return {"rev": data.rev}
        rev = data.rev + 1
        db.execute("insert or replace into docs(project,key,value,rev) values(?,'mix',?,?)", (pid, raw, rev))
        logbook.emit(pid, _actor(request), "剪辑", "保存混音方案", f"{len(data.value.tracks)} 条独立音轨",
                     inputs=list(assets), params={"文档": "mix", "版本": str(rev)}, connection=db)
    return {"rev": rev}


def _samples(seconds):
    return round(seconds * _RATE)


def _bounce(mix, assets, dest):
    video = media._local(Path(assets[mix.video]["path"]))
    info = media._probe(video)
    durations = {mix.video: info.duration}
    paths = {}
    for aid, row in assets.items():
        if aid != mix.video:
            path = paths[aid] = media._local(Path(row["path"]))
            durations[aid] = inspect_audio(path)["duration"]
    mix.check_times(durations)
    length = _samples(info.duration)
    args = [*media._FFMPEG, "-filter_complex_threads", "2", *media._INPUT, "-threads", "2", "-i", str(video)]
    stereo = "aformat=sample_fmts=fltp:channel_layouts=stereo"

    def silence(samples):
        return f"anullsrc=r={_RATE}:cl=stereo,atrim=end_sample={samples},{stereo}"

    # A finite silent clock keeps the exact picture length, even for silent
    # sources, muted tracks or a short soundtrack. Never use -shortest.
    graph = [silence(length) + "[clock]"]
    pads = ["[clock]"]
    if info.audio and not mix.muted:
        graph.append(f"[0:a:0]aresample={_RATE}:async=1:first_pts=0,{stereo},"
                     f"atrim=end_sample={length},volume={mix.original_db:.6f}dB[original]")
        pads.append("[original]")
    active = [t for t in mix.tracks if not t.muted]
    for i, track in enumerate(active, 1):
        path = paths[track.asset]
        offset = _samples(track.offset)
        count = min(length - offset, _samples(min(track.end, durations[track.asset]) - track.start))
        fade_in = min(count, _samples(track.fade_in))
        fade_out = min(count - fade_in, _samples(track.fade_out))
        args += [*_audio_input(path), "-threads", "1", "-ss", f"{track.start:.9f}",
                 "-t", f"{count/_RATE:.9f}", "-i", str(path)]
        filters = (f"[{i}:a:0]aresample={_RATE},{stereo},atrim=end_sample={count},asetpts=N/SR/TB,"
                   f"volume={track.gain_db:.6f}dB")
        if fade_in:
            filters += f",afade=t=in:ss=0:ns={fade_in}"
        if fade_out:
            filters += f",afade=t=out:ss={count-fade_out}:ns={fade_out}"
        if offset:
            # Stream silence instead of allocating a long adelay buffer per track.
            graph += [filters + f"[clip{i}]", silence(offset) + f"[lead{i}]",
                      f"[lead{i}][clip{i}]concat=n=2:v=0:a=1[track{i}]"]
        else:
            graph.append(filters + f"[track{i}]")
        pads.append(f"[track{i}]")
    graph.append("".join(pads) + f"amix=inputs={len(pads)}:duration=first:normalize=0:dropout_transition=0,"
                 f"alimiter=limit=0.95:level=0:latency=1,atrim=end_sample={length},asetpts=N/SR/TB[mixed]")
    args += ["-filter_complex", ";".join(graph), "-map", "0:V:0", "-map", "[mixed]",
             "-map_metadata", "-1", "-map_chapters", "-1", "-c:a", "aac", "-b:a", "192k", "-ar", str(_RATE)]
    with media._output(dest, video, *paths.values()) as tmp:
        finish = ["-movflags", "+faststart", "-f", "mp4", str(tmp)]
        try:
            media._run([*args, "-c:v", "copy", *finish], "画面流无法直接封装。", 3600)
            method = "复制视频流"
        except ValueError:
            media._run([*args, "-c:v", "libx264", "-threads", "3", "-crf", "17", "-preset", "medium",
                        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p",
                        "-fps_mode", "passthrough", *finish], "混音失败，请检查音视频素材和 FFmpeg。", 3600)
            method = "H.264 转码"
        output = media._probe(tmp)
        if not output.audio or abs(output.duration - info.duration) > max(0.01, 1 / float(info.rate)):
            raise ValueError("混音输出的音轨或时长不符，未写入素材库。")
    return method


@router.post("/render")
def render(pid: str, data: Render, request: Request):
    name = data.name.strip()
    if not name:
        raise ValueError("请填写混音成片名称。")
    with _LOCK:
        if pid in _BUSY:
            raise HTTPException(409, "本项目已有混音正在导出。")
        _BUSY.add(pid)
    try:
        doc = read(pid)
        if doc["rev"] != data.rev:
            _conflict()
        mix = Mix.model_validate(doc["value"])
        assets = _resolve(pid, mix)
        title, actor = "混音 · " + name, _actor(request)
        params = {"文档": "mix", "版本": str(data.rev), "音轨": str(len(mix.tracks)),
                  "原声": "静音" if mix.muted else f"{mix.original_db:g} dB"}
        logbook.emit(pid, actor, "剪辑", title, "本机 FFmpeg 混音中", inputs=list(assets), params=params, status="进行中")
        target = None
        try:
            target = _new_file(pid, "exports", ".mp4")
            method = _bounce(mix, assets, target)
            item = _register(pid, target, media.inspect_file(target), name, actor, title,
                             f"{method} · AAC 48 kHz 双声道", list(assets), params)
        except Exception:
            if target is not None:
                target.unlink(missing_ok=True)
            logbook.emit(pid, actor, "剪辑", title, "混音失败，原素材未变更。", inputs=list(assets),
                         params=params, status="失败")
            raise
        return s.public(item)
    finally:
        with _LOCK:
            _BUSY.discard(pid)
