"""单挑号（手动摇号）：每期只出一个号，供人工单挑。

**只做人工参考**：不进入票面、不影响倍数、金额与执行建议。

主规则是「**票内遗漏最深的号**」——本期正式票 8 码里遗漏天数最大的那一个。
回看 163 期（第 190–352 期）实测命中 12 次 = 7.36%，是随机 1/49=2.04% 的 3.61×
（z=4.80，前后半段 8.64% / 6.10%，没有随时间衰减）；对照口径：
  · 票内次冷 7/163 = 4.29%（说明「越冷越优先」有梯度，不是极寒整组都灵）；
  · 全池遗漏最深的号 3/163 = 1.84%（只看「最冷」不够，必须是票面挑出来的那两个极寒位）；
  · 旧的「三路信号收敛打分」4/163 = 2.45%（已废弃，只在拿不到票面时兜底）。

这条规则是从既有票面结构里**事后**发现的，仍需前向验证，所以页面必须同时展示
前向命中率；收敛打分、回马枪∩区间等只作为附加说明，不再决定号码。

记录文件 ``backend/data/single_pick.json``（已 gitignore）：每期只能摇一次，
录入开奖后由 ``precision_auto`` 钩子自动结算命中。
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from services import precision_signals as PS
from services.mark_six import ZODIAC_LABELS, zodiac_table

LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "single_pick.json"

WINDOW_LONG = 30
WINDOW_SHORT = 10
TOP_N = 3
STEEP = 25

# 打分权重：交集号最硬（先生成、最窄），票内次之，精准算号每条规则记一次
SCORE_INTERSECTION = 3
SCORE_IN_TICKET = 2
SCORE_PER_RULE = 2
SCORE_OMIT_ACTIVE = 1   # 5–15 天起爆点
SCORE_OMIT_EXTREME = 1  # ≥70 天极寒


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


def _omissions(rows: list[dict[str, Any]]) -> dict[int, int]:
    """以最新一期开奖日为基准的遗漏天数；从未出现过的号按「距最早一期」估算。"""
    if not rows:
        return {n: 0 for n in range(1, 50)}
    ref = date.fromisoformat(rows[-1]["draw_date"])
    oldest = date.fromisoformat(rows[0]["draw_date"])
    last_seen: dict[int, str] = {}
    for row in rows:
        last_seen[row["special_number"]] = row["draw_date"]
    out: dict[int, int] = {}
    for number in range(1, 50):
        if number in last_seen:
            out[number] = max(0, (ref - date.fromisoformat(last_seen[number])).days)
        else:
            out[number] = max(0, (ref - oldest).days + 1)
    return out


def _label_of(rows: list[dict[str, Any]]) -> dict[int, str]:
    """号码 → 生肖中文标签（按最新一期开奖日所属农历年）。"""
    if not rows:
        return {}
    table = zodiac_table(date.fromisoformat(rows[-1]["draw_date"])) or {}
    out: dict[int, str] = {}
    for code, numbers in table.items():
        label = ZODIAC_LABELS.get(code)
        if not label:
            continue
        for number in numbers:
            out[int(number)] = label
    return out


def _pullback_labels(rows: list[dict[str, Any]], label_of: dict[int, str]) -> list[str]:
    """回马枪生肖：近 30 期前 3 减近 10 期前 3（与前端同口径）。"""
    newest_first = list(reversed(rows))
    labels = list(dict.fromkeys(label_of.values()))
    if not labels or len(newest_first) < WINDOW_LONG:
        return []

    def rank(slice_rows: list[dict[str, Any]]) -> list[str]:
        counts: Counter[str] = Counter()
        last_index: dict[str, int] = {}
        for index, row in enumerate(slice_rows):
            label = label_of.get(row["special_number"])
            if not label:
                continue
            counts[label] += 1
            last_index[label] = index
        return sorted(
            labels,
            key=lambda lab: (-counts.get(lab, 0), last_index.get(lab, 999), lab),
        )

    top_long = rank(newest_first[:WINDOW_LONG])[:TOP_N]
    top_short = rank(newest_first[:WINDOW_SHORT])[:TOP_N]
    return [label for label in top_long if label not in top_short]


def _rebound_band(step: int) -> tuple[int, int] | None:
    if step <= -STEEP:
        return (18, 49)
    if step <= -15:
        return (25, 49)
    if step < 15:
        return None
    if step < STEEP:
        return (1, 24)
    return (1, 17)


def build_pick(
    rows: Sequence[Mapping[str, Any]],
    ticket: Sequence[int],
) -> dict[str, Any]:
    """计算本期单挑号与全部候选（纯函数，确定性）。"""
    rows = _normalize(rows)
    if len(rows) < 2:
        return {
            "number": None,
            "score": 0,
            "sources": [],
            "candidates": [],
            "band": None,
            "pullback": [],
            "note": "样本不足两期，无法计算",
        }

    omissions = _omissions(rows)
    label_of = _label_of(rows)
    pullback = _pullback_labels(rows, label_of)
    pullback_numbers = {
        number for number, label in label_of.items() if label in pullback
    }
    step = rows[-1]["special_number"] - rows[-2]["special_number"]
    band = _rebound_band(step)
    intersection = (
        {n for n in pullback_numbers if band[0] <= n <= band[1]} if band else set()
    )

    ticket_set = {int(n) for n in ticket}
    signals = PS.build_signals(rows)

    candidates: dict[int, dict[str, Any]] = {}

    def ensure(number: int) -> dict[str, Any]:
        entry = candidates.setdefault(
            number,
            {"number": number, "score": 0, "sources": [], "rules": [], "omission": None},
        )
        return entry

    for number in ticket_set:
        entry = ensure(number)
        entry["score"] += SCORE_IN_TICKET
        entry["sources"].append("在 8 码票内")

    for number in intersection:
        entry = ensure(number)
        entry["score"] += SCORE_INTERSECTION
        entry["sources"].append("回马枪生肖 ∩ 反弹区间")

    for signal in signals:
        number = int(signal["number"])
        entry = ensure(number)
        rule = str(signal["rule"])
        if rule not in entry["rules"]:
            entry["rules"].append(rule)
            entry["score"] += SCORE_PER_RULE
        entry["sources"].append(f"{rule}：{signal['reason']}")

    for number, entry in candidates.items():
        omit = omissions.get(number, 0)
        entry["omission"] = omit
        if 5 <= omit <= 15:
            entry["score"] += SCORE_OMIT_ACTIVE
            entry["sources"].append(f"遗漏 {omit} 天（起爆点 5–15）")
        elif omit >= 70:
            entry["score"] += SCORE_OMIT_EXTREME
            entry["sources"].append(f"遗漏 {omit} 天（极寒 ≥70）")

    ranked = sorted(
        candidates.values(),
        key=lambda item: (
            -item["score"],
            -len(item["rules"]),
            item["omission"],
            item["number"],
        ),
    )
    if not ranked:
        return {
            "number": None,
            "score": 0,
            "sources": [],
            "candidates": [],
            "band": band,
            "pullback": pullback,
            "note": "本期没有任何候选",
        }

    # 主规则：票内遗漏最深的号（实测 12/163 = 7.36%，3.6× 随机；票内次冷 4.29%）；
    # 票面拿不到时才退回三路收敛打分。
    if ticket_set:
        primary_number = max(ticket_set, key=lambda n: (omissions.get(n, 0), -n))
        best = next(item for item in ranked if item["number"] == primary_number)
        rule = "票内最深遗漏"
        candidates_view = sorted(
            ranked,
            key=lambda item: (
                item["number"] not in ticket_set,
                -int(item["omission"] or 0),
                item["number"],
            ),
        )
    else:
        best = ranked[0]
        rule = "三路收敛（无票面）"
        candidates_view = ranked

    return {
        "number": best["number"],
        "score": best["score"],
        "rule": rule,
        "sources": [f"{rule}：遗漏 {best['omission']} 天", *best["sources"]],
        "candidates": candidates_view[:8],
        "band": band,
        "pullback": pullback,
        "step": step,
        "note": "票内最冷是经验规则（回看 163 期 7.36% vs 随机 2.04%），仍需前向验证",
    }


def production_ticket(
    rows: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
) -> list[int]:
    """本期正式票的 8 码（与 /recommend、前向账本同源）；数据不足时返回空列表。

    ``rows`` 必须是升序；内部复用 ``forward_ledger.hunter_strategy``，
    保证「票内」这一路信号和真实在打的票完全一致。
    """
    from services import forward_ledger as FL

    rows = _normalize(rows)
    if len(rows) < 2:
        return []
    target = max(row["period"] for row in rows) + 1
    try:
        entry = FL.hunter_strategy(rows, settings, target)
    except Exception:
        return []
    if not entry:
        return []
    return [int(number) for number in entry.get("picks") or []]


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


def shake(
    rows: Sequence[Mapping[str, Any]],
    ticket: Sequence[int],
    log: dict[str, Any],
) -> dict[str, Any]:
    """摇一次：每期只允许一次；已摇过则原样返回（幂等）。"""
    rows = _normalize(rows)
    target = max(row["period"] for row in rows) + 1 if rows else None
    for record in log["records"]:
        if int(record["period"]) == target:
            return {**record, "already": True}
    pick = build_pick(rows, ticket)
    record = {
        "period": target,
        "base_period": rows[-1]["period"] if rows else None,
        "frozen_at": datetime.now().isoformat(timespec="seconds"),
        "number": pick["number"],
        "score": pick["score"],
        "rule": pick.get("rule"),
        "sources": pick["sources"],
        "candidates": pick["candidates"],
        "band": pick["band"],
        "pullback": pick["pullback"],
        "actual": None,
        "settled": False,
        "hit": None,
    }
    log["records"].append(record)
    return {**record, "already": False}


def settle(log: dict[str, Any], period: int, actual: int) -> bool:
    changed = False
    for record in log["records"]:
        if int(record["period"]) != int(period):
            continue
        hit = record.get("number") is not None and int(record["number"]) == int(actual)
        if record.get("hit") != hit:
            record["hit"] = hit
            changed = True
        if record.get("actual") != int(actual):
            record["actual"] = int(actual)
            changed = True
        if not record.get("settled"):
            record["settled"] = True
            changed = True
    return changed


def summary(log: dict[str, Any]) -> dict[str, Any]:
    settled = [r for r in log["records"] if r.get("settled") and r.get("number") is not None]
    hits = sum(1 for r in settled if r.get("hit"))
    periods = len(settled)
    return {
        "periods": periods,
        "hits": hits,
        "rate": (hits / periods) if periods else None,
        "baseline": 1 / 49,
        "pending": sum(1 for r in log["records"] if not r.get("settled")),
    }


def report(
    rows: Sequence[Mapping[str, Any]],
    ticket: Sequence[int],
    log: dict[str, Any],
) -> dict[str, Any]:
    rows = _normalize(rows)
    next_period = max((row["period"] for row in rows), default=None)
    target = next_period + 1 if next_period is not None else None
    existing = next(
        (record for record in log["records"] if int(record["period"]) == target),
        None,
    )
    preview = build_pick(rows, ticket) if rows else None
    settled = [r for r in log["records"] if r.get("settled")]
    settled.sort(key=lambda r: int(r["period"]), reverse=True)
    return {
        "next_period": target,
        "picked": existing,
        "preview": preview,
        "stats": summary(log),
        "recent": settled[:10],
    }


__all__ = ["build_pick", "load_log", "report", "save_log", "settle", "shake", "summary"]
