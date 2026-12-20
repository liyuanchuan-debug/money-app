"""规律信号「综合前 3」的前向记账：冻结、结算、统计。

**只记账**：不参与选号、不改金额、不影响倍数与执行建议。

口径固定，避免「页面一套、记账一套」：

- **候选**：``signal_scan.report`` 的 ``top_nodead`` —— 排除 21–69 死区后的综合前 3，
  与页面完全同源，只取号不看票；
- **冻结时点**：下一期开奖前写死。两个触发点都幂等（谁先到谁写）：
  录入开奖的后台钩子 ``precision_auto``，以及打开面板时的 ``GET /api/pick/signals``；
- **基准**：按实际候选个数 / 49（3 码 = 6.12%，不足 3 码按实际算），
  所以「全期无信号」不会把命中率抬高；
- **结算**：开奖录入后按实际特码打勾，已结算记录永不回改；
  钩子漏跑时，面板请求会按现有开奖把欠的期补齐。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from services import signal_scan as SS

LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "scan_ledger.json"

RECENT_N = 6


def _records(log: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = log.get("records")
    return records if isinstance(records, list) else []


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


def _settle_one(record: dict[str, Any], actual: int) -> bool:
    """给一条记录打结算标记；已结算的返回 False（永不回改）。"""
    if record.get("settled"):
        return False
    numbers = [int(n) for n in record.get("numbers") or []]
    record["actual"] = int(actual)
    record["settled"] = True
    record["hit"] = int(actual) in numbers
    return True


def settle(log: dict[str, Any], period: int, actual: int) -> bool:
    """结算指定期号（录入开奖后调用）。返回是否有改动。"""
    changed = False
    for record in _records(log):
        if int(record.get("period") or 0) != int(period):
            continue
        changed = _settle_one(record, actual) or changed
    return changed


def settle_from_rows(log: dict[str, Any], rows: Sequence[Mapping[str, Any]]) -> bool:
    """按现有开奖把「已开奖但没结算」的期全部补上（防钩子漏跑）。"""
    actual_of = {int(row["period"]): int(row["special_number"]) for row in rows}
    changed = False
    for record in _records(log):
        period = int(record.get("period") or 0)
        if record.get("settled") or period not in actual_of:
            continue
        changed = _settle_one(record, actual_of[period]) or changed
    return changed


def freeze_next(
    rows: Sequence[Mapping[str, Any]],
    log: dict[str, Any],
    scan: Mapping[str, Any] | None = None,
) -> int | None:
    """把下一期的综合前 3 写死进账本；同一期只写一次。返回新冻结的期号。"""
    if not rows:
        return None
    target = int(rows[-1]["period"]) + 1
    if any(int(record.get("period") or 0) == target for record in _records(log)):
        return None
    if scan is None:
        scan = SS.report(list(rows))
    top = list(scan.get("top_nodead") or [])
    _records(log).append(
        {
            "period": target,
            "frozen_after": int(rows[-1]["period"]),
            "frozen_at": datetime.now().isoformat(timespec="seconds"),
            "numbers": [int(row["number"]) for row in top],
            "scores": {str(row["number"]): row.get("score") for row in top},
            "signals": {
                str(row["number"]): list(row.get("signals") or [])[:5] for row in top
            },
            "actual": None,
            "settled": False,
            "hit": None,
        }
    )
    return target


def summary(log: Mapping[str, Any]) -> dict[str, Any]:
    """已结算记录的命中率 / 覆盖率基准 / 倍数 / z，以及待结算与最近几期。"""
    records = _records(log)
    settled = [r for r in records if r.get("settled") and r.get("numbers")]
    periods = len(settled)
    hits = sum(1 for record in settled if record.get("hit"))
    cover = (
        sum(len(record.get("numbers") or []) / 49.0 for record in settled) / periods
        if periods
        else 0.0
    )
    rate = hits / periods if periods else None
    se = (cover * (1 - cover) / periods) ** 0.5 if periods and cover else 0.0
    ordered = sorted(records, key=lambda record: int(record.get("period") or 0), reverse=True)
    return {
        "periods": periods,
        "hits": hits,
        "rate": rate,
        "base": round(cover, 4),
        "lift": round(rate / cover, 2) if periods and cover and rate is not None else None,
        "z": round((rate - cover) / se, 2) if se and rate is not None else None,
        "pending": sum(1 for record in records if not record.get("settled")),
        "empty": sum(1 for record in records if record.get("settled") and not record.get("numbers")),
        "recent": [
            {
                "period": int(record.get("period") or 0),
                "numbers": [int(n) for n in record.get("numbers") or []],
                "actual": record.get("actual"),
                "hit": record.get("hit"),
                "settled": bool(record.get("settled")),
            }
            for record in ordered[:RECENT_N]
        ],
    }


def report(
    rows: Sequence[Mapping[str, Any]],
    ticket: Sequence[int] | None = None,
) -> dict[str, Any]:
    """扫描结果 + 前向记账（先补结算、再冻结下一期、最后返回统计）。

    每次打开面板都会跑到这里，所以「每期自动记录」不需要额外的定时任务。
    """
    scan = SS.report(list(rows), list(ticket or []))
    log = load_log()
    dirty = settle_from_rows(log, rows)
    if freeze_next(rows, log, scan) is not None:
        dirty = True
    if dirty:
        save_log(log)
    scan["forward"] = summary(log)
    return scan


__all__ = [
    "LOG_PATH",
    "freeze_next",
    "load_log",
    "report",
    "save_log",
    "settle",
    "settle_from_rows",
    "summary",
]
