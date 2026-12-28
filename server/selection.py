"""Rank local takes per shot. Only an explicit, versioned append edits a cut."""
from collections import Counter
import json
from pathlib import Path
from statistics import fmean
import threading
import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import batches, logbook, media, quality, store as s, vision


router = APIRouter(prefix="/api/p/{pid}/selections")
_LOCK = threading.Lock()
_BUSY = set()
_TIME_BUDGET = 240
Identifier = Annotated[str, Field(min_length=1, max_length=256)]
Shot = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f]+$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True)


class Group(_Body):
    shot: Shot
    title: str = Field(default="", max_length=200)
    assets: list[Identifier] = Field(default_factory=list, max_length=12)
    seconds: float | None = Field(default=None, ge=0.1, le=180)
    intent: Literal["auto", "motion", "still"] = "auto"
    reference: str = Field(default="", max_length=256)


class Selection(_Body):
    groups: list[Group] = Field(default_factory=list, max_length=32)
    batches: list[Identifier] = Field(default_factory=list, max_length=12)
    engine: Literal["auto", "baseline", "dinov2"] = "auto"


class Choices(_Body):
    rev: int = Field(ge=1)
    choices: dict[Shot, Identifier] = Field(min_length=1, max_length=32)


class Append(_Body):
    rev: int = Field(ge=0)
    selection_rev: int | None = Field(default=None, ge=1)
    choices: dict[Shot, Identifier] = Field(default_factory=dict, max_length=32)


def init():
    with s.db() as db:
        db.executescript("""
            create table if not exists selections(
                id text primary key, project text not null, created real not null,
                report text not null, stamps text not null
            );
            create index if not exists selections_project on selections(project, created desc);
        """)


def _actor(request):
    return "Codex" if request.headers.get("x-operator") == "codex" else "手动"


def _groups(pid, body):
    groups = {g.shot: g.model_copy(deep=True) for g in body.groups}
    if len(groups) != len(body.groups) or len(set(body.batches)) != len(body.batches):
        raise ValueError("手动镜头编号或批次重复，请合并后重试。")
    items = []
    for bid in body.batches:
        batch = batches.detail(pid, bid)
        if batch["status"] != "completed":
            raise ValueError("只能汇集本项目中全部完成的批次。")
        items.extend(batch["items"])
    for item in sorted(items, key=lambda x: x["number"]):
        if not item["results"]:
            raise ValueError("已完成批次缺少结果，请检查任务记录。")
        shot = item["shot"].strip()
        if shot not in groups:
            groups[shot] = Group(shot=shot)
        group = groups[shot]
        group.title = group.title or item["title"].strip()[:200]
        group.seconds = group.seconds or item["duration"] or None
        group.assets.extend(item["results"])
    if not 1 <= len(groups) <= 32:
        raise ValueError("请选择 1 到 32 个镜头，或指定已完成的批次。")
    for group in groups.values():
        group.assets = list(dict.fromkeys(group.assets))
        if not 1 <= len(group.assets) <= 12:
            raise ValueError("每个镜头需要 1 到 12 条不同候选。")
    if sum(len(g.assets) for g in groups.values()) > 48:
        raise ValueError("一次最多评估 48 条候选，请分批选片。")
    return list(groups.values())


def _source(pid, aid):
    row = s.asset(aid, pid)
    path = media._local(Path(row["path"]).resolve())
    return row["kind"], path, list(quality._stamp(path))


def _verify(pid, stamps, ids):
    for aid in set(ids):
        try:
            stamp = _source(pid, aid)[2]
        except (ValueError, OSError):
            stamp = None
        if stamp != stamps[aid]:
            raise HTTPException(409, "素材已更换或不可用，请检查文件并重新选片。")


def _check_time(deadline):
    if time.monotonic() >= deadline:
        raise ValueError("选片分析用时过长，请减少候选或分批检查。")


def _inspect(pid, groups, deadline):
    sources = {}
    for group in groups:
        for aid in group.assets + ([group.reference] if group.reference else []):
            if aid not in sources:
                sources[aid] = _source(pid, aid)
        kinds = {sources[aid][0] for aid in group.assets}
        if kinds not in ({"image"}, {"video"}):
            raise ValueError("同一镜头的候选须全部是视频或全部是图片。")
        if group.reference and sources[group.reference][0] != "image":
            raise ValueError("选片参考必须是当前项目的图片。")
    occurrences = Counter(aid for group in groups for aid in group.assets)
    total = 0
    videos = {}
    for aid, (kind, path, _) in sources.items():
        if kind == "video":
            _check_time(deadline)
            seconds = media._probe(path).duration
            total += seconds * occurrences[aid]
            if seconds > 180 or total > 600:
                raise ValueError("单条视频最长 180 秒，一次选片视频合计最长 600 秒。")
            videos[aid] = path
    checks = {}
    for aid, path in videos.items():
        _check_time(deadline)
        checks[aid] = quality._scan(path, quality.QualityRequest(asset=aid))
    return checks, {aid: stamp for aid, (_, _, stamp) in sources.items()}


def _candidate(group, item, check):
    frames = item["frames"]
    if not frames:
        raise ValueError("没有解码出可评估的画面，请检查素材。")
    sharp = round(fmean(f["sharpness"] for f in frames), 2)
    exposure = round(fmean(f["exposure"] for f in frames), 2)
    metrics = dict(sharpness=sharp, exposure=exposure, similarity=item["score"],
                   quality=None, motion=None, duration=None)
    signals = {"frames": len(frames)}
    reasons = [f"{len(frames)} 帧均值 · 锐度 {sharp:.1f} · 曝光 {exposure:.1f}"]
    warnings = []
    terms = [(18, sharp), (16, exposure)]
    if sharp < 25:
        warnings.append("边缘细节少，检查虚焦或平坦背景")
    if exposure < 40:
        warnings.append("曝光偏离常规范围，检查暗部与高光")
    if item["score"] is not None:
        terms.append((36, item["score"]))
        reasons.append(f"参考图相似度 {item['score']:.1f}")
        signals.update(minimum_similarity=item["minimum"], worst_at=item["worstAt"])
        if item["minimum"] < 60:
            where = f"在 {item['worstAt']:.2f} 秒" if check else ""
            warnings.append(f"{where}与参考图相似度仅 {item['minimum']:.1f}，请复核")
    seconds = 0
    if check:
        seconds = check["duration"]
        summary = check["summary"]
        black = summary["black"]["seconds"]
        freeze = summary["freeze"]["seconds"]
        motion = item["motion"]
        signals.update(audio=check["audio"], **{k + "_seconds": v["seconds"] for k, v in summary.items()})
        freeze_weight = {"motion": 60, "auto": 20, "still": 0}[group.intent]
        technical = 100 - (100 * black + freeze_weight * freeze) / seconds
        if summary["clipping"]["count"]:
            technical -= 8
            warnings.append("音频有削波风险，请试听")
        if black:
            warnings.append(f"检测到黑场 {black:.2f} 秒")
        if freeze and group.intent != "still":
            warnings.append(f"检测到冻结 {freeze:.2f} 秒")
        if summary["silence"]["count"]:
            warnings.append(f"音轨静音 {summary['silence']['seconds']:.2f} 秒")
        if len(frames) < 2:
            warnings.append("采样不足两帧，无法判断运动")
        metrics.update(quality=round(max(0, technical), 2), motion=motion)
        terms.append((38, metrics["quality"]))
        reasons.append(f"实测 {seconds:.2f} 秒 · 技术质量 {metrics['quality']:.1f} · 帧差 {motion:.2f}%")
        if group.intent != "auto" and len(frames) >= 2:
            movement = min(100, motion * 100 / 6)
            fit = movement if group.intent == "motion" else 100 - movement
            terms.append((26, fit))
            reasons.append(("动态" if group.intent == "motion" else "静帧") + f"适配 {fit:.1f}")
        if group.seconds:
            metrics["duration"] = round(100 * min(seconds, group.seconds) / max(seconds, group.seconds), 2)
            terms.append((12, metrics["duration"]))
            if seconds < group.seconds - 0.001:
                warnings.append(f"比目标短 {group.seconds - seconds:.2f} 秒，追加不补帧")
            elif seconds > group.seconds + 0.001:
                reasons.append(f"追加前 {group.seconds:g} 秒")
    score = sum(w * value for w, value in terms) / sum(w for w, _ in terms)
    if check and black >= 0.95 * seconds:
        score = min(score, 25)
    return dict(asset=item["asset"], score=round(score, 2), duration=seconds, metrics=metrics,
                signals=signals, reasons=reasons, warnings=warnings)


def _rank(pid, group, checks, engine):
    result = vision.analyze(pid, group.reference or None, group.assets, samples=6, engine=engine)
    items = {item["asset"]: item for item in result["items"]}
    candidates = [_candidate(group, items[aid], checks.get(aid)) for aid in group.assets]
    candidates.sort(key=lambda x: -x["score"])
    top = candidates[0]
    gap = round(top["score"] - candidates[1]["score"], 2) if len(candidates) > 1 else None
    confidence = "medium"
    if gap is None or gap < 4 or top["score"] < 50:
        confidence = "low"
    elif gap >= 12 and top["score"] >= 75 and not top["warnings"]:
        confidence = "high"
    video = top["asset"] in checks
    return dict(shot=group.shot, title=group.title or group.shot, kind="video" if video else "image",
                seconds=group.seconds if video else None, intent=group.intent if video else "auto",
                reference=group.reference, engine=result["engine"], recommended=top["asset"],
                confidence=confidence, gap=gap, candidates=candidates)


def _cut(db, pid):
    row = db.execute("select rev,value from docs where project=? and key='cut'", (pid,)).fetchone()
    return (row["rev"], json.loads(row["value"])) if row else (0, [])


@router.post("")
def create(pid: str, body: Selection, request: Request):
    s.project(pid)
    groups = _groups(pid, body)
    with _LOCK:
        if pid in _BUSY or len(_BUSY) >= 2:
            raise HTTPException(429, "本机正在选片，请稍后再试。")
        _BUSY.add(pid)
    try:
        with s.db() as db:
            cut_rev, _ = _cut(db, pid)
        deadline = time.monotonic() + _TIME_BUDGET
        checks, stamps = _inspect(pid, groups, deadline)
        ranked = []
        for group in groups:
            _check_time(deadline)
            ranked.append(_rank(pid, group, checks, body.engine))
        _check_time(deadline)
        sid = s.uid()
        actor = _actor(request)
        report = dict(id=sid, created=time.time(), actor=actor, cut_rev=cut_rev, rev=1, version=1,
                      batches=body.batches, groups=ranked, applied=None,
                      choices={g["shot"]: g["recommended"] for g in ranked})
        with s.db() as db:
            db.execute("begin immediate")
            _verify(pid, stamps, stamps)
            db.execute("insert into selections values(?,?,?,?,?)",
                       (sid, pid, report["created"], s.js(report), s.js(stamps)))
            logbook.emit(pid, actor, "审片", "生成选片报告", f"评估 {len(groups)} 个镜头，等待复核",
                         inputs=stamps, params={"选片报告": sid}, connection=db)
        return report
    finally:
        with _LOCK:
            _BUSY.discard(pid)


def _find(db, pid, sid):
    row = db.execute("select report,stamps from selections where project=? and id=?", (pid, sid)).fetchone()
    if not row:
        raise ValueError("本项目找不到这份选片报告。")
    return json.loads(row["report"]), json.loads(row["stamps"])


@router.get("")
def recent(pid: str):
    s.project(pid)
    rows = s.all_rows("select report from selections where project=? order by created desc, rowid desc limit 20", pid)
    return {"selections": [json.loads(row["report"]) for row in rows]}


@router.get("/{sid}")
def detail(pid: str, sid: str):
    with s.db() as db:
        return _find(db, pid, sid)[0]


def _merge(report, overrides):
    allowed = {g["shot"]: {c["asset"] for c in g["candidates"]} for g in report["groups"]}
    if any(shot not in allowed or aid not in allowed[shot] for shot, aid in overrides.items()):
        raise ValueError("改选必须使用该镜头报告中的候选。")
    return report["choices"] | overrides


def _save(db, pid, report, choices):
    report.update(rev=report["rev"] + 1, choices=choices)
    db.execute("update selections set report=? where project=? and id=?", (s.js(report), pid, report["id"]))


@router.post("/{sid}/choices")
def choose(pid: str, sid: str, body: Choices, request: Request):
    with s.db() as db:
        db.execute("begin immediate")
        report, stamps = _find(db, pid, sid)
        if report["applied"] or body.rev != report["rev"]:
            raise HTTPException(409, "报告已追加或改选版本已变化，请重新载入。")
        choices = _merge(report, body.choices)
        if choices != report["choices"]:
            _verify(pid, stamps, choices.values())
            _save(db, pid, report, choices)
            logbook.emit(pid, _actor(request), "审片", "保存选片复核", inputs=choices.values(),
                         params={"选片报告": sid, "报告版本": str(report["rev"])}, connection=db)
        return report


@router.post("/{sid}/append")
def append(pid: str, sid: str, body: Append, request: Request):
    with s.db() as db:
        db.execute("begin immediate")
        report, stamps = _find(db, pid, sid)
        choices = _merge(report, body.choices)
        if report["applied"]:
            if choices != report["choices"]:
                raise HTTPException(409, "此报告已追加到剪辑，不能再次改选。")
            return dict(report["applied"], replayed=True)
        if body.selection_rev is not None and body.selection_rev != report["rev"]:
            raise HTTPException(409, "选片结果已变化，请重新复核后追加。")
        if body.selection_rev is None and report["rev"] > 1 and choices != report["choices"]:
            raise HTTPException(409, "已有人工改选，请提供最新报告版本后再修改。")
        rev, existing = _cut(db, pid)
        if rev != body.rev:
            raise HTTPException(409, "剪辑已更新，请核对最新序列后再追加。")
        clips = []
        for group in report["groups"]:
            if group["kind"] == "video":
                aid = choices[group["shot"]]
                candidate = next(c for c in group["candidates"] if c["asset"] == aid)
                duration = candidate["duration"]
                clips.append(dict(asset=aid, start=0, end=min(duration, group["seconds"] or duration)))
        if not clips:
            raise ValueError("图片可保存复核结果，追加剪辑需要视频镜头。")
        if len(existing) + len(clips) > 32:
            raise ValueError("追加后将超过 32 个片段，请先调整现有剪辑。")
        _verify(pid, stamps, choices.values())
        db.execute("""insert into docs(project,key,value,rev) values(?,'cut',?,?)
                      on conflict(project,key) do update set value=excluded.value,rev=excluded.rev""",
                   (pid, s.js(existing + clips), rev + 1))
        report["applied"] = dict(rev=rev + 1, added=len(clips), choices=choices)
        _save(db, pid, report, choices)
        logbook.emit(pid, _actor(request), "剪辑", "追加选片结果", f"保留 {len(existing)} 段，追加 {len(clips)} 段",
                     inputs=[clip["asset"] for clip in clips],
                     params={"选片报告": sid, "文档": "cut", "版本": str(rev + 1)}, connection=db)
        return dict(report["applied"], replayed=False)
