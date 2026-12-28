"""Portable project snapshots. Never deserialize jobs or use member names as paths."""

import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import zipfile

from . import logbook, media, mixing, store as s


MAX_ARCHIVE_BYTES = 8 * 1024**3
_MAX_ASSETS = 4096
_MAX_JSON = 16 * 1024**2
_MAX_IMAGE = 64 * 1024**2
_CHUNK = 1024**2
_IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"}
_VIDEOS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
_AUDIO = set(mixing.AUDIO_FORMATS)
_INVALID = "归档结构、素材关联或文件校验有误，请重新导出。"
_LIMIT = "项目归档超过容量或条目上限。"
_PARAMS = {"模型", "画幅", "清晰度", "时长", "种子", "帧率", "分辨率", "时间", "用途", "音轨", "原声",
           "分类", "文档", "版本", "定位秒", "时间码", "镜头", "风格", "步骤", "参考图"}
# Free text is never interpreted as a path. Drop a suspicious line in full, since
# paths, headers and signed requests can contain spaces and quoted arguments.
_PRIVATE = re.compile(
    r"(?i)(?:[a-z][a-z0-9+.-]{0,24}(?:://|%3a%2f%2f)|data:[\w.+-]+/|[a-z]:[\\/]|\\\\|"
    r"\.\.[\\/]|(?:^|[\s(=:：'\"（])/\S|/(?:home|users|root|tmp|mnt|var|opt|etc|srv|data)/|"
    r"(?:^|\s)~[\\/]|(?:sk-|ghp_|github_pat_)[a-z0-9_-]{4,}|bearer\s|"
    r"(?:api[_ -]?key|access[_ -]?key|authorization|"
    r"token|secret|signature|password|cookie|密钥|密码|令牌|task[_ -]?id|job[_ -]?id)"
    r"""[\s"']*[:=：]|-----BEGIN (?:[A-Z]+ ){0,3}PRIVATE KEY|[a-z0-9_+=-]{48,})"""
)


class _ArchiveError(ValueError):
    """Messages that are safe to return without exposing input values or paths."""


def _require(valid, message=_INVALID):
    if not valid:
        raise _ArchiveError(message)


def _text(value):
    _require(isinstance(value, str) and "\0" not in value)
    if not _PRIVATE.search(value):
        return value
    return "\n".join("[已隐藏]" if _PRIVATE.search(line) else line for line in value.splitlines())


def _number(value, minimum=0):
    _require(type(value) in (int, float) and math.isfinite(value) and minimum <= value <= 10**15)
    return value


def _rows(items):
    _require(isinstance(items, list) and len(items) <= 100_000 and all(isinstance(i, dict) for i in items))
    return items


def _identifier(value):
    _require(re.fullmatch(r"[\w>-]{1,256}", _text(value)) is not None)
    return value


def _object(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


class _References:
    """Translate original IDs to archive-local aliases, then aliases to fresh IDs."""

    def __init__(self, ids, kinds, durations):
        self.ids = ids
        self.kinds = kinds
        self.durations = durations

    def asset(self, key, kind=None):
        _require(key in self.ids and (not kind or self.kinds[key] == kind),
                 "项目中的素材引用缺失或类型不匹配。")
        return self.ids[key]

    def document(self, key):
        if key in ("board", "cut", "mix"):
            return key, ()
        _require(key.startswith("review-") and len(key) <= 200)
        pair = key[7:]
        # A generated asset ID itself can contain '-' (e.g. <request>-0).
        choices = [(pair,)] if pair in self.ids else []
        choices.extend((pair[:i], pair[i + 1:]) for i, char in enumerate(pair)
                       if char == "-" and pair[:i] in self.ids and pair[i + 1:] in self.ids)
        _require(len(choices) == 1 and len(set(choices[0])) == len(choices[0]))
        mapped = tuple(sorted(self.asset(i, "video") for i in choices[0]))
        return "review-" + "-".join(mapped), mapped

    def board(self, value):
        graph = value["graph"]
        cards, links, ids = [], [], set()
        for item in _rows(graph["cards"]):
            key = _identifier(item["id"])
            _require(key not in ids and item["kind"] in ("shot", "note"))
            ids.add(key)
            card = dict(id=key, kind=item["kind"], title=_text(item["title"]), text=_text(item["text"]),
                        seconds=_number(item["seconds"]),
                        position={k: _number(item["position"][k], -10**15) for k in ("x", "y")})
            for field in ("scene", "dialogue"):
                if field in item:
                    card[field] = _text(item[field])
            for role in ("first", "last"):
                if item.get(role):
                    card[role] = self.asset(item[role], "image")
            if "references" in item:
                refs = []
                for ref in _rows(item["references"]):
                    _require(ref["kind"] in ("character", "location", "prop"))
                    refs.append(dict(kind=ref["kind"], assetId=self.asset(ref["assetId"], "image")))
                card["references"] = refs
            cards.append(card)
        # Active selection can be a card or an edge (source UUID + ">" + target UUID).
        # Edge endpoints must still resolve to cards, never to another edge.
        edge_ids = set()
        for link in _rows(graph["links"]):
            _require(link["source"] in ids and link["target"] in ids)
            edge = _identifier(link["id"])
            _require(edge not in ids and edge not in edge_ids)
            edge_ids.add(edge)
            links.append(dict(id=edge, source=link["source"], target=link["target"]))
        board = dict(graph=dict(cards=cards, links=links), active=value.get("active", ""))
        _require(board["active"] == "" or board["active"] in ids or board["active"] in edge_ids)
        if "viewport" in value:
            viewport = value["viewport"]
            board["viewport"] = {k: _number(viewport[k], -10**15) for k in ("x", "y", "zoom")}
            _require(viewport["zoom"] > 0)
        return board

    def documents(self, docs):
        result = {}
        for key, doc in docs.items():
            new_key, review_ids = self.document(key)
            _require(new_key not in result and type(doc["rev"]) is int and 1 <= doc["rev"] <= 10**12)
            value = doc["value"]
            if key == "board":
                content = self.board(value)
            elif key == "mix":
                mix = mixing.Mix.model_validate(value)
                mix.check_times(self.durations)
                content = mix.model_dump()
                content["video"] = self.asset(mix.video, "video")
                for track in content["tracks"]:
                    _identifier(track["id"])
                    track["label"] = _text(track["label"])[:80]
                    track["asset"] = self.asset(track["asset"], "audio")
            elif key == "cut":
                content = []
                for clip in _rows(value):
                    _require(_number(clip["start"]) < _number(clip["end"]))
                    content.append(dict(asset=self.asset(clip["asset"], "video"),
                                        start=clip["start"], end=clip["end"]))
            else:
                content = []
                for item in _rows(value):
                    note = dict(id=_identifier(item["id"]), time=_number(item["time"]), text=_text(item["text"]))
                    if "status" in item:
                        _require(item["status"] in ("open", "resolved"))
                        note["status"] = item["status"]
                    if "shot" in item:
                        note["shot"] = _text(item["shot"])
                    if "asset" in item:
                        # An explicit empty selection is the browser's "A + B" option.
                        selected = item["asset"]
                        note["asset"] = "" if selected == "" else self.asset(selected, "video")
                        _require(note["asset"] == "" or note["asset"] in review_ids)
                    content.append(note)
            result[new_key] = dict(rev=doc["rev"], value=content)
        return result

    def event(self, item, job=""):
        # There are also textual references in cut snapshots and per-clip summaries.
        def snapshot(value):
            text = re.sub(r"[A-Za-z0-9_-]+", lambda m: self.ids.get(m[0], m[0]), _text(value))
            if job:
                text = text.replace(job, "[已隐藏]")
            return text

        params = {}
        for name, value in item["params"].items():
            if name in _PARAMS or re.fullmatch(r"片段 \d{1,3}", name):
                if name == "文档":
                    if value in ("board", "cut", "mix") or value.startswith("review-"):
                        params[name] = self.document(value)[0]
                else:
                    params[name] = snapshot(value)
        _require(item["stage"] in logbook.STAGES)
        _require(isinstance(item["inputs"], list) and isinstance(item["outputs"], list))
        return dict(actor=_text(item["actor"]), stage=item["stage"], title=snapshot(item["title"]),
                    note=snapshot(item["note"]), text=snapshot(item["text"]), params=params,
                    inputs=[self.asset(i) for i in item["inputs"]], outputs=[self.asset(i) for i in item["outputs"]],
                    status=_text(item["status"]), when=_number(item["when"]))


def _prompt(row):
    return dict(title=_text(row["title"]), text=_text(row["text"]),
                category=_text(row["category"]), updated=_number(row["updated"]))


def _metadata(row):
    _require(type(row["rank"]) is int and abs(row["rank"]) <= 10**12)
    return dict(name=_text(row["name"]), category=_text(row["category"]), source=_text(row["source"]),
                created=_number(row["created"]), focus=_number(row["focus"]), rank=row["rank"])


def _snapshot(pid):
    # One SQLite read snapshot even if new events arrive during media transfer.
    with s.db() as db:
        db.execute("begin")
        project = db.execute("select name from projects where id=?", (pid,)).fetchone()
        _require(project is not None, "找不到项目。")
        assets = db.execute("select * from assets where project=? order by rank,created,id limit ?",
                            (pid, _MAX_ASSETS + 1)).fetchall()
        _require(len(assets) <= _MAX_ASSETS, _LIMIT)
        ids = {a["id"]: f"m{i:06d}" for i, a in enumerate(assets)}
        refs = _References(ids, {a["id"]: a["kind"] for a in assets}, {a["id"]: a["duration"] for a in assets})
        prompts = [_prompt(p) for p in db.execute("select * from prompts where project=?", (pid,))]
        docs = {r["key"]: dict(value=json.loads(r["value"]), rev=r["rev"])
                for r in db.execute("select * from docs where project=?", (pid,))}
        events = []
        for row in db.execute("select * from events where project=? order by seq", (pid,)):
            details = json.loads(row["details"])
            events.append(refs.event(dict(details, actor=row["actor"], stage=row["stage"], title=row["title"],
                                          note=row["note"], when=row["created"]), job=details.get("job")))
    return assets, dict(format="jingchang-project", version=1, name=_text(project["name"]),
                        prompts=prompts, documents=refs.documents(docs), events=events, assets=[])


def _original(row, pid):
    _require(not row["path"].startswith(("\\\\", "//")))
    path = Path(s.asset(row["id"], pid)["path"]).resolve(strict=True)
    _require(path == Path(row["path"]) and path.is_relative_to(s.DATA))
    parts = path.relative_to(s.DATA).parts
    _require(len(parts) >= 3)
    if parts[0] == "tasks":
        _require(s.all_rows("select 1 from jobs where project=? and id=?", pid, parts[1]))
    else:
        _require(parts[:2] == ("projects", pid), "素材不在当前项目目录内。")
    _require(path.suffix.lower() in {"image": _IMAGES, "video": _VIDEOS, "audio": _AUDIO}[row["kind"]])
    return path


def _inspect(file, size):
    if file.suffix.lower() in _AUDIO:
        return mixing.inspect_audio(file)
    image = file.suffix.lower() in _IMAGES
    _require(not image or size <= _MAX_IMAGE, _LIMIT)
    meta = media.inspect_file(file)
    _require(meta["kind"] == ("image" if image else "video"))
    _require(meta["width"] * meta["height"] <= 90_000_000, _LIMIT)
    return meta


def _copy(src, dest, size):
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        block = src.read(min(remaining, _CHUNK))
        _require(block)
        remaining -= len(block)
        digest.update(block)
        dest.write(block)
    _require(not src.read(1))
    return digest.hexdigest()


def create(pid: str) -> Path:
    """Return a temporary ZIP. The response owner must unlink it after sending."""
    result = None
    try:
        assets, manifest = _snapshot(pid)
        with tempfile.NamedTemporaryFile(dir=s.DATA, suffix=".zip", delete=False) as tmp:
            result = Path(tmp.name)
        with zipfile.ZipFile(result, "w", zipfile.ZIP_STORED) as out:
            total = 0
            for i, row in enumerate(assets):
                path = _original(row, pid)
                size = path.stat().st_size
                total += size
                _require(0 < size and total <= MAX_ARCHIVE_BYTES, _LIMIT)
                _inspect(path, size)
                alias, ext = f"m{i:06d}", path.suffix.lower()
                info = zipfile.ZipInfo("media/" + alias + ext)
                info.file_size = size
                with path.open("rb") as src, out.open(info, "w") as dest:
                    digest = _copy(src, dest, size)
                manifest["assets"].append(dict(_metadata(row), id=alias, ext=ext, size=size, sha256=digest))
            raw = s.js(manifest).encode("utf-8")
            _require(len(raw) <= _MAX_JSON, _LIMIT)
            out.writestr("manifest.json", raw)
            out.writestr("manifest.sha256", hashlib.sha256(raw).hexdigest())
        _require(result.stat().st_size <= MAX_ARCHIVE_BYTES, _LIMIT)
        return result
    except Exception as exc:
        if result:
            result.unlink(missing_ok=True)
        if isinstance(exc, _ArchiveError):
            raise
        raise ValueError("项目导出失败，请检查原素材、文档引用和磁盘空间。") from None


class _BoundedReader(io.BufferedReader):
    """Bound ZipFile's initial central-directory read before infolist() is available."""

    def read(self, size=-1):
        _require(size <= _CHUNK, _LIMIT)
        data = super().read(_CHUNK + 1 if size < 0 else size)
        _require(len(data) <= _CHUNK, _LIMIT)
        return data


def _manifest(src):
    entries = src.infolist()
    _require(len(entries) <= _MAX_ASSETS + 2, _LIMIT)
    names = set()
    total = 0
    for info in entries:
        _require(info.filename == info.orig_filename and info.filename not in names)
        _require(not info.is_dir() and stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG))
        _require(info.compress_type == zipfile.ZIP_STORED and info.compress_size == info.file_size
                 and not info.flag_bits and not info.comment)
        total += info.file_size
        _require(total <= MAX_ARCHIVE_BYTES, _LIMIT)
        names.add(info.filename)
    _require(src.getinfo("manifest.sha256").file_size == 64 and not src.comment)
    size = src.getinfo("manifest.json").file_size
    _require(0 < size <= _MAX_JSON, _LIMIT)
    buf = io.BytesIO()
    with src.open("manifest.json") as stream:
        digest = _copy(stream, buf, size)
    _require(digest.encode("ascii") == src.read("manifest.sha256"))
    data = json.loads(buf.getvalue().decode("utf-8"), object_pairs_hook=_object)
    _require(set(data) == {"format", "version", "name", "prompts", "documents", "events", "assets"})
    _require(data["format"] == "jingchang-project" and type(data["version"]) is int and data["version"] == 1)
    expected = {"manifest.json", "manifest.sha256"}
    for i, item in enumerate(_rows(data["assets"])):
        _require(item["id"] == f"m{i:06d}" and item["ext"] in _IMAGES | _VIDEOS | _AUDIO)
        name = "media/" + item["id"] + item["ext"]
        _require(type(item["size"]) is int and item["size"] == src.getinfo(name).file_size > 0)
        _require(item["ext"] not in _IMAGES or item["size"] <= _MAX_IMAGE, _LIMIT)
        _require(item["ext"] not in _AUDIO or item["size"] <= mixing.MAX_SOURCE_BYTES, _LIMIT)
        _require(re.fullmatch("[a-f0-9]{64}", item["sha256"]))
        expected.add(name)
    _require(expected == names)
    return data


def _unpack(src, data, folder):
    assets, ids, kinds, durations = [], {}, {}, {}
    for item in data["assets"]:
        alias, ext = item["id"], item["ext"]
        aid = ids[alias] = s.uid()
        file = folder / (aid + ext)
        with src.open("media/" + alias + ext) as inp, file.open("xb") as dest:
            _require(_copy(inp, dest, item["size"]) == item["sha256"])
        meta = _inspect(file, item["size"])
        kinds[alias] = meta["kind"]
        durations[alias] = meta["duration"]
        assets.append(dict(_metadata(item), id=aid, path=str(file), **meta))
    refs = _References(ids, kinds, durations)
    prompts = [_prompt(p) for p in _rows(data["prompts"])]
    events = [refs.event(e) for e in _rows(data["events"])]
    return assets, refs.documents(data["documents"]), prompts, events


def _save(project, assets, docs, prompts, events):
    pid = project["id"]
    # One write transaction, including logbook entries and revision triggers.
    with s.db() as db:
        db.execute("insert into projects(id,name,created) values(:id,:name,:created)", project)
        db.executemany("""insert into assets(id,project,path,name,kind,category,width,height,
                          duration,fps,source,created,focus,rank) values(:id,:project,:path,
                          :name,:kind,:category,:width,:height,:duration,:fps,:source,:created,:focus,:rank)""",
                       (dict(a, project=pid) for a in assets))
        db.executemany("insert into prompts(project,id,title,text,category,updated) values(?,?,?,?,?,?)",
                       ((pid, s.uid(), p["title"], p["text"], p["category"], p["updated"]) for p in prompts))
        db.executemany("insert into docs(project,key,value,rev) values(?,?,?,?)",
                       ((pid, k, s.js(v["value"]), v["rev"]) for k, v in docs.items()))
        for item in events:
            logbook.emit(pid, **item, connection=db)


def restore(path: Path) -> dict:
    """Restore only to a new project. The caller retains ownership of the input ZIP."""
    root = None
    try:
        _require(not str(path).startswith(("\\\\", "//")) and path.is_file())
        _require(0 < path.stat().st_size <= MAX_ARCHIVE_BYTES, _LIMIT)
        pid = s.uid()
        with _BoundedReader(path.open("rb", buffering=0)) as stream, zipfile.ZipFile(stream) as src:
            data = _manifest(src)
            name = _text(data["name"]).strip().removesuffix("（副本）")
            project = dict(id=pid, name=(name or "未命名项目")[:116] + "（副本）", created=time.time())
            projects = s.DATA / "projects"
            projects.mkdir(exist_ok=True)
            _require(projects.resolve() == projects)
            target = projects / pid
            target.mkdir()  # exclusive; never adopt an existing directory
            root = target
            folder = root / "imports"
            folder.mkdir()
            content = _unpack(src, data, folder)
        _save(project, *content)
        root = None
        return project
    except (OSError, sqlite3.Error):
        raise ValueError("无法导入归档，请检查磁盘空间和本地数据目录。") from None
    except _ArchiveError:
        raise
    except Exception:
        raise ValueError(_INVALID) from None
    finally:
        if root is not None:
            shutil.rmtree(root)
