"""Local media inspection, previews, frame grabs and timeline export."""

import json
import math
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError


# The same input policy applies at probe time and at every subsequent decode.
# Excluding concat, HLS, DASH, image sequences, etc. prevents a renamed playlist
# from making FFmpeg open other local files. MOV external tracks stay disabled.
_INPUT = ["-protocol_whitelist", "file", "-format_whitelist",
          "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi"]
_FFMPEG = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
           "-abort_on", "empty_output", "-filter_threads", "2"]
_PICTURES = ("PNG", "JPEG", "WEBP", "GIF", "BMP", "AVIF")
_INVALID = "素材无法读取，请检查文件是否完整、格式是否受支持。"


def _local(path: Path) -> Path:
    path = path.absolute()
    if str(path).startswith(("\\\\", "//")) or not path.is_file():
        raise ValueError("请选择存在的本地媒体文件。")
    return path


def _run(args: list[str], error: str, timeout: int = 60) -> bytes:
    try:
        return subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except FileNotFoundError:
        raise ValueError("找不到 FFmpeg，请检查 ffmpeg 和 ffprobe 的安装。") from None
    except subprocess.TimeoutExpired:
        raise ValueError("媒体处理超时，请检查素材或缩短片段。") from None
    except (OSError, subprocess.CalledProcessError):
        raise ValueError(error) from None


@contextmanager
def _output(dest: Path, *sources: Path):
    """Keep incomplete files out of the cache and protect the original media."""
    if dest.exists() and any(dest.samefile(src) for src in sources):
        raise ValueError("输出位置不能覆盖原素材。")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        yield tmp
        if not tmp.stat().st_size:
            raise ValueError("未生成有效的媒体文件。")
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass(frozen=True)
class _Video:
    width: int
    height: int
    duration: float
    rate: Fraction
    audio: bool

    def seek(self, time: float) -> str:
        if not math.isfinite(time) or time < 0:
            raise ValueError("取帧时间无效。")
        # Seek to the beginning of the displayed frame, including at video end.
        frame = math.floor(min(time, self.duration) * float(self.rate) + 1e-6)
        last = max(0, round(self.duration * float(self.rate)) - 1)
        return f"{min(frame, last) / float(self.rate):.6f}"


def _probe(path: Path) -> _Video:
    raw = _run(["ffprobe", "-v", "error", "-of", "json", "-show_entries",
                "stream=codec_type,width,height,avg_frame_rate,r_frame_rate,duration:"
                "stream_disposition=attached_pic:stream_side_data=rotation:format=duration",
                *_INPUT, "-i", str(path)], _INVALID, 20)
    try:
        data = json.loads(raw)
        streams = data["streams"]
        video = next(s for s in streams if s["codec_type"] == "video"
                     and not s.get("disposition", {}).get("attached_pic"))
        width, height = video["width"], video["height"]
        if any(s.get("rotation", 0) % 180 == 90 for s in video.get("side_data_list", [])):
            width, height = height, width
        duration = float(video.get("duration") or data["format"]["duration"])
        rate = next(Fraction(v) for v in (video.get("avg_frame_rate"), video.get("r_frame_rate"))
                    if v and v != "0/0" and 0 < Fraction(v) <= 240)
        if min(width, height) < 1 or not math.isfinite(duration) or duration <= 0:
            raise ValueError
        return _Video(width, height, duration, rate, any(s["codec_type"] == "audio" for s in streams))
    except (StopIteration, KeyError, ValueError, TypeError, ZeroDivisionError):
        raise ValueError(_INVALID) from None


@contextmanager
def _picture(path: Path):
    try:
        im = Image.open(path, formats=_PICTURES)
    except UnidentifiedImageError:
        yield None
        return
    except (OSError, Image.DecompressionBombError, SyntaxError):
        raise ValueError(_INVALID) from None
    with im:
        yield im


def inspect_file(path: Path) -> dict:
    path = _local(path)
    with _picture(path) as im:
        if im is not None:
            width, height = im.size
            if "exif" in im.info and im.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
            return dict(kind="image", width=width, height=height, duration=0.0, fps=0.0)
    video = _probe(path)
    return dict(kind="video", width=video.width, height=video.height,
                duration=video.duration, fps=float(video.rate))


def _still(path: Path, dest: Path, seek: str, filters: str = "", png: bool = False):
    args = [*_FFMPEG, *_INPUT, "-threads", "2", "-ss", seek, "-i", str(path),
            "-map", "0:V:0", "-frames:v", "1"]
    if filters:
        args += ["-vf", filters]
    args += ["-c:v", "png"] if png else ["-c:v", "mjpeg", "-q:v", "2"]
    with _output(dest, path) as tmp:
        _run([*args, "-f", "image2", "-update", "1", str(tmp)], "视频取帧失败，请检查素材。")


def _preview_scale(width: int) -> str:
    # Use the display aspect ratio for anamorphic sources. FFmpeg 6 and 7
    # support setsar as a filter but do not have the scale reset_sar option.
    return f"scale=w={width}:h='max(2,round(ow/dar/2)*2)':flags=lanczos,setsar=1"


def thumbnail(path: Path, dest: Path, time: float = 0.0, width: int = 480) -> None:
    if not isinstance(width, int) or not 1 <= width <= 4096:
        raise ValueError("缩略图宽度无效。")
    path = _local(path)
    with _picture(path) as im:
        if im is not None:
            try:
                im.draft("RGB", (width, width))
                im = ImageOps.exif_transpose(im)
                im.thumbnail((width, 4096), Image.Resampling.LANCZOS)
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", im.size, "#191a1e")
                bg.paste(rgba, mask=rgba.getchannel("A"))
                with _output(dest, path) as tmp:
                    bg.save(tmp, "JPEG", quality=90)
            except OSError:
                raise ValueError("无法生成图片缩略图，请检查素材和保存位置。") from None
            return
    seek = _probe(path).seek(time)
    _still(path, dest, seek, _preview_scale(width))


def capture(path: Path, dest: Path, time: float) -> None:
    path = _local(path)
    _still(path, dest, _probe(path).seek(time), png=True)


def strip(path: Path, dest: Path, count: int = 12) -> None:
    if not isinstance(count, int) or not 1 <= count <= 256:
        raise ValueError("胶片格数无效。")
    path = _local(path)
    video = _probe(path)
    # Decode once. Duplicate the last sample if the stream ends slightly early.
    _still(path, dest, "0", f"fps={count}/{video.duration:.6f}:start_time=0,"
           f"tpad=stop_mode=clone:stop={count},{_preview_scale(240)},"
           f"tile={count}x1")


def concat(clips: list[tuple[Path, float, float]], dest: Path) -> None:
    if not clips:
        raise ValueError("请先添加视频片段。")
    if len(clips) > 32:
        raise ValueError("单次导出最多支持 32 个片段。")
    sources = {}
    for path, start, end in clips:
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError("片段的起止时间无效。")
        if path not in sources:
            sources[path] = _probe(_local(path))
        if start >= sources[path].duration or end > sources[path].duration + 0.001:
            raise ValueError("片段超出视频时长。")

    first = sources[clips[0][0]]
    width, height = first.width + first.width % 2, first.height + first.height % 2
    rate = max(v.rate for v in sources.values())
    audio = any(v.audio for v in sources.values())
    args = [*_FFMPEG, "-filter_complex_threads", "2"]
    graph, pads = [], []
    elapsed, frames = 0.0, 0
    for i, (path, start, end) in enumerate(clips):
        video = sources[path]
        seconds = min(end, video.duration) - start
        # Round cumulative boundaries so small fractions don't accumulate drift.
        elapsed += seconds
        n = max(1, round(elapsed * float(rate)) - frames)
        frames += n
        args += [*_INPUT, "-threads", "2", "-ss", video.seek(start),
                 "-t", f"{max(seconds, 1 / float(video.rate)):.6f}", "-i", str(path.absolute())]
        graph.append(
            f"[{i}:V:0]setpts=PTS-STARTPTS,"
            f"scale=w='max(2,trunc(min({width},{height}*dar)/2)*2)':"
            f"h='max(2,trunc(min({height},{width}/dar)/2)*2)':flags=lanczos,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
            f"tpad=stop_mode=clone:stop={n},fps={rate},trim=end_frame={n}[v{i}]"
        )
        pads.append(f"[v{i}]")
        if audio:
            samples = round(n * 48000 / rate)
            sound = (f"[{i}:a:0]aresample=48000:async=1:first_pts=0,apad=whole_len={samples}"
                     if video.audio else f"anullsrc=r=48000:cl=stereo:d={samples / 48000:.6f}")
            # A cut after the last audio packet can contain only padding, which
            # has no original timestamps. Number samples explicitly in that case.
            graph.append(f"{sound},aformat=sample_fmts=fltp:channel_layouts=stereo,"
                         f"atrim=end_sample={samples},asetpts=N/SR/TB[a{i}]")
            pads.append(f"[a{i}]")
    graph.append("".join(pads) + f"concat=n={len(clips)}:v=1:a={int(audio)}[joined]"
                 + ("[outa]" if audio else ""))
    # concat cannot infer frame duration from a one-frame silent segment.
    graph.append(f"[joined]settb={rate.denominator}/{rate.numerator},setpts=N[outv]")
    args += ["-filter_complex", ";".join(graph), "-map", "[outv]"]
    if audio:
        args += ["-map", "[outa]", "-c:a", "aac", "-b:a", "192k"]
    args += ["-map_metadata", "-1", "-map_chapters", "-1", "-c:v", "libx264",
             "-crf", "17", "-preset", "medium", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", "-f", "mp4"]
    with _output(dest, *sources) as tmp:
        _run([*args, str(tmp)], "视频导出失败，请检查片段和保存位置。", 3600)
