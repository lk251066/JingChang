"""镜场代操作入口。只连接本机工作台，不管理密钥，不直接调用生成服务。"""

import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
import re
import sys
import time

import httpx


BASE = "http://127.0.0.1:" + str(int(os.environ.get("JINGCHANG_PORT", "8741")))
HEADERS = {"X-Studio": "1", "X-Operator": "codex"}
MAX_ARCHIVE_BYTES = 8 * 1024**3
ARCHIVE_TIMEOUT = httpx.Timeout(3600, connect=10)
CLOUD_PROVIDERS = ("grsai", "mxb_image", "mxb_video", "openai_image")
STAGES = ("策划", "设定", "分镜", "生成", "审片", "剪辑", "交付")
STATES = ("计划", "进行中", "待确认", "完成", "失败", "采用", "弃用", "待核查")
PRIVATE = {"receipt", "connections", "key", "apikey", "api_key", "api-key", "secret",
           "authorization", "password", "token", "cookie", "access_token", "path"}


class Error(Exception):
    pass


def clean(value):
    """仅过滤终端输出。正文和文档按原文传给本地工作台。"""
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k.lower() not in PRIVATE and not k.startswith("_")}
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, str):
        return re.sub(r"(?i)\b(?:sk-[a-z0-9_-]{6,}|bearer\s+\S+|(?:api[_-]?key|token|password)\s*[:=]\s*\S+)",
                      "[已隐藏]", value)
    return value


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise Error("编号只能包含英文字母、数字、下划线和短横线")
    return value


def read_text(filename):
    if filename == "-":
        if sys.stdin.isatty():
            raise Error("请通过管道传入 UTF-8 文本，或指定文件路径")
        data = sys.stdin.buffer.read()
    else:
        data = Path(filename).read_bytes()
    return data.decode("utf-8-sig")


def content(args, field="text"):
    filename = getattr(args, "file" if field == "text" else "note_file", None)
    text = read_text(filename) if filename else getattr(args, field, None)
    if text is not None and not text.strip():
        raise Error("文本不能为空")
    return text or ""


def document_value(args):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise Error("JSON 中存在同名字段，请先移除重复字段")
        return obj

    try:
        value = json.loads(content(args), object_pairs_hook=unique)
        json.dumps(value, allow_nan=False)
        return value
    except (ValueError, RecursionError):
        raise Error("文档内容须为有效 JSON，请传入 value 的内容") from None


def request_body(args):
    value = document_value(args)
    if not isinstance(value, dict):
        raise Error("请传入本次请求的 JSON 对象")
    return value


def find(rows, target, field="id"):
    for row in rows:
        if row.get(field) == target:
            return row
    raise Error("找不到指定记录，请核对项目和编号")


def pick(row, names):
    return {k: row[k] for k in names.split() if k in row}


def compact(group, row):
    if group == "events":
        return {**pick(row, "seq stage title status actor created inputs outputs job"), "note": row.get("note", "")[:120]}
    if group == "prompts":
        return {**pick(row, "id title category updated"), "characters": len(row["text"])}
    if group == "models":
        return pick(row, "id provider source_label name kind default_ratio default_resolution default_duration min_inputs max_inputs prices")
    if group == "jobs":
        return pick(row, "id project status label progress message price recoverable results created updated")
    if group == "batches":
        return {**pick(row, "id rev model provider source_label status created expires total_cents unpriced codex_quota"),
                "shots": len(row["items"]), "by_status": Counter(item["status"] for item in row["items"])}
    if group == "assets":
        return pick(row, "id name kind category width height duration")
    return pick(row, "id name created")


def costs(jobs):
    totals = {}
    for job in jobs:
        group = totals.setdefault(job["status"], {"tasks": 0, "estimated_yuan": Decimal(0), "codex_quota": 0, "unpriced": 0})
        group["tasks"] += 1
        if job["provider"] == "codex_local":
            group["codex_quota"] += 1
        elif job["price"] is None:
            group["unpriced"] += 1
        else:
            group["estimated_yuan"] += Decimal(str(job["price"]))
    for group in totals.values():
        group["estimated_yuan"] = str(group["estimated_yuan"])
    return {"basis": "按任务状态汇总工作台预估价，实际扣款以服务商账单为准", "by_status": totals}


def overview(state, limit):
    steps = {}
    for item in state["events"]:
        steps.setdefault((item["stage"], item["title"]), compact("events", item))
    jobs = state["jobs"]
    return {
        "project": state["project"], "paused": state["paused"], "version": state["version"],
        "assets": Counter(a["kind"] for a in state["assets"]), "prompts": len(state["prompts"]),
        "jobs": Counter(j["status"] for j in jobs),
        "open_jobs": [compact("jobs", j) for j in jobs if j["status"] not in ("completed", "failed")][:limit],
        "latest_steps": list(steps.values())[:limit],
    }


def event_body(args):
    if getattr(args, "file", None) == "-" and getattr(args, "note_file", None) == "-":
        raise Error("一条命令只能从管道读取一份正文")
    note = content(args) if args.command == "note" else content(args, "note")
    payload = dict(stage=args.stage, title=args.title, status=args.status, note=note,
                   inputs=args.input, outputs=args.output)
    if args.command == "step":
        params = {}
        for pair in args.param:
            name, sep, value = pair.partition("=")
            if not sep or not name.strip() or name in params:
                raise Error("--param 需使用不重复的 名称=值")
            params[name] = value
        payload.update(text=content(args), params=params)
    return payload


def seconds(value):
    try:
        result = float(value)
    except (ValueError, TypeError):
        raise Error("请输入以秒为单位的时间") from None
    if not math.isfinite(result) or result < 0:
        raise Error("时间必须是非负有限数")
    return result


def clips(args):
    result = []
    for asset, start, end in args.clip:
        start, end = seconds(start), seconds(end)
        if start >= end:
            raise Error("片段结束时间应晚于开始时间")
        result.append(dict(asset=identifier(asset), start=start, end=end))
    return result


def doc_key(kind, ids):
    if kind in ("board", "cut") and not ids:
        return kind
    if kind == "review" and 1 <= len(ids) <= 2 and len(set(ids)) == len(ids):
        return "review-" + "-".join(sorted(ids))
    raise Error("board 和 cut 不接素材编号，review 接一至两个不同的视频编号")


def check_approval(job, args):
    if job["status"] != "preview":
        raise Error("只有预检单可以确认，该单已处理或状态不明，请先查原单")
    if not math.isfinite(job["created"]) or time.time() >= job["created"] + 300:
        raise Error("预检单已过期，请重新预检")
    price = job["price"]
    if job["provider"] == "codex_local":
        if job["spec"]["model"] != "codex-image" or price is not None or not args.codex_quota:
            raise Error("本机 Codex 生图需单独同意消耗账号额度，请核对 --codex-quota")
    elif job["provider"]=="comfyui":
        if price!=0 or args.max_yuan not in ("0","0.0","0.00"):
            raise Error("自托管显卡任务请明确 --max-yuan 0，禁止转入付费服务")
    elif job["provider"] not in CLOUD_PROVIDERS:
        raise Error("无法确认该服务商的费用类型")
    elif price is None:
        if not args.allow_unpriced:
            raise Error("当前没有报价，必须单独同意本次无报价任务 --allow-unpriced")
    else:
        if args.max_yuan is None:
            raise Error("该任务有人民币报价，需用 --max-yuan 明确本次预估费用上限")
        try:
            maximum = Decimal(args.max_yuan)
            estimate = Decimal(str(price))
        except InvalidOperation:
            raise Error("费用上限或报价格式无效") from None
        if not maximum.is_finite() or maximum < 0 or not estimate.is_finite() or estimate < 0:
            raise Error("费用上限或报价应为非负有限数")
        if estimate > maximum:
            raise Error(f"预估费用 ¥{estimate} 超过本次上限，未确认")


def yuan_to_cents(value):
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", value):
        raise Error("整批人民币上限应为非负金额，最多保留两位小数")
    cents = int(Decimal(value) * 100)
    if cents > 10_000_000_000:
        raise Error("整批人民币上限不能超过 1 亿元")
    return cents


def batch_approval(record, args):
    """对照逐镜预检价和本次授权核算，拒绝未识别或已变化的计费方式。"""
    expires = record["expires"]
    if record["status"] != "preview" or record.get("confirmed") is not None:
        raise Error("只能确认待确认批次，请先查询原批次")
    if type(expires) not in (int, float) or not math.isfinite(expires) or expires <= time.time():
        raise Error("批次预检已过期，请重新核对")
    provider, items = record["provider"], record["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        raise Error("批次镜头数量有误")
    mixed = provider == "mixed"
    routing = record.get("routing")
    if mixed and (record.get("model") != "mixed" or not isinstance(routing, dict)):
        raise Error("调度方案缺失，请先核对原批次")
    total = unknown = quota = 0
    cloud = False
    for item in items:
        if item["status"] != "preview" or item.get("error") or item.get("job"):
            raise Error("批次包含未通过预检或已提交的镜头，请先核对")
        price = item["price_cents"]
        if price is not None and (type(price) is not int or price < 0):
            raise Error("请检查逐镜报价")
        service = item.get("provider", provider)
        model = item.get("model", record["model"])
        if mixed:
            locked = routing.get("locks", {}).get(item["shot"])
            if locked is not None and model != locked:
                raise Error("逐镜分配与原锁定型号不符，未确认")
            if not any(all(option[k] == item[k] for k in ("model", "ratio", "resolution"))
                       for option in routing["candidates"]):
                raise Error("逐镜型号或规格不属于已规划候选，未确认")
        elif service != provider or model != record["model"]:
            raise Error("逐镜型号或服务商与批次不符，未确认")
        if service == "codex_local":
            if model != "codex-image" or price is not None:
                raise Error("Codex 额度与型号或报价不符")
            quota += 1
        elif service == "comfyui":
            if price != 0:
                raise Error("ComfyUI 费用类型异常，未确认")
        elif service in CLOUD_PROVIDERS:
            cloud = True
            if price is None:
                unknown += 1
            else:
                total += price
        else:
            raise Error("无法确认该服务商的计费方式")
    if not cloud and args.max_cents != 0:
        raise Error("仅使用 Codex 或 ComfyUI 时请核对 --max-yuan 0")
    if mixed:
        limit = routing.get("max_cents")
        if limit is not None and (type(limit) is not int or total > limit):
            raise Error("整批报价超出原调度上限，未确认")
        if unknown and (routing.get("allow_unpriced") is not True or routing.get("block_unpriced")):
            raise Error("原调度条件未允许未报价任务，未确认")
    for key, expected in (("total_cents", total), ("unpriced", unknown), ("codex_quota", quota)):
        if type(record[key]) is not int or record[key] != expected:
            raise Error("批次汇总与逐镜报价不符，未确认")
    if total > args.max_cents:
        raise Error(f"整批已知报价 ¥{Decimal(total) / 100:.2f} 超出本次上限，未确认")
    if bool(unknown) != args.allow_unpriced:
        raise Error(f"本批有 {unknown} 镜未报价，请核对 --allow-unpriced 授权")
    if quota != (args.codex_quota or 0):
        raise Error(f"本批使用 {quota} 次 Codex 账号额度，请核对 --codex-quota 次数")
    return {"approved": True, "max_cents": args.max_cents, "allow_unpriced": args.allow_unpriced,
            "codex_quota": quota}


def check_response(response):
    if response.is_success:
        return
    if response.status_code == 409 and ("/doc/" in response.request.url.path or response.request.url.path.endswith("/mix")):
        raise Error("服务器上的版本已变化，请重新读取文档、合并修改后再保存")
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError, httpx.ResponseNotRead):
        detail = None
    if not isinstance(detail, str):
        detail = "本机工作台拒绝了请求，请核对参数和服务版本"
    raise Error(f"HTTP {response.status_code} · {detail[:240]}")


class Studio:
    def __init__(self, client, project):
        self.client = client
        self.pid = project
        self.project = "/api/p/" + project

    def api(self, path, body=None, *, files=None, timeout=45):
        if body is not None or files:
            response = self.client.post(path, json=body, files=files, timeout=timeout)
        else:
            response = self.client.get(path, timeout=timeout)
        check_response(response)
        try:
            return response.json()
        except ValueError:
            raise Error("工作台没有返回 JSON，若为写入操作请先核对记录") from None

    def listing(self, args):
        group = args.command
        path = "/api/init" if group in ("projects", "models") else self.project
        state = self.api(path + "/batches" if group == "batches" else path)
        if group == "status":
            return overview(state, args.limit)
        if group == "costs":
            return costs(state["jobs"])
        rows = state[group]
        if getattr(args, "target", None) is not None:
            return find(rows, args.target, "seq" if group == "events" else "id")
        for key in ("kind", "category", "provider", "stage", "status"):
            value = getattr(args, key, None)
            if value is not None:
                rows = [item for item in rows if item.get(key) == value]
        if group == "events":
            rows = [item for item in rows if item["seq"] > args.after]
        summary = [compact(group, item) for item in rows[:args.limit]]
        if group == "batches":
            summary = [self.linked("batch", item) for item in summary]
        return {"total": len(rows), group: summary}

    def linked(self, kind, record, expected=None):
        """仅对服务端已保存的记录构造本工作台链接，不转发响应里的网址。"""
        rid = identifier(record["id"])
        if (expected is not None and rid != expected) or record.get("project", self.pid) != self.pid:
            raise Error("记录编号或所在项目不符，请核对 -p 和记录编号")
        return {**record, "web_url": f"{BASE}/?project={self.pid}&{kind}={rid}"}

    def agent_record(self, args):
        area, _, action = args.command.partition("-")
        path = self.project + {"direction": "/directing", "vision": "/vision", "selection": "/selections"}[area]
        if action == "list":
            if area == "direction":
                path += f"?limit={args.limit}&offset={args.offset}"
            result = self.api(path)
            field = {"direction": "plans", "vision": "reports", "selection": "selections"}[area]
            result[field] = [self.linked(area, row) for row in result[field]]
            return result
        if action == "models":
            return self.api(path + "/models")
        if not action:
            if area == "direction" and args.id == "models":
                raise Error("查询本机 Ollama 模型请显式使用 direction-models")
            return self.linked(area, self.api(path + "/" + args.id), args.id)
        if area == "direction":
            if action == "apply":
                body = {"board_rev": args.rev}
                if args.file is not None or args.text is not None:
                    assignments = document_value(args)
                    if not isinstance(assignments, list):
                        raise Error("请只传 assignments 数组，按镜头序号分配素材")
                    body["assignments"] = assignments
                result = self.api(f"{path}/{args.id}/apply", body)
                return self.linked(area, result, args.id)
            if args.script is not None:
                if not args.duration or args.duration > 180:
                    raise Error("规则导演需要 --duration 1 至 180 秒")
                body = {"source": "rules", "brief": {"script": read_text(args.script), "duration": args.duration}}
            else:
                if args.duration is not None:
                    raise Error("使用 JSON 时请将时长写入 brief.duration")
                body = request_body(args)
            source = body.get("source")
            if source not in ("rules", "agent", "ollama") or not isinstance(body.get("brief"), dict):
                raise Error("请指定导演来源 source 和创作要求 brief")
            if (source == "ollama") != args.allow_ollama:
                raise Error("仅在明确选用本机 Ollama 时传入 --allow-ollama")
            if source == "ollama" and not body.get("model"):
                raise Error("请在 model 中指定本机已安装的 Ollama 模型")
            if source == "agent" and not isinstance(body.get("plan"), dict):
                raise Error("导入导演方案需要提供 plan")
            return self.linked(area, self.api(path, body, timeout=240))
        if action in ("append", "choices"):
            body = {"rev": args.rev}
            if args.file is not None or args.text is not None:
                choices = request_body(args)
                if not choices or not all(isinstance(a, str) and a.strip() for a in choices.values()):
                    raise Error("请传入镜头编号到候选素材编号的 choices 映射")
                body["choices"] = choices
            if action == "append" and args.selection_rev is not None:
                body["selection_rev"] = args.selection_rev
            result = self.api(f"{path}/{args.id}/{action}", body)
            return self.linked(area, {"id": args.id, **result}, args.id)
        return self.linked(area, self.api(path, request_body(args), timeout=150 if area == "vision" else 300))

    def preview(self, args):
        model = find(self.api("/api/init")["models"], args.model)
        if args.prompt_id:
            prompt = find(self.api(self.project)["prompts"], args.prompt_id)["text"]
        else:
            prompt = content(args)
        spec = {
            "model": args.model, "prompt": prompt, "inputs": args.input,
            "ratio": args.ratio or model.get("default_ratio") or model["ratios"][0],
            "resolution": args.resolution or model.get("default_resolution") or model["resolutions"][0],
            "duration": args.duration if args.duration is not None else model.get("default_duration", 0),
        }
        receipt = self.api(self.project + "/preview", spec, timeout=120)
        kind = "codex_quota" if model["provider"] == "codex_local" else "unpriced" if receipt["price"] is None else "CNY"
        return {**pick(receipt, "id price expires budget_hint source_label"), "project": self.pid, "billing": kind,
                **pick(spec, "model inputs ratio resolution duration"), "prompt_chars": len(prompt)}

    def job(self, args):
        if not re.fullmatch("[a-f0-9]{32}", args.id):
            raise Error("请提供完整的 32 位工作台任务编号")
        path = "/api/jobs/" + args.id
        job = self.api(path)
        if job["id"] != args.id or job["project"] != self.pid:
            raise Error("任务编号或所在项目不符，请核对 -p 和任务编号")
        if args.command == "job":
            if job["status"] == "preview":
                job["expires"] = job["created"] + 300
            return job
        if args.command == "recover":
            if job["status"] != "unknown" or job.get("recoverable") is not True:
                raise Error("当前任务没有可恢复的原单")
            return {"id": args.id, **self.api(path + "/recover", {})}
        if args.command == "confirm":
            check_approval(job, args)
            return compact("jobs", self.api(path + "/confirm", {"approved": True}))
        raise Error("未知的任务操作")

    def document(self, args):
        path = self.project + "/doc/" + doc_key(args.kind, args.assets)
        if args.command == "doc":
            return self.api(path)
        value = document_value(args)
        if args.kind in ("review", "cut"):
            fields = {"id", "text", "time"} if args.kind == "review" else {"asset", "start", "end"}
            if not isinstance(value, list) or not all(isinstance(n, dict) and n.keys() >= fields for n in value):
                raise Error("请检查数组元素字段 " + "、".join(sorted(fields)))
        else:
            graph = value.get("graph") if isinstance(value, dict) else None
            if not isinstance(graph, dict) or not all(isinstance(graph.get(k), list) for k in ("cards", "links")):
                raise Error("分镜文档需包含 graph.cards 与 graph.links 数组")
        return self.api(path, {"rev": args.rev, "value": value})

    def saved_rev(self, path, explicit=None):
        rev = self.api(self.project + path)["rev"] if explicit is None else explicit
        if type(rev) is not int or rev <= 0:
            raise Error("请先保存分镜画布" if path == "/doc/board" else "请先保存混音方案")
        return rev

    def batch_request(self, route, action, body):
        try:
            result = self.api(f"{self.project}/{route}/{action}", body, timeout=900)
        except httpx.HTTPError:
            raise Error("批次检查连接中断，未提交生成。可用 batches 查看草稿或预检记录") from None
        if result.get("status") != action:
            raise Error("批次检查回执状态不符，请用 batches 核对原记录")
        if action == "plan":
            result.pop("web_url", None)
            return result
        return self.linked("batch", result)

    def routing(self, args):
        if args.command == "routing-plan":
            body = request_body(args)
            if "plan_token" in body:
                raise Error("规划阶段不使用 plan_token，请提供原始调度条件")
            return self.batch_request("routing", "draft" if args.save else "plan", body)
        if args.from_draft:
            draft = self.linked("batch", self.api(self.project + "/batches/" + args.from_draft), args.from_draft)
            if draft["status"] != "draft" or draft["provider"] != "mixed" or not draft["items"]:
                raise Error("请使用已保存的调度草稿编号")
            body = pick(draft["routing"], "candidates strategy locks max_cents allow_unpriced")
            body.update(rev=draft["rev"], shots=[item["shot"] for item in draft["items"]],
                        plan_token=draft["plan_token"])
        else:
            body = request_body(args)
        if args.plan_token is not None:
            if "plan_token" in body and body["plan_token"] != args.plan_token:
                raise Error("调度计划标识不一致，请重新核对原计划")
            body["plan_token"] = args.plan_token
        if not isinstance(body.get("plan_token"), str) or not re.fullmatch("[a-f0-9]{64}", body["plan_token"]):
            raise Error("预检前请先核对计划，用 --plan-token 指明原计划或 --from-draft 选择已保存的草稿")
        return self.batch_request("routing", "preview", body)

    def batch(self, args):
        path = self.project + "/batches"
        if args.command in ("batch-plan", "batch-preview"):
            if len(args.shot) > 32 or len(set(args.shot)) != len(args.shot) or any(not s.strip() for s in args.shot):
                raise Error("最多选择 32 个镜头，编号不能为空或重复")
            # 明确给出画幅和分辨率时，无须读取全局连接状态。
            model = {} if args.ratio and args.resolution else find(self.api("/api/init")["models"], args.model)
            body = {
                "rev": self.saved_rev("/doc/board", args.rev), "model": args.model, "shots": args.shot,
                "ratio": args.ratio or model.get("default_ratio") or model["ratios"][0],
                "resolution": args.resolution or model.get("default_resolution") or model["resolutions"][0],
            }
            action = "preview" if args.command == "batch-preview" else ("draft" if args.save else "plan")
            return self.batch_request("batches", action, body)
        path += "/" + args.id
        record = self.linked("batch", self.api(path), args.id)
        if args.command == "batch":
            return record
        approval = batch_approval(record, args)
        try:
            return self.linked("batch", self.api(path + "/confirm", approval, timeout=900), args.id)
        except httpx.HTTPError:
            raise Error(f"批次确认连接中断，未重试。请用 batch {args.id} 查询原批次") from None

    def mix(self, args):
        path = self.project + "/mix"
        if args.command == "mix":
            return self.api(path)
        if args.command == "mix-sources":
            return self.api(path + "/sources")
        if args.command == "mix-set":
            value = document_value(args)
            if not isinstance(value, dict) or not isinstance(value.get("video"), str) or not value["video"].strip():
                raise Error("请传入包含 video 的混音方案，只传 value 部分")
            tracks = value.get("tracks", [])
            if not isinstance(tracks, list) or len(tracks) > 16 or not all(
                isinstance(track, dict) and track.keys() >= {"id", "asset", "start", "end"} for track in tracks
            ):
                raise Error("请检查音轨字段，单个方案最多 16 轨")
            return self.api(path, {"rev": args.rev, "value": value})
        rev = self.saved_rev("/mix", args.rev)
        return self.api(path + "/render", {"rev": rev, "name": args.name}, timeout=7500)

    def download(self, path, dest, *, archive=False):
        created = complete = False
        try:
            with self.client.stream("GET", path, headers={"Accept-Encoding": "identity"},
                                    timeout=ARCHIVE_TIMEOUT if archive else 300) as response:
                if response.status_code != 200:
                    check_response(response)
                    raise Error("未取得完整文件")
                length = response.headers.get("content-length")
                if archive and response.headers.get("content-type", "application/zip").split(";")[0] != "application/zip":
                    raise Error("服务未返回项目 ZIP")
                with dest.open("xb") as out:
                    created = True
                    for block in response.iter_bytes(256 * 1024):
                        if archive and out.tell() + len(block) > MAX_ARCHIVE_BYTES:
                            raise Error("项目包超过 8 GiB")
                        out.write(block)
                    size = out.tell()
                    if not size or (length is not None and str(size) != length):
                        raise Error("文件为空或传输不完整")
            complete = True
        finally:
            if created and not complete:
                dest.unlink(missing_ok=True)
        return {"destination": str(dest.absolute()), "bytes": size}

    def export(self, args):
        find(self.api(self.project)["assets"], args.asset)
        return {"asset": args.asset, **self.download("/media/" + args.asset, Path(args.destination))}

    def archive(self, dest):
        if dest.suffix.lower() != ".zip":
            raise Error("项目包目标文件名需以 .zip 结尾")
        if dest.exists():
            raise FileExistsError()
        return {"project": self.pid, **self.download(self.project + "/archive", dest, archive=True)}

    def restore(self, source):
        if source.suffix.lower() != ".zip" or not source.is_file() or not 0 < source.stat().st_size <= MAX_ARCHIVE_BYTES:
            raise Error("请选择非空且不超过 8 GiB 的项目 ZIP")
        with source.open("rb") as stream:
            try:
                return self.api("/api/restore", files={"file": ("project.zip", stream, "application/zip")},
                                timeout=ARCHIVE_TIMEOUT)
            except httpx.HTTPError:
                raise Error("恢复连接中断，未自动重试。请先用 projects 检查是否已创建副本") from None

    def run(self, args):
        cmd, p = args.command, self.project
        if cmd.partition("-")[0] in ("direction", "vision", "selection"):
            return self.agent_record(args)
        if cmd in ("routing-plan", "routing-preview"):
            return self.routing(args)
        if cmd in ("projects", "models", "assets", "events", "jobs", "prompts", "status", "costs", "batches"):
            return self.listing(args)
        if cmd in ("batch-plan", "batch-preview", "batch", "batch-confirm"):
            return self.batch(args)
        if cmd == "continuity":
            return self.api(p + "/continuity")
        if cmd == "quality":
            fields = ("asset", "black_seconds", "freeze_seconds", "silence_seconds")
            body = {k: getattr(args, k) for k in fields if getattr(args, k) is not None}
            return self.api(p + "/quality", body, timeout=1800)
        if cmd in ("mix", "mix-set", "mix-sources", "mix-render"):
            return self.mix(args)
        if cmd == "demo":
            return self.api("/api/demo", {}, timeout=240)
        if cmd == "archive":
            return self.archive(Path(args.destination))
        if cmd == "restore":
            return self.restore(Path(args.source))
        if cmd == "animatic":
            rev = self.saved_rev("/doc/board")
            return self.api(p + "/animatic", {"rev": rev}, timeout=900)
        if cmd == "budget":
            return self.api(p + "/budget")
        if cmd == "remote":
            return self.api("/api/remote", timeout=60)
        if cmd == "new-project":
            return self.api("/api/projects", {"name": args.name})
        if cmd in ("pause", "resume"):
            return self.api(p + "/pause", {"paused": cmd == "pause"})
        if cmd in ("step", "note", "select"):
            return self.api(p + "/event", event_body(args))
        if cmd == "save-prompt":
            body = dict(id=args.id or "", title=args.title, category=args.category, text=content(args))
            return compact("prompts", self.api(p + "/prompts", body))
        if cmd in ("upload", "mix-upload"):
            path = Path(args.source)
            endpoint = "/mix/sources" if cmd == "mix-upload" else "/upload"
            with path.open("rb") as stream:
                return self.api(p + endpoint, files={"file": (path.name, stream)}, timeout=300)
        if cmd == "capture":
            return self.api(p + "/capture", dict(asset=args.asset, time=args.time, role=args.role), timeout=120)
        if cmd == "concat":
            return self.api(p + "/concat", dict(name=args.name, clips=clips(args)), timeout=3600)
        if cmd in ("doc", "doc-set"):
            return self.document(args)
        if cmd == "preview":
            return self.preview(args)
        if cmd in ("job", "confirm", "recover"):
            return self.job(args)
        if cmd == "export":
            return self.export(args)
        raise Error("未知命令")


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs, allow_abbrev=False, add_help=False)
        self.add_argument("-h", "--help", action="help", help="显示本页帮助")

    def error(self, message):
        raise Error(f"参数有误，请用 {self.prog} -h 查看用法。{message[:180]}")


class ApprovalValue(argparse.Action):
    """拒绝重复的上限或次数参数，避免后一个值静默覆盖前一个值。"""
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise Error(f"{option_string} 只能指定一次，请核对授权")
        setattr(namespace, self.dest, values)


def natural(value):
    if not re.fullmatch(r"[0-9]{1,15}", value):
        raise Error("请输入非负整数")
    return int(value)


def threshold(value):
    result = seconds(value)
    if not 0.1 <= result <= 60:
        raise Error("审片阈值应在 0.1 到 60 秒之间")
    return result


def add_text(parser, *, note=False, optional=False, saved=False):
    source = parser.add_mutually_exclusive_group(required=not optional)
    source.add_argument("--note" if note else "--text", help="批注" if note else "正文")
    source.add_argument("--note-file" if note else "--file", metavar="路径", help="UTF-8 文件，传 - 从管道读取")
    if saved:
        source.add_argument("--prompt-id", type=identifier, help="复用当前项目的提示词编号")
    return source


def agent_commands(cmd):
    for area, title in (("direction", "导演方案"), ("vision", "视觉分析报告"), ("selection", "选片报告")):
        listing = cmd(area + "-list", "列出当前项目的" + title)
        if area == "direction":
            listing.add_argument("--limit", type=natural, default=20, help="显示条数")
            listing.add_argument("--offset", type=natural, default=0, help="跳过条数")
        cmd(area, "查看" + title + "及网页链接").add_argument("id", type=identifier, help="记录编号")

    cmd("direction-models", "手动查询本机 Ollama 已安装的模型")
    sub = cmd("direction-create", "保存导演方案。可传 JSON 或用规则导演直接处理剧本文本")
    add_text(sub).add_argument("--script", help="规则导演的 UTF-8 剧本路径，- 从管道读取")
    sub.add_argument("--duration", type=natural, help="配合 --script 使用，整数秒，1–180")
    sub.add_argument("--allow-ollama", action="store_true", help="仅在用户明确选择本机 Ollama 时使用")
    sub = cmd("direction-apply", "将已审阅的导演方案追加到分镜，可附 assignments 数组")
    sub.add_argument("id", type=identifier, help="导演方案编号")
    sub.add_argument("--rev", type=natural, required=True, help="审阅时的分镜画布版本 board_rev")
    add_text(sub, optional=True)

    add_text(cmd("vision-analyze", "按 JSON 请求对比本项目参考图和候选素材，保存视觉报告"))
    add_text(cmd("selection-create", "根据 JSON 中的候选组或已完成批次生成选片报告，不改剪辑"))
    for action, label in (("choices", "保存选片改选，传镜头到素材编号的 JSON 映射"),
                          ("append", "将已审阅的选择追加至剪辑，默认使用已保存的选择")):
        sub = cmd("selection-" + action, label)
        sub.add_argument("id", type=identifier, help="选片报告编号")
        sub.add_argument("--rev", type=natural, required=True,
                         help="审阅时的剪辑序列版本 cut_rev" if action == "append" else "选片报告版本 rev")
        if action == "append":
            sub.add_argument("--selection-rev", type=natural, help="同时核对选片报告版本")
        add_text(sub, optional=action == "append")

    sub = cmd("routing-plan", "按 JSON 中的候选型号和策略逐镜规划，不提交生成")
    add_text(sub)
    sub.add_argument("--save", action="store_true", help="保存只读调度草稿并返回网页链接")
    sub = cmd("routing-preview", "按已核对的调度计划预检，保存待确认批次，不提交生成")
    add_text(sub).add_argument("--from-draft", type=identifier, help="沿用已保存的调度草稿编号和计划标识")
    sub.add_argument("--plan-token", action=ApprovalValue, help="与调度规划结果一致的 plan_token")


def build_parser():
    parser = Parser(prog="director.py", description="镜场代操作 · 连接本机工作台。只有 confirm 和 batch-confirm 会提交模型生成。")
    parser.add_argument("-p", "--project", type=identifier, default="default", help="项目编号，默认 default")
    commands = parser.add_subparsers(dest="command", title="命令", required=True, metavar="命令")

    def cmd(name, desc):
        return commands.add_parser(name, description=desc, help=desc)

    agent_commands(cmd)
    cmd("demo", "新建包含三张原创静帧和八秒动态分镜的离线示例")
    cmd("archive", "导出当前项目，不覆盖已有文件").add_argument("destination", metavar="DEST.zip")
    cmd("restore", "从本地项目包创建独立副本").add_argument("source", metavar="SOURCE.zip")
    cmd("budget", "查看当前项目预算、已占用金额和无报价策略")
    cmd("animatic", "使用最新版已保存的画布渲染静帧预演，不调用模型")
    cmd("continuity", "按已保存分镜检查首尾帧和角色、场景、道具引用")
    sub = cmd("quality", "在本机检查视频黑帧、定格、静音和削波风险")
    sub.add_argument("asset", type=identifier, help="本项目视频编号")
    for key, label, default in (("black", "黑帧", 0.35), ("freeze", "定格", 1.5), ("silence", "静音", 1.0)):
        sub.add_argument(f"--{key}-seconds", type=threshold, help=f"{label}阈值，0.1–60 秒，默认 {default}")
    cmd("mix", "读取混音方案和版本号")
    cmd("mix-sources", "查看可用音频素材")
    cmd("mix-upload", "导入本地音频素材").add_argument("source", help="WAV、MP3、M4A 或 FLAC 文件")
    sub = cmd("mix-set", "按读取到的版本号保存混音方案，只传 value 部分的 JSON")
    sub.add_argument("--rev", type=natural, required=True, help="mix 返回的版本号，首次为 0")
    add_text(sub)
    sub = cmd("mix-render", "从已保存的混音方案在本机导出视频")
    sub.add_argument("name", help="成片名称")
    sub.add_argument("--rev", type=natural, help="指定方案版本号，省略时读取当前版本")
    for name, desc in (
        ("projects", "查看项目"), ("models", "查看模型，指定编号查看参数和价格"),
        ("assets", "查看素材"), ("events", "查看步骤记录，指定序号查看详情"),
        ("jobs", "查看已提交任务"), ("batches", "查看最近的制片批次和各批进度"),
        ("prompts", "查看提示词，指定编号查看原文"),
        ("status", "项目进度、待处理任务和最近步骤"),
    ):
        sub = cmd(name, desc)
        sub.add_argument("--limit", type=natural, default=5 if name == "status" else 50, help="最多显示条数")
        if name not in ("status", "jobs", "projects", "batches"):
            sub.add_argument("target", nargs="?", type=natural if name == "events" else str, help="指定编号查看详情")
        if name in ("models", "assets"):
            sub.add_argument("--kind", choices=("image", "video"), help="素材类型")
        if name in ("prompts", "assets"):
            sub.add_argument("--category", help="分类")
        if name in ("models", "jobs", "batches"):
            sub.add_argument("--provider", help="服务商编号")
        if name == "events":
            sub.add_argument("--after", type=natural, default=0, help="仅查看更大序号的记录")
            sub.add_argument("--stage", choices=STAGES, help="制作阶段")
        if name in ("events", "jobs", "batches"):
            sub.add_argument("--status", help="状态")
    cmd("costs", "按任务状态查看费用预估及账号额度使用次数")
    cmd("remote", "检测自托管 ComfyUI 节点和模型")
    cmd("new-project", "创建新项目").add_argument("name", help="项目名")
    cmd("pause", "暂停接收新的生成任务")
    cmd("resume", "允许接收新任务，不自动提交")
    for name, desc in (
        ("step", "追加制作步骤，相同阶段和标题配合新状态表示进度变化"),
        ("note", "发布批注"), ("select", "记录采用的素材"),
    ):
        sub = cmd(name, desc)
        sub.add_argument("stage", choices=STAGES, help="制作阶段")
        sub.add_argument("title", help="步骤标题")
        sub.add_argument("-i", "--input", action="append", default=[], type=identifier, help="输入素材编号，可重复")
        if name == "select":
            sub.set_defaults(status="采用")
            sub.add_argument("output", nargs="+", type=identifier, help="采用的素材编号")
        else:
            sub.add_argument("-o", "--output", action="append", default=[], type=identifier, help="产物编号，可重复")
        if name == "step":
            sub.add_argument("status", choices=STATES, help="当前状态")
            sub.add_argument("--param", action="append", default=[], help="名称=值，可重复")
            add_text(sub, optional=True)
        if name == "note":
            sub.set_defaults(status="完成")
            add_text(sub)
        else:
            add_text(sub, note=True, optional=True)

    sub = cmd("save-prompt", "保存提示词，新建时省略 --id")
    sub.add_argument("title", help="提示词标题")
    sub.add_argument("--id", type=identifier, help="要更新的编号")
    sub.add_argument("--category", default="我的提示词", help="提示词分类")
    add_text(sub)
    cmd("upload", "导入一份本地图片或视频").add_argument("source", help="本地文件路径")
    sub = cmd("capture", "截取视频静帧")
    sub.add_argument("asset", type=identifier, help="视频编号")
    sub.add_argument("time", type=seconds, help="时间点，秒。传视频时长截取最后一帧")
    sub.add_argument("--role", choices=("save", "first", "last"), default="save", help="截帧、首帧或尾帧")
    sub = cmd("concat", "按顺序剪辑并合成视频")
    sub.add_argument("name", help="成片名称")
    sub.add_argument("--clip", action="append", nargs=3, required=True, metavar=("编号", "入点", "出点"), help="单位秒，可重复")
    sub = cmd("export", "保存本项目素材原件，不覆盖已有文件")
    sub.add_argument("asset", type=identifier, help="素材编号")
    sub.add_argument("destination", help="明确指定目标文件名，含扩展名")
    for name, desc in (("doc", "读取文档与版本号"), ("doc-set", "按读取到的版本保存文档，只传 value 部分的 JSON")):
        sub = cmd(name, desc)
        sub.add_argument("kind", choices=("board", "review", "cut"), help="分镜、审片批注或剪辑序列")
        sub.add_argument("assets", type=identifier, nargs="*", help="审片使用的视频编号，可传一个或两个")
        if name == "doc-set":
            sub.add_argument("--rev", type=natural, required=True, help="doc 返回的版本号，首次为 0")
            add_text(sub)

    sub = cmd("preview", "预检一次生成，使用模型默认值补足缺省参数，不提交生成")
    sub.add_argument("model", help="模型编号")
    sub.add_argument("--ratio", help="画幅比例")
    sub.add_argument("--resolution", help="分辨率")
    sub.add_argument("--duration", type=natural, help="视频时长，秒")
    sub.add_argument("-i", "--input", type=identifier, action="append", default=[], help="依次指定参考图或首尾帧，可重复")
    add_text(sub, saved=True)
    for action, desc in (("batch-plan", "本地检查批次镜头与静态报价，不创建生成任务"),
                         ("batch-preview", "整批预检并保存待确认批次，不提交生成")):
        sub = cmd(action, desc)
        sub.add_argument("model", help="统一使用的型号编号")
        sub.add_argument("--rev", type=natural, help="分镜版本，省略时读取当前已保存版本")
        sub.add_argument("--shot", action="append", default=[], help="镜头卡 ID，可重复指定，不填为全部镜头")
        sub.add_argument("--ratio", help="画幅比例")
        sub.add_argument("--resolution", help="分辨率")
        if action == "batch-plan":
            sub.add_argument("--save", action="store_true", help="保存只读计划并返回网页链接，不可直接确认生成")
    cmd("batch", "查看批次的逐镜参数、费用、原单和结果").add_argument("id", type=identifier, help="批次编号")
    sub = cmd("batch-confirm", "仅在用户已同意整批消耗时执行，可能产生实际费用")
    sub.add_argument("id", type=identifier, help="预检返回的批次编号")
    sub.add_argument("--max-yuan", dest="max_cents", type=yuan_to_cents, action=ApprovalValue, required=True, metavar="金额",
                     help="整批已知报价上限，单位元。仅账号额度、自托管或全未报价时填 0")
    sub.add_argument("--allow-unpriced", action="store_true", help="单独同意本批未报价任务，费用在上限之外")
    sub.add_argument("--codex-quota", type=natural, action=ApprovalValue, metavar="次数", help="明确同意本批使用的 Codex 额度次数")
    for name, desc in (
        ("job", "查看任务或预检单详情"), ("recover", "查询原单或下载结果，不再提交生成"),
        ("confirm", "仅在用户已同意本次消耗时使用。确认一张预检单，可能产生实际费用"),
    ):
        sub = cmd(name, desc)
        sub.add_argument("id", help="工作台返回的完整任务编号")
        if name == "confirm":
            consent = sub.add_mutually_exclusive_group(required=True)
            consent.add_argument("--max-yuan", action=ApprovalValue, help="本次预估人民币费用上限，实际扣费以服务商账单为准")
            consent.add_argument("--codex-quota", action="store_true", help="同意消耗一次本机 Codex 账号额度")
            consent.add_argument("--allow-unpriced", action="store_true", help="同意本次无报价的外部生成，按服务商账单结算")
    return parser


def run(argv=None):
    args = build_parser().parse_args(argv)
    with httpx.Client(base_url=BASE, headers=HEADERS, trust_env=False, follow_redirects=False) as client:
        return Studio(client, args.project).run(args)


def main(argv=None):
    try:
        print(json.dumps(clean(run(argv)), ensure_ascii=False, allow_nan=False))
        return 0
    except Error as exc:
        message = str(exc)
    except httpx.ConnectError:
        message = f"无法连接本机镜场，请确认工作台已在 {BASE} 启动"
    except httpx.HTTPError:
        message = "连接中断或超时，未自动重试。若正在确认任务，请用 job 查询原编号"
    except UnicodeError:
        message = "请使用 UTF-8 编码的文件或管道文本"
    except FileExistsError:
        message = "目标文件已存在，未覆盖"
    except OSError:
        message = "无法读写本地文件，请核对路径、文件权限和磁盘空间"
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        message = "工作台返回的数据或参数格式异常，请核对本机服务版本"
    print(json.dumps({"error": clean(message)}, ensure_ascii=False), file=sys.stderr)
    return 1


if __name__ == "__main__":
    for output in (sys.stdout, sys.stderr):
        output.reconfigure(encoding="utf-8")
    sys.exit(main())
