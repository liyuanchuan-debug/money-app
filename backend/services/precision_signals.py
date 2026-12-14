"""精准算号（实验）：两条固定规则的候选号 + 自动前向记录。

**只做展示与前向统计**：不参与选号、不进入票面、不影响倍数与执行建议。

两条规则都是「事前可复现」的，不允许事后挑号：
  1. 连环号：近 30 期里**正好出现 2 次**的号，取两次间隔最短的那个；
     依据是用户观察到的「13 连开两次后又来一次」。
  2. 差值平移：本期步长 |Δ| ≥ 20 时，回看 120 期内**同方向、幅度差 ≤1** 的
     上一次步长 Δ′，预测落点 = 本期号 + Δ′（越界则不预测）；
     依据是用户观察到的「42→14 的 −28 复现成 46→18」。

记录文件放在 ``backend/data/``（已被 .gitignore 忽略），每录入一期开奖，
后台任务会先结算上一期、再冻结下一期，无需手动操作。
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

WINDOW_REPEAT = 30
MIN_STEP = 20
STEP_LOOKBACK = 120
RULE_REPEAT = "连环号"
RULE_STEP = "差值平移"

LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "precision_signals.json"


def _normalize(draws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [
        {
            "period": int(draw["period"]),
            "draw_date": str(draw.get("draw_date") or ""),
            "special_number": int(draw["special_number"]),
        }
        for draw in draws
    ]
    rows.sort(key=lambda row: (row["draw_date"], row["period"]))
    return rows


def build_signals(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按固定规则生成本期候选（rows 为按时间升序的历史开奖）。"""
    if len(rows) < WINDOW_REPEAT + 1:
        return []
    periods = [row["period"] for row in rows]
    nums = [row["special_number"] for row in rows]
    signals: list[dict[str, Any]] = []

    # ── 规则 1：近 30 期正好出现 2 次的号，取间隔最短
    window = nums[-WINDOW_REPEAT:]
    counts = Counter(window)
    picked: tuple[int, int, int, int, int] | None = None
    for number, count in counts.items():
        if count != 2:
            continue
        hits = [i for i, value in enumerate(window) if value == number]
        gap = hits[1] - hits[0]
        candidate = (gap, -hits[1], number, hits[0], hits[1])
        if picked is None or candidate < picked:
            picked = candidate
    if picked is not None:
        gap, _, number, first, second = picked
        signals.append({
            "rule": RULE_REPEAT,
            "number": number,
            "reason": (
                f"近{WINDOW_REPEAT}期出现2次：第{periods[-WINDOW_REPEAT + first]}、"
                f"第{periods[-WINDOW_REPEAT + second]}期，间隔{gap}期"
            ),
        })

    # ── 规则 2：本期步长较大时，找上一次同向等幅步长平移
    if len(nums) >= 2:
        delta = nums[-1] - nums[-2]
        if abs(delta) >= MIN_STEP:
            for back in range(2, min(len(nums), STEP_LOOKBACK + 2)):
                prev_delta = nums[-back] - nums[-back - 1]
                if (
                    abs(prev_delta) >= MIN_STEP
                    and (prev_delta > 0) == (delta > 0)
                    and abs(abs(prev_delta) - abs(delta)) <= 1
                ):
                    landing = nums[-1] + prev_delta
                    if 1 <= landing <= 49:
                        signals.append({
                            "rule": RULE_STEP,
                            "number": landing,
                            "reason": (
                                f"本期步长{delta:+d}，第{periods[-back]}期同向等幅"
                                f"{prev_delta:+d}，{nums[-1]:02d}{prev_delta:+d}={landing:02d}"
                            ),
                        })
                    break

    return signals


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


def freeze_next(rows: list[dict[str, Any]], log: dict[str, Any]) -> int | None:
    """把「下一期」的候选冻结进日志（幂等；已有该期记录就跳过）。"""
    if not rows:
        return None
    target = max(row["period"] for row in rows) + 1
    if any(int(record["period"]) == target for record in log["records"]):
        return None
    signals = build_signals(rows)
    log["records"].append({
        "period": target,
        "base_period": rows[-1]["period"],
        "frozen_at": datetime.now().isoformat(timespec="seconds"),
        "signals": signals,
        "settled": False,
        "actual": None,
    })
    return target


def settle(log: dict[str, Any], period: int, actual: int) -> bool:
    """结算某期：命中标记按实际开奖号重算（支持事后纠正）。"""
    changed = False
    for record in log["records"]:
        if int(record["period"]) != int(period):
            continue
        for signal in record.get("signals") or []:
            hit = int(signal["number"]) == int(actual)
            if signal.get("hit") != hit:
                signal["hit"] = hit
                changed = True
        if record.get("actual") != int(actual):
            record["actual"] = int(actual)
            changed = True
        if not record.get("settled"):
            record["settled"] = True
            changed = True
    return changed


def summary(log: dict[str, Any]) -> dict[str, Any]:
    stats: dict[str, dict[str, int]] = {}
    periods = 0
    period_hits = 0
    for record in log["records"]:
        signals = record.get("signals") or []
        if not record.get("settled") or not signals:
            continue
        periods += 1
        any_hit = False
        for signal in signals:
            bucket = stats.setdefault(signal["rule"], {"attempts": 0, "hits": 0})
            bucket["attempts"] += 1
            if signal.get("hit"):
                bucket["hits"] += 1
                any_hit = True
        if any_hit:
            period_hits += 1
    rules = [
        {
            "rule": name,
            "attempts": value["attempts"],
            "hits": value["hits"],
            "rate": (value["hits"] / value["attempts"]) if value["attempts"] else None,
        }
        for name, value in sorted(stats.items())
    ]
    return {
        "periods": periods,
        "period_hits": period_hits,
        "period_rate": (period_hits / periods) if periods else None,
        "rules": rules,
    }


def report(rows: list[dict[str, Any]], log: dict[str, Any], recent: int = 10) -> dict[str, Any]:
    """给接口用的完整视图：下一期候选 + 规则统计 + 最近结算明细。"""
    rows = _normalize(rows)
    next_period = (max(row["period"] for row in rows) + 1) if rows else None
    settled = [record for record in log["records"] if record.get("settled")]
    settled.sort(key=lambda record: int(record["period"]), reverse=True)
    return {
        "next_period": next_period,
        "signals": build_signals(rows),
        "stats": summary(log),
        "recent": settled[:recent],
        "rules": {
            "repeat_window": WINDOW_REPEAT,
            "min_step": MIN_STEP,
            "step_lookback": STEP_LOOKBACK,
        },
    }


__all__ = [
    "build_signals",
    "freeze_next",
    "load_log",
    "report",
    "save_log",
    "settle",
    "summary",
]
