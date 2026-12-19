"""人工加号位：每期手动填 1–3 个号，只记账、不进票面。

用途是给「人脑判断」一个可度量的位置：系统只会检验已有假设，感知不到
「庄家最近在玩什么」这类只能由人给出的判断。把人的判断写进账本，才能
在几十期之后对比「人工命中率」与「系统命中率」，不靠记忆。

约束（与产品口径一致）：
  · 最多 3 个号：主号 6 元 + 备选各 3 元；
  · 单期人工总额 ≤ 12 元 —— 人工位只用来验证判断力，不能覆盖已验证的票面；
  · 每期只能保存一次，开奖后锁定；未开奖前可整期清空重填。

记录文件 ``backend/data/manual_slots.json``（已 gitignore），
开奖录入后由 ``precision_auto`` 钩子自动结算。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "manual_slots.json"

MAX_SLOTS = 3
MAIN_AMOUNT = 6
BACKUP_AMOUNT = 3
TOTAL_MAX = 12
AMOUNT_CHOICES = (MAIN_AMOUNT, BACKUP_AMOUNT)
NUMBER_MIN = 1
NUMBER_MAX = 49
DEFAULT_ODDS = 47


class SlotRejected(ValueError):
    """人工号不合法（号码重复、超额等），由路由转成 400。"""


def _normalize(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = [
        {
            "period": int(row["period"]),
            "draw_date": str(row.get("draw_date") or ""),
            "special_number": int(row["special_number"]),
        }
        for row in rows
    ]
    out.sort(key=lambda row: (row["draw_date"], row["period"]))
    return out


def latest_period(rows: Sequence[Mapping[str, Any]]) -> int | None:
    """已录入的最新一期期号（目标期 = 它 + 1）。"""
    rows = _normalize(rows)
    return max((row["period"] for row in rows), default=None)


def validate_entries(raw: Any) -> list[dict[str, Any]]:
    """校验并归一化人工填写的号码。"""
    if not isinstance(raw, list) or not raw:
        raise SlotRejected("至少填 1 个号")
    if len(raw) > MAX_SLOTS:
        raise SlotRejected(f"最多 {MAX_SLOTS} 个号")
    seen: set[int] = set()
    entries: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise SlotRejected("号位格式不正确")
        try:
            number = int(item.get("number"))
        except (TypeError, ValueError):
            raise SlotRejected("号码必须是 1–49 的整数")
        if not NUMBER_MIN <= number <= NUMBER_MAX:
            raise SlotRejected(f"号码越界：{number}")
        if number in seen:
            raise SlotRejected(f"号码重复：{number:02d}")
        seen.add(number)
        try:
            amount = int(item.get("amount") or (MAIN_AMOUNT if index == 0 else BACKUP_AMOUNT))
        except (TypeError, ValueError):
            raise SlotRejected("金额必须是整数")
        if amount not in AMOUNT_CHOICES:
            raise SlotRejected(f"金额只能是 {MAIN_AMOUNT} 或 {BACKUP_AMOUNT} 元")
        entries.append({
            "number": number,
            "amount": amount,
            "note": str(item.get("note") or "").strip()[:60],
        })
    total = sum(entry["amount"] for entry in entries)
    if total > TOTAL_MAX:
        raise SlotRejected(f"单期人工总额不能超过 {TOTAL_MAX} 元（当前 {total} 元）")
    return entries


def load_log(path: Path = LOG_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"records": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"records": []}
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        return {"records": []}
    return data


def save_log(log: dict[str, Any], path: Path = LOG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def target_of(rows: Sequence[Mapping[str, Any]]) -> int | None:
    latest = latest_period(rows)
    return latest + 1 if latest is not None else None


def save_entries(
    rows: Sequence[Mapping[str, Any]],
    entries: list[dict[str, Any]],
    log: dict[str, Any],
) -> dict[str, Any]:
    """保存本期人工号；每期只能保存一次（重复保存返回已有记录）。"""
    rows = _normalize(rows)
    target = target_of(rows)
    if target is None:
        raise SlotRejected("数据不足：至少需要 1 期开奖")
    for record in log["records"]:
        if int(record["period"]) == target:
            return {**record, "already": True}
    record = {
        "period": target,
        "base_period": rows[-1]["period"],
        "frozen_at": datetime.now().isoformat(timespec="seconds"),
        "entries": entries,
        "total": sum(entry["amount"] for entry in entries),
        "actual": None,
        "settled": False,
        "hit": None,
        "hits": [],
        "payout": None,
        "net": None,
    }
    log["records"].append(record)
    return {**record, "already": False}


def reset_period(rows: Sequence[Mapping[str, Any]], log: dict[str, Any]) -> bool:
    """清空本期尚未结算的人工号（开奖前可重填）。"""
    target = target_of(rows)
    if target is None:
        return False
    keep = [
        record
        for record in log["records"]
        if not (int(record["period"]) == target and not record.get("settled"))
    ]
    if len(keep) == len(log["records"]):
        return False
    log["records"] = keep
    return True


def settle(
    log: dict[str, Any],
    period: int,
    actual: int,
    odds: int = DEFAULT_ODDS,
) -> bool:
    """用实开结算某一期人工号；返回是否有变化。"""
    changed = False
    for record in log["records"]:
        if int(record["period"]) != int(period):
            continue
        entries = record.get("entries") or []
        hits = [
            f"{int(entry['number']):02d}"
            for entry in entries
            if int(entry["number"]) == int(actual)
        ]
        payout = sum(
            int(entry["amount"]) * odds
            for entry in entries
            if int(entry["number"]) == int(actual)
        )
        total = int(record.get("total") or sum(int(e["amount"]) for e in entries))
        net = payout - total
        if record.get("hits") != hits:
            record["hits"] = hits
            changed = True
        if record.get("payout") != payout:
            record["payout"] = payout
            changed = True
        if record.get("net") != net:
            record["net"] = net
            changed = True
        if record.get("hit") != bool(hits):
            record["hit"] = bool(hits)
            changed = True
        if record.get("actual") != int(actual):
            record["actual"] = int(actual)
            changed = True
        if not record.get("settled"):
            record["settled"] = True
            changed = True
    return changed


def summary(log: dict[str, Any]) -> dict[str, Any]:
    """按「号」统计（不是按期），与随机 1/49 直接可比。"""
    settled = [r for r in log["records"] if r.get("settled")]
    codes = 0
    hits = 0
    stake = 0
    payout = 0
    period_hits = 0
    for record in settled:
        entries = record.get("entries") or []
        codes += len(entries)
        stake += int(record.get("total") or sum(int(e["amount"]) for e in entries))
        hits += len(record.get("hits") or [])
        payout += int(record.get("payout") or 0)
        if record.get("hit"):
            period_hits += 1
    return {
        "periods": len(settled),
        "codes": codes,
        "hits": hits,
        "rate": (hits / codes) if codes else None,
        "baseline": 1 / 49,
        "stake": stake,
        "payout": payout,
        "net": payout - stake,
        "roi": ((payout - stake) / stake) if stake else None,
        "period_hits": period_hits,
        "pending": sum(1 for r in log["records"] if not r.get("settled")),
    }


def report(
    rows: Sequence[Mapping[str, Any]],
    log: dict[str, Any],
    odds: int = DEFAULT_ODDS,
) -> dict[str, Any]:
    target = target_of(rows)
    picked = next(
        (record for record in log["records"] if int(record["period"]) == target),
        None,
    )
    recent = [r for r in log["records"] if r.get("settled")]
    recent.sort(key=lambda r: int(r["period"]), reverse=True)
    return {
        "next_period": target,
        "picked": picked,
        "stats": summary(log),
        "recent": recent[:10],
        "limits": {
            "max_slots": MAX_SLOTS,
            "main_amount": MAIN_AMOUNT,
            "backup_amount": BACKUP_AMOUNT,
            "total_max": TOTAL_MAX,
            "odds": odds,
        },
    }


__all__ = [
    "SlotRejected",
    "latest_period",
    "load_log",
    "report",
    "reset_period",
    "save_entries",
    "save_log",
    "settle",
    "summary",
    "target_of",
    "validate_entries",
]
