"""从一个已保存的画布版本生成制片计划，确认整批后才创建可执行任务。"""
from collections import Counter
import hashlib
import json
import time

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from . import budget, jobs, logbook, store as s


router = APIRouter(prefix="/api/p/{pid}/batches")
MAX_SHOTS = 32


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rev: int = Field(ge=1)
    model: str
    ratio: str
    resolution: str
    shots: list[str]


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: StrictBool
    max_cents: int = Field(ge=0, le=10_000_000_000)
    allow_unpriced: StrictBool
    codex_quota: int = Field(ge=0, le=MAX_SHOTS)

    @field_validator("approved")
    @classmethod
    def must_approve(cls, value):
        if value is not True:
            raise ValueError("请明确确认整批任务")
        return value


def init():
    with s.db() as db:
        db.executescript("""
            create table if not exists batches(
                id text primary key, project text not null, created real not null,
                confirmed real, snapshot text not null, orders text not null
            );
            create index if not exists batches_project on batches(project, created desc);
        """)


def _actor(req):
    return "Codex" if req.headers.get("x-operator") == "codex" else "手动"


def _board(db, pid, rev):
    doc = db.execute("select rev,value from docs where project=? and key='board'", (pid,)).fetchone()
    if not doc or doc["rev"] != rev:
        raise ValueError("分镜版本已变化或尚未保存，请刷新画布后重新规划")
    return json.loads(doc["value"])["graph"]["cards"]


def _spec(batch, item):
    selection = item if "routing" in batch else batch
    return {key: selection[key] for key in ("model", "ratio", "resolution")} | {
        key: item[key] for key in ("prompt", "inputs", "duration")
    }


def _prices(batch, prices):
    total = unknown = quota = 0
    for item, price in zip(batch["items"], prices, strict=True):
        provider = item["provider"] if "routing" in batch else batch["provider"]
        if provider == "codex_local":
            cents = None
            quota += 1
        elif provider == "comfyui":
            cents = 0
        else:
            cents = budget._cents(price)
            if cents is None:
                unknown += 1
            else:
                total += cents
        item["price_cents"] = cents
    batch.update(total_cents=total, unpriced=unknown, codex_quota=quota)


def _item(pid, batch, model, card, number):
    errors = []
    def text(key):
        value = card.get(key, "")
        if not isinstance(value, str):
            errors.append("镜头文字格式有误")
            return ""
        return value

    # 与画布的 shotText 保持一致。仅使用明确选择的首尾帧，不遍历角色参考与连线。
    scene, body, dialogue = text("scene").strip(), text("text"), text("dialogue").strip()
    prompt = body
    if scene or dialogue:
        prompt = "\n".join(x for x in (scene and "场次  " + scene, body.strip(), dialogue and "对白\n" + dialogue) if x)
    if not body.strip() and not dialogue:
        errors.append("请填写镜头提示词或对白")
    if len(prompt) > 60000:
        errors.append("提示词超过 60000 字")
    first, last = card.get("first"), card.get("last")
    if last and not first:
        errors.append("尾帧不能代替首帧，请先设置首帧")
    inputs = []
    for role, aid in (("首帧", first), ("尾帧", last)):
        if aid is None or aid == "":
            continue
        if not isinstance(aid, str) or not aid.strip():
            errors.append(role + "编号有误")
            continue
        inputs.append(aid)
        try:
            if s.asset(aid, pid)["kind"] != "image":
                errors.append(role + "必须是静态图片")
        except (ValueError, OSError):
            errors.append(role + "不在本项目中或文件不可用")
    duration = 0
    if model is None:
        errors.append("未知型号，请重选模型")
    else:
        if batch["ratio"] not in model["ratios"]:
            errors.append("不支持所选画幅")
        if batch["resolution"] not in model["resolutions"]:
            errors.append("不支持所选清晰度")
        if model["kind"] == "video":
            seconds = card.get("seconds")
            if type(seconds) not in (int, float) or seconds not in model["durations"]:
                choices = sorted(set(model["durations"]))
                if len(choices) > 2 and choices == list(range(choices[0], choices[-1] + 1)):
                    allowed = f"{choices[0]} 至 {choices[-1]} 秒的整数"
                else:
                    allowed = "、".join(map(str, choices)) + " 秒"
                errors.append(f"视频时长不受支持，请在画布中调整为 {allowed}")
                duration = seconds if type(seconds) in (int, float) else 0
            else:
                duration = int(seconds)
            if last and not (model.get("allows_last") or model.get("reference_mode")):
                errors.append("所选型号不支持尾帧")
        if not model.get("min_inputs", 0) <= len(inputs) <= model.get("max_inputs", 0):
            errors.append("参考图数量不符合型号要求")
    item = dict(shot=card["id"], title=text("title"), number=number, prompt=prompt, inputs=inputs,
                duration=duration, status="plan", error="", job="", progress=0, results=[])
    if not errors:
        try:
            jobs.validate_inputs(pid, _spec(batch, item), model)
        except ValueError as exc:
            errors.append(jobs.safe(exc))
        except OSError:
            errors.append("参考图不可用")
    item["error"] = "，".join(dict.fromkeys(errors))
    return item


def _selected(pid, rev, shots):
    s.project(pid)
    with s.db() as db:
        cards = [c for c in _board(db, pid, rev) if c["kind"] == "shot"]
    if not cards:
        raise ValueError("请先在画布中保存镜头")
    if any(not isinstance(c["id"], str) or not c["id"].strip() for c in cards):
        raise ValueError("分镜编号无效，请检查画布")
    ids = [c["id"] for c in cards]
    if len(set(ids)) != len(ids) or len(set(shots)) != len(shots):
        raise ValueError("镜头编号重复，请重新选择")
    wanted = set(shots or ids)
    if not wanted.issubset(ids):
        raise ValueError("包含不存在的镜头或便签，请刷新画布")
    if len(wanted) > MAX_SHOTS:
        raise ValueError(f"每批最多 {MAX_SHOTS} 镜，请分批选择")
    return [(n, c) for n, c in enumerate(cards, 1) if c["id"] in wanted]


@router.post("/plan")
def plan(pid: str, body: Selection):
    selected = _selected(pid, body.rev, body.shots)
    model = next((m for m in jobs.catalog() if m["id"] == body.model), None)
    info = model or {}
    batch = dict(id="", rev=body.rev, model=body.model, ratio=body.ratio, resolution=body.resolution,
                 provider=info.get("provider", ""), kind=info.get("kind", ""), source_label=info.get("source_label", ""),
                 status="plan", created=time.time(), expires=0, items=[])
    items = [_item(pid, batch, model, c, n) for n, c in selected]
    batch["items"] = items
    # 不让同一参数在整批确认时触发单单防重，提前指出所有冲突镜头。
    keys = [(i["prompt"], tuple(i["inputs"]), i["duration"]) for i in items]
    duplicates = Counter(keys)
    for item, key in zip(items, keys):
        if not item["error"] and duplicates[key] > 1:
            item["error"] = "与本批其他镜头的生成参数完全相同，请调整提示词或拆批"
    _prices(batch, [info.get("prices", {}).get(body.resolution)] * len(items))
    return batch


def _source(model):
    """可切换的服务端点只参与本机校验，地址与配置不进入公开快照。"""
    provider = model["provider"]
    target = [model["id"], provider, model["kind"], model.get("source_label", "")]
    adapter = jobs.providers[provider]
    if adapter is jobs.comfyui:
        target.append(adapter._address())
    elif adapter is jobs.openai_image:
        target.append(adapter._config())
    return hashlib.sha256(s.js(target).encode()).hexdigest()


def _preflight(pid, batch, expected=None):
    orders = []
    routed = "routing" in batch
    catalog = {m["id"]: m for m in jobs.catalog()} if routed else {}
    for index, item in enumerate(batch["items"]):
        try:
            selection = item if routed else batch
            if routed:
                current = catalog.get(item["model"])
                if not current or _source(current) != expected[index]["source"]:
                    raise ValueError("服务来源已变化，请重新规划")
            model, spec, price = jobs.preflight(pid, _spec(batch, item))
            if model["provider"] != selection["provider"] or model.get("source_label", "") != selection["source_label"]:
                raise ValueError("服务来源已变化，请重新预检")
            order = dict(spec=spec, price=price, provider=model["provider"], name=model["name"])
            if routed:
                order["source"] = _source(model)
                if order["source"] != expected[index]["source"] or spec["_hashes"] != expected[index]["spec"]["_hashes"]:
                    raise ValueError("服务来源或输入图已变化，请重新规划")
        except ValueError as exc:
            raise ValueError(f"第 {item['number']} 镜预检失败，{jobs.safe(exc)}") from None
        except Exception:
            raise ValueError(f"第 {item['number']} 镜无法预检，请检查素材和服务连接") from None
        orders.append(order)
    return orders


def _check_project(db, pid, batch):
    _board(db, pid, batch["rev"])
    if db.execute("select 1 from prefs where key=? and val='1'", ("pause:" + pid,)).fetchone():
        raise ValueError("项目已暂停，整批未提交")
    snapshot = budget._read(db, pid)
    if "routing" in batch:
        route = batch["routing"]
        if route["max_cents"] is not None and batch["total_cents"] > route["max_cents"]:
            raise ValueError("整批报价超出本次路由上限，请重新规划")
        if batch["unpriced"] and not route["allow_unpriced"]:
            raise ValueError("本次路由未允许未报价任务，请重新规划")
    if batch["unpriced"] and snapshot["block_unpriced"]:
        raise ValueError("项目预算已拦截未报价任务，整批未提交")
    left = snapshot["remaining_cents"]
    if batch["total_cents"] and left is not None and batch["total_cents"] > left:
        raise ValueError(f"整批报价 {budget._money(batch['total_cents'])} 超出项目预算，剩余 {budget._money(max(0, left))}")


def _routing_params(batch):
    rule = batch["routing"]
    return {
        "调度策略": "按顺序优先" if rule["strategy"] == "priority" else "少占预算",
        "本批上限": "按项目预算" if rule["max_cents"] is None else budget._money(rule["max_cents"]),
        "手动锁定": f"{len(rule['locks'])} 镜",
        "逐镜型号": "、".join(f"{i['number']} 镜 {i['model'] or '未分配'}" for i in batch["items"]),
    }


def _event(db, pid, batch, actor, preview):
    params = _routing_params(batch) if "routing" in batch else {"型号": batch["model"]}
    logbook.emit(pid, actor, "生成", ("批量预检" if preview else "整批确认") + f" · {len(batch['items'])} 镜",
                 "尚未提交生成。" if preview else "已确认整批，按镜头分别跟踪生成结果。",
                 params={"批次": batch["id"], "分镜版本": str(batch["rev"]), **params,
                         "已知报价": budget._money(batch["total_cents"]), "未报价": str(batch["unpriced"]),
                         "Codex 次数": str(batch["codex_quota"])},
                 status="待确认" if preview else "完成", connection=db)


@router.post("/draft")
def draft(pid: str, body: Selection, req: Request):
    """Persist a read-only observation snapshot, separate from service preflight."""
    snapshot = plan(pid, body)
    if not snapshot["provider"]:
        raise ValueError("无法保存未知型号的计划")
    model = next(m for m in jobs.catalog() if m["id"] == body.model)
    return _save_draft(pid, snapshot, req, model["name"])


def _save_draft(pid, snapshot, req, name):
    snapshot.update(id=s.uid(), status="draft")
    errors = sum(bool(item["error"]) for item in snapshot["items"])
    count = len(snapshot["items"])
    params = _routing_params(snapshot) if "routing" in snapshot else {
        "模型": snapshot["model"], "画幅": snapshot["ratio"], "清晰度": snapshot["resolution"]
    }
    with s.db() as db:
        db.execute("begin immediate")
        _board(db, pid, snapshot["rev"])
        db.execute("insert into batches(id,project,created,snapshot,orders) values(?,?,?,?,?)",
                   (snapshot["id"], pid, snapshot["created"], s.js(snapshot), "[]"))
        logbook.emit(pid, _actor(req), "分镜", f"离线计划 · {count} 镜",
                     f"{name}，{errors} 镜需要调整。仅作核对，未提交生成。" if errors else
                     f"{name}，全部通过本机检查。未查询服务或提交生成。",
                     params={"批次": snapshot["id"], "版本": str(snapshot["rev"]), **params},
                     status="计划", connection=db)
    return snapshot


@router.post("/preview")
def preview(pid: str, body: Selection, req: Request):
    return _save_preview(pid, plan(pid, body), req)


def _save_preview(pid, batch, req, expected=None):
    bad = [i for i in batch["items"] if i["error"]]
    if bad:
        raise ValueError(f"有 {len(bad)} 镜需要修改，第 {bad[0]['number']} 镜，{bad[0]['error']}")
    if "routing" in batch:
        with s.db() as db:
            db.execute("begin")
            _check_project(db, pid, batch)
    orders = _preflight(pid, batch, expected)
    estimates = [i["price_cents"] for i in batch["items"]]
    _prices(batch, [o["price"] for o in orders])
    if "routing" in batch:
        for item, old in zip(batch["items"], estimates, strict=True):
            if old != item["price_cents"]:
                item["plan_price_cents"] = old
                current = item["price_cents"]
                item["reason"] += "。预检更新为" + ("未报价" if current is None else budget._money(current))
    now = time.time()
    batch.update(id=s.uid(), status="preview", created=now, expires=now + 300)
    for item in batch["items"]:
        item["status"] = "preview"
    with s.db() as db:
        db.execute("begin immediate")
        _check_project(db, pid, batch)
        db.execute("insert into batches(id,project,created,snapshot,orders) values(?,?,?,?,?)",
                   (batch["id"], pid, now, s.js(batch), s.js(orders)))
        _event(db, pid, batch, _actor(req), True)
    return batch


def _find(db, pid, bid):
    row = db.execute("select * from batches where project=? and id=?", (pid, bid)).fetchone()
    if not row:
        raise ValueError("找不到本项目的批次")
    return row


def _public(db, row):
    batch = json.loads(row["snapshot"])
    if batch["status"] == "draft":
        return batch
    if row["confirmed"] is None:
        if time.time() >= batch["expires"]:
            batch["status"] = "expired"
            for item in batch["items"]:
                item["status"] = "expired"
        return batch
    batch["confirmed"] = row["confirmed"]
    ids = [i["job"] for i in batch["items"]]
    rows = db.execute("select id,status,progress,message,results from jobs where project=? and id in ("
                      + ",".join("?" for _ in ids) + ")", (row["project"], *ids))
    states = {r["id"]: r for r in rows}
    for item in batch["items"]:
        job = states.get(item["job"])
        if job is None:
            item.update(status="unknown", error="本机找不到原任务，请核对记录")
            continue
        status = "running" if job["status"] in jobs.ACTIVE else job["status"]
        message = jobs.safe(job["message"])
        item.update(status=status, progress=job["progress"], results=json.loads(job["results"]),
                    message=message, error=message if status in ("failed", "unknown") else "")
    statuses = {i["status"] for i in batch["items"]}
    if "running" in statuses:
        batch["status"] = "running"
    elif "unknown" in statuses:
        batch["status"] = "unknown"
    elif len(statuses) == 1:
        batch["status"] = next(iter(statuses))
    else:
        batch["status"] = "partial"
    return batch


@router.get("")
def recent(pid: str):
    s.project(pid)
    with s.db() as db:
        db.execute("begin")
        rows = db.execute("""select project,confirmed,snapshot from batches where project=?
                             order by created desc limit 20""", (pid,))
        return {"batches": [_public(db, row) for row in rows]}


@router.get("/{bid}")
def detail(pid: str, bid: str):
    with s.db() as db:
        db.execute("begin")
        return _public(db, _find(db, pid, bid))


def _verify(db, pid, batch, body):
    if batch["status"] != "preview":
        raise ValueError("离线计划只供查看，请先重新预检")
    if time.time() >= batch["expires"]:
        raise ValueError("批次预检已过期，请重新核对")
    if body.max_cents < batch["total_cents"]:
        raise ValueError("整批报价超过本次授权上限")
    if batch["unpriced"] and not body.allow_unpriced:
        raise ValueError("请明确同意本批未报价的云端任务")
    if body.codex_quota != batch["codex_quota"]:
        raise ValueError("请核对本批使用的 Codex 账号额度次数")
    _check_project(db, pid, batch)


@router.post("/{bid}/confirm")
def confirm(pid: str, bid: str, body: Approval, req: Request):
    # 不持有 SQLite 写锁等待服务商。先核对整批原图、报价及接口配置，
    # 再在同一写事务里复核最新版本、剩余预算、重复任务和批次确认状态。
    with s.db() as db:
        db.execute("begin")
        row = _find(db, pid, bid)
        if row["confirmed"] is not None:
            return _public(db, row)
        batch = json.loads(row["snapshot"])
        _verify(db, pid, batch, body)
    expected = json.loads(row["orders"])
    orders = _preflight(pid, batch, expected)
    if expected != orders:
        raise ValueError("报价、参考图或接口配置已变化，整批未提交，请重新预检")
    actor = _actor(req)
    with s.db() as db:
        db.execute("begin immediate")
        row = _find(db, pid, bid)
        if row["confirmed"] is not None:
            return _public(db, row)
        _verify(db, pid, batch, body)
        now = time.time()
        # 两个页面可能预检了同一镜头。若另一个页面的任务已快速结束，
        # 仅检查进行中任务会让旧报价再次发单。此时需要一次新的预检。
        recent_orders = db.execute("""select spec from jobs where project=? and updated>=?
                                      and status in ('completed','failed')""", (pid, batch["created"]))
        requested = [jobs._request_params(order["spec"]) for order in orders]
        if any(jobs._request_params(json.loads(r["spec"])) in requested for r in recent_orders):
            raise ValueError("预检后相同参数的任务已结束，请核对原单后重新预检")
        # 每项先在本事务中占用额度。后续任何一项失败都会连同占用、事件一起回滚。
        for item, order in zip(batch["items"], orders, strict=True):
            jid = jobs.insert_preview(db, pid, order, order["spec"], order["price"], now)
            job = db.execute("select * from jobs where id=?", (jid,)).fetchone()
            jobs.approve(db, job, actor, now)
            item["job"] = jid
        if "routing" in batch:
            batch["approval"] = body.model_dump()
        db.execute("update batches set confirmed=?,snapshot=?,orders='[]' where project=? and id=?",
                   (now, s.js(batch), pid, bid))
        _event(db, pid, batch, actor, False)
    for item in batch["items"]:
        try:
            jobs.workers.submit(jobs.work, item["job"])
        except RuntimeError:
            jobs._set(item["job"], "failed", 0, "队列当前不可用，尚未提交生成")
    return detail(pid, bid)
