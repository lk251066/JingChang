"""离线选择每镜的模型。网络预检、整批确认、执行和原单恢复由既有批次流程负责。"""
from collections import Counter
import hashlib
import json
import time
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from . import batches, budget, jobs


router = APIRouter(prefix="/api/p/{pid}/routing")


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: str = Field(min_length=1, max_length=180)
    ratio: str = Field(min_length=1, max_length=32)
    resolution: str = Field(min_length=1, max_length=32)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rev: int = Field(ge=1)
    shots: list[str] = Field(max_length=batches.MAX_SHOTS)
    candidates: list[Candidate] = Field(min_length=1, max_length=12)
    strategy: Literal["priority", "cost"] = "priority"
    locks: dict[str, str] = Field(default_factory=dict, max_length=batches.MAX_SHOTS)
    max_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    allow_unpriced: bool = False


class Preview(Selection):
    plan_token: str = Field(pattern=r"^[0-9a-f]{64}$")


def _options(pid, selected, body, policy):
    models = jobs.catalog()
    catalog = {m["id"]: m for m in models}
    ids = [c.model for c in body.candidates]
    if len(set(ids)) != len(ids):
        raise ValueError("同一个候选型号只能添加一次")
    if not all(mid in catalog for mid in ids):
        raise ValueError("候选型号不在当前目录，请刷新后重选")
    if any(sum(m["id"] == mid for m in models) != 1 for mid in ids):
        raise ValueError("候选型号存在多个服务来源，请检查模型目录")
    kinds = {catalog[mid]["kind"] for mid in ids}
    if len(kinds) != 1:
        raise ValueError("图片和视频不能混排，请选择同类候选模型")
    if not set(body.locks).issubset(c["id"] for _, c in selected):
        raise ValueError("锁定的镜头未被选中，请重新核对")
    if not set(body.locks.values()).issubset(ids):
        raise ValueError("锁定的型号不在候选列表内")

    rows = []
    for number, card in selected:
        lock = body.locks.get(card["id"])
        options = []
        common = None
        for candidate in body.candidates:
            model = catalog[candidate.model]
            spec = candidate.model_dump()
            item = batches._item(pid, spec, model, card, number)
            provider = model["provider"]
            cents = budget._cents(model["prices"].get(candidate.resolution))
            invalid = item["error"]
            if provider == "comfyui":
                cents = 0
            elif provider == "codex_local":
                cents = None
            elif cents is None and not invalid:
                if policy["block_unpriced"]:
                    invalid = "项目预算拦截未报价任务"
                elif not body.allow_unpriced:
                    invalid = "本次未允许未报价任务"
            if not invalid and model["kind"] == "video" and model.get("reference_mode") and item["inputs"]:
                invalid = "该工作流只接受参考图，无法保证指定首尾帧"
            if not invalid and lock and lock != candidate.model:
                invalid = "本镜已手动锁定其他型号"
            if not invalid:
                try:
                    batches._source(model)
                except ValueError as exc:
                    invalid = jobs.safe(exc)
            if common is None or not invalid:
                common = item
            options.append(dict(**spec, provider=provider, source_label=model.get("source_label", ""),
                                price_cents=cents, eligible=not invalid, reason=invalid))
        # 不同型号共用画布的镜号、提示词、图片和原始秒数。
        common.update(locked=bool(lock), error="", alternatives=options)
        rows.append(common)
    return kinds.pop(), catalog, rows


def _unpriced(option):
    return option["price_cents"] is None and option["provider"] not in budget.EXEMPT


def _cost(option):
    # 只用于已知云端报价上限。未知费用和 Codex 次数始终单独计数。
    return option["price_cents"] or 0


def _charge(option):
    if option["provider"] == "codex_local":
        return "使用 1 次 Codex 账号额度"
    if option["provider"] == "comfyui":
        return "使用自托管算力"
    if _unpriced(option):
        return "云端未报价，实扣另计"
    return "目录参考价 " + budget._money(option["price_cents"])


def _choose(item, body, available, reserve):
    options = item["alternatives"]
    valid = []
    for option in options:
        if not option["eligible"]:
            continue
        if available is not None and _cost(option) > available:
            option["eligible"] = False
            note = f"已为其他镜头预留 {budget._money(reserve)}，" if reserve else ""
            option["reason"] = note + f"本镜可用 {budget._money(available)}，预算不足"
        else:
            valid.append(option)
    if not valid:
        lock = body.locks.get(item["shot"])
        target = next((o for o in options if o["model"] == lock), options[0])
        message = ("锁定型号不可用" if lock else "没有可用候选") + "，" + target["reason"]
        item.update(model="", provider="", source_label="", resolution="", ratio="", price_cents=None,
                    reason=message, error=message)
        return 0

    if body.strategy == "cost":
        # 未报价没有可比较的成本，排在所有可用的明确报价与账号额度之后。
        valid.sort(key=lambda o: (_unpriced(o), _cost(o)))
    choice = valid[0]
    if item["locked"]:
        reason = "手动锁定，规格匹配"
    elif body.strategy == "priority":
        reason = f"按候选顺序选择第 {options.index(choice) + 1} 项"
    elif _unpriced(choice):
        reason = "没有适用的已报价选项，本次已允许未报价"
    else:
        reason = "已知云端报价占用最低，同价按候选顺序"
    for other in valid[1:]:
        if body.strategy == "priority":
            other["reason"] = "规格匹配，候选顺序靠后"
        elif _unpriced(other) and not _unpriced(choice):
            other["reason"] = "没有报价，无法按低价比较"
        elif _cost(other) > _cost(choice):
            other["reason"] = "已知报价占用更高"
        else:
            other["reason"] = "同档候选，顺序靠后"
    item.update({k: v for k, v in choice.items() if k not in ("eligible", "reason")})
    item.update(reason=reason + "，" + _charge(choice), alternatives=[o for o in options if o is not choice])
    return _cost(choice)


def _assign(items, body, limit):
    # 预留剩余镜头各自最低的预算占用，避免早期可替代镜头占满后续必需的额度。
    minima = [min((_cost(o) for o in i["alternatives"] if o["eligible"]), default=0) for i in items]
    reserve = sum(minima)
    order = list(range(len(items)))
    if limit is not None and reserve > limit:
        # 全批不可行时只给出诊断，优先展示可容纳的锁定镜头。不得部分预检或提交。
        order.sort(key=lambda n: (not items[n]["locked"], minima[n]))
        reserve = 0
    for index in order:
        reserve = max(0, reserve - minima[index])
        available = None if limit is None else max(0, limit - reserve)
        used = _choose(items[index], body, available, reserve)
        if limit is not None:
            limit -= used

    keys = [(i["model"], i["ratio"], i["resolution"], i["prompt"], i["duration"], tuple(i["inputs"]))
            for i in items]
    counts = Counter(keys)
    for item, key in zip(items, keys, strict=True):
        if not item["error"] and counts[key] > 1:
            item["error"] = "与其他镜头的生成参数完全相同，请调整内容或拆批"


def _bindings(pid, items, catalog):
    # 只把所选端点和帧内容的校验值放入本机比对，不把原路径或配置送给网页。
    known = {}
    result = []
    for item in items:
        if item["error"]:
            result.append({})
            continue
        for aid in item["inputs"]:
            if aid not in known:
                paths = jobs._files(pid, {"inputs": [aid]})
                known[aid] = jobs._hashes(paths)[0]
        result.append(dict(source=batches._source(catalog[item["model"]]),
                           spec={"_hashes": [known[aid] for aid in item["inputs"]]}))
    return result


def _compile(pid, body):
    selected = batches._selected(pid, body.rev, body.shots)
    policy = budget.read(pid)
    kind, catalog, items = _options(pid, selected, body, policy)
    caps = [c for c in (body.max_cents, policy["remaining_cents"]) if c is not None]
    limit = max(0, min(caps)) if caps else None
    _assign(items, body, limit)
    assigned = [i for i in items if i["model"]]
    routing = dict(candidates=[c.model_dump() for c in body.candidates], strategy=body.strategy,
                   locks=body.locks, max_cents=body.max_cents, allow_unpriced=body.allow_unpriced,
                   remaining_cents=policy["remaining_cents"], block_unpriced=policy["block_unpriced"])
    batch = dict(id="", rev=body.rev, model="mixed", ratio="mixed", resolution="mixed",
                 provider="mixed", kind=kind, source_label="", status="plan", expires=0,
                 total_cents=sum(map(_cost, assigned)), unpriced=sum(map(_unpriced, assigned)),
                 codex_quota=sum(i["provider"] == "codex_local" for i in assigned), items=items, routing=routing)
    expected = _bindings(pid, items, catalog)
    # 计划标识用于检测变化，不授予执行权限。实际授权仍以单独的批次确认为准。
    payload = json.dumps([pid, batch, expected], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    batch.update(plan_token=hashlib.sha256(payload.encode()).hexdigest(), created=time.time())
    return batch, expected


@router.post("/plan")
def plan(pid: str, body: Selection):
    return _compile(pid, body)[0]


@router.post("/draft")
def draft(pid: str, body: Selection, req: Request):
    batch, _ = _compile(pid, body)
    return batches._save_draft(pid, batch, req, "多模型路由")


@router.post("/preview")
def preview(pid: str, body: Preview, req: Request):
    batch, expected = _compile(pid, body)
    if batch["plan_token"] != body.plan_token:
        raise ValueError("路由计划已变化，请重新核对镜头、候选、服务来源和预算")
    return batches._save_preview(pid, batch, req, expected)
