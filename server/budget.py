"""按项目核对云端报价。确认单进入队列就是占用，不另建易与任务状态脱节的扣减记录。"""

from decimal import Decimal, ROUND_CEILING
import json

from . import logbook, store


# 无报价的云端模型仍然受管。只按服务类型豁免自托管工作流与账号额度。
EXEMPT = ("comfyui", "codex_local")
_MAX_CENTS = 10_000_000_000  # 与项目预算接口一致，单位为分


def _valid(limit_cents, block_unpriced):
    if limit_cents is not None and (type(limit_cents) is not int or not 0 <= limit_cents <= _MAX_CENTS):
        raise ValueError("项目预算应为 0 至 100 亿分之间的整数，或留空取消限额")
    if type(block_unpriced) is not bool:
        raise ValueError("请选择是否拦截未报价的云端任务")


def _cents(price):
    if price is None:
        return None
    if type(price) not in (int, float):
        raise ValueError("云端报价无效，请重新核对")
    amount = Decimal(str(price))
    if not amount.is_finite() or amount < 0 or amount > Decimal(_MAX_CENTS) / 100:
        raise ValueError("云端报价无效，请重新核对")
    return int((amount * 100).to_integral_value(rounding=ROUND_CEILING))


def _money(cents):
    return f"¥{Decimal(cents) / 100:.2f}"


def _read(db, pid):
    if not db.execute("select 1 from projects where id=?", (pid,)).fetchone():
        raise ValueError("找不到对应的项目")
    row = db.execute("select val from prefs where key=?", ("budget:" + pid,)).fetchone()
    limit, block = None, False
    if row:
        try:
            pref = json.loads(row["val"])
            limit, block = pref["limit_cents"], pref["block_unpriced"]
            _valid(limit, block)
        except (ValueError, TypeError, KeyError):
            raise ValueError("项目预算配置无效，请重新保存预算") from None
    # 旧任务没有明确的提交前失败标记，失败也按可能已发送处理。
    rows = db.execute("""
        select price, count(*) as n from jobs
        where project=? and provider not in (?, ?) and status!='preview'
          and (status!='failed' or coalesce(json_extract(spec, '$._unsent'),0)!=1)
        group by price
    """, (pid, *EXEMPT))
    used = quoted = unpriced = 0
    for row in rows:
        cents = _cents(row["price"])
        if cents is None:
            unpriced += row["n"]
        else:
            quoted += row["n"]
            used += cents * row["n"]
    return dict(limit_cents=limit, block_unpriced=block, used_cents=used,
                remaining_cents=None if limit is None else limit - used,
                quoted_count=quoted, unpriced_count=unpriced)


def read(pid: str) -> dict:
    with store.db() as db:
        db.execute("begin")
        return _read(db, pid)


def set_limit(pid: str, limit_cents: int | None, block_unpriced: bool, actor: str) -> dict:
    _valid(limit_cents, block_unpriced)
    settings = dict(limit_cents=limit_cents, block_unpriced=block_unpriced)
    with store.db() as db:
        db.execute("begin immediate")
        db.execute("insert or replace into prefs(key, val) values(?, ?)",
                   ("budget:" + pid, store.js(settings)))
        result = _read(db, pid)
        logbook.emit(pid, actor, "生成", "更新项目云端预算", "按任务报价估算，实扣以平台账单为准。",
                     params={"报价上限": "不限" if limit_cents is None else _money(limit_cents),
                             "未报价任务": "拦截" if block_unpriced else "允许"}, connection=db)
        return result


def check(db, pid: str, provider: str, price, *, reserved=False) -> str:
    """读调用者的同一事务。预检和确认尚未占用，执行前复核时已在队列中占用。"""
    if provider in EXEMPT:
        return ""
    cents = _cents(price)
    snapshot = _read(db, pid)
    if cents is None:
        if snapshot["block_unpriced"]:
            raise ValueError("项目预算已拦截未报价的云端任务。请改选有报价的模型，或在任务队列中调整预算。")
        if snapshot["limit_cents"] is None:
            return "本次没有报价，费用另计，实扣以平台账单为准。"
        return "本次没有报价，不计入额度，实际费用可能超出项目预算。"
    remaining = snapshot["remaining_cents"]
    if remaining is None:
        return ""
    available = remaining + (cents if reserved else 0)
    if cents > available:
        raise ValueError(f"超出项目云端预算。本次报价 {_money(cents)}，剩余可用 {_money(max(0, available))}。请在任务队列中核对预算。")
    return f"项目云端报价上限 {_money(snapshot['limit_cents'])}，确认后预计剩余 {_money(available - cents)}。"
