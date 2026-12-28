"""Check storyboard references without opening, decoding or sending any image."""

import json
from pathlib import Path

from fastapi import APIRouter

from . import store

router = APIRouter()
LABELS = {"character": "角色", "location": "场景", "prop": "道具"}


def _shots(board):
    """Keep production order and omit notes, prompts and other unrelated content."""
    graph = board.get("graph") if isinstance(board, dict) else None
    if not isinstance(graph, dict) or not isinstance(graph.get("cards"), list):
        raise ValueError("无法读取分镜画布")
    result, seen = [], set()
    for card in graph["cards"]:
        if not isinstance(card, dict) or card.get("kind") not in ("note", "shot"):
            raise ValueError("无法读取分镜卡片")
        if card["kind"] == "note":
            continue
        sid = card.get("id")
        if not isinstance(sid, str) or not sid or sid in seen:
            raise ValueError("镜头编号缺失或重复")
        seen.add(sid)
        shot = dict(id=sid, order=len(result) + 1, references=[])
        for key in ("title", "scene", "first", "last"):
            value = card.get(key)
            if value is not None and not isinstance(value, str):
                raise ValueError("无法读取镜头信息")
            shot[key] = value or ""
        refs = card.get("references")
        if refs is not None and not isinstance(refs, list):
            raise ValueError("无法读取镜头参考图")
        for ref in refs or []:
            if (not isinstance(ref, dict) or not isinstance(ref.get("kind"), str)
                    or ref["kind"] not in LABELS or not isinstance(ref.get("assetId"), str)
                    or not ref["assetId"]):
                raise ValueError("无法读取镜头参考图")
            shot["references"].append(dict(kind=ref["kind"], assetId=ref["assetId"]))
        result.append(shot)
    return result


def _analyze(shots, available, rev):
    issues, unavailable = [], set()
    groups = [{(r["kind"], r["assetId"]) for r in shot["references"]} for shot in shots]

    def issue(shot, code, message, *related, **fields):
        issues.append(dict(code=code, shotId=shot["id"], order=shot["order"], message=message,
                           relatedIds=[s["id"] for s in related], **fields))

    for i, shot in enumerate(shots):
        for kind, aid in sorted(groups[i]):
            if aid not in available:
                unavailable.add(aid)
                issue(shot, "missing_reference", LABELS[kind] + "图不可用", kind=kind, assetId=aid)
        for frame, label in (("first", "首帧"), ("last", "尾帧")):
            aid = shot[frame]
            if aid and aid not in available:
                unavailable.add(aid)
                issue(shot, "missing_frame", label + "图不可用", frame=frame, assetId=aid)
        scene = shot["scene"].strip()
        if not i or shots[i - 1]["scene"].strip() != scene:
            continue
        previous = shots[i - 1]
        left, right = previous["last"], shot["first"]
        if left in available and right in available and left != right:
            issue(shot, "frame_mismatch", "首帧与上镜尾帧用图不同", previous, frame="first")
        elif left in available and not right:
            issue(shot, "frame_gap", "上镜有尾帧，本镜未设首帧", previous, frame="first")
        elif right in available and not left:
            issue(previous, "frame_gap", "下镜有首帧，本镜未设尾帧", shot, frame="last")
        if scene and i + 1 < len(shots) and shots[i + 1]["scene"].strip() == scene:
            for kind, aid in sorted((groups[i - 1] & groups[i + 1]) - groups[i]):
                if aid in available:
                    issue(shot, "reference_gap", "缺少前后镜共用的" + LABELS[kind] + "图",
                          previous, shots[i + 1], kind=kind, assetId=aid)
    issues.sort(key=lambda item: item["order"])
    return dict(rev=rev, shots=shots, issues=issues, unavailable=sorted(unavailable))


def _local_file(value, root):
    if not value:
        return False
    try:
        path = Path(value)
        if not path.is_relative_to(root):
            return False
        resolved = path.resolve(strict=True)
        return resolved.is_relative_to(root) and resolved.is_file()
    except (OSError, ValueError, RuntimeError):
        return False


@router.get("/api/p/{pid}/continuity")
def continuity(pid: str):
    store.project(pid)
    with store.db() as db:
        db.execute("begin")
        row = db.execute("select rev,value from docs where project=? and key='board'", (pid,)).fetchone()
        if row is None:
            return _analyze([], set(), 0)
        try:
            board = json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            raise ValueError("无法读取分镜画布") from None
        shots = _shots(board)
        wanted = {r["assetId"] for shot in shots for r in shot["references"]}
        wanted.update(shot[k] for shot in shots for k in ("first", "last") if shot[k])
        paths = {}
        if wanted:
            rows = db.execute("select id,path from assets where project=? and kind='image'", (pid,))
            paths = {a["id"]: a["path"] for a in rows if a["id"] in wanted}
    root = store.DATA.resolve()
    available = {aid for aid, path in paths.items() if _local_file(path, root)}
    return _analyze(shots, available, row["rev"])
