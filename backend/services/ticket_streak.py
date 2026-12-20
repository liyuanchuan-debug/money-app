"""票面号码的「连推期数」：当前票面的号已经连续出现在票面多少期（含本期）。

实现方式：从最新一期往前重算票面（与 /api/recommend、前向账本同一引擎
``single_pick.production_ticket``），只算到某个号第一次掉出票面为止，
最多回溯 ``MAX_LOOKBACK`` 期。

只读展示：不参与选号、不改金额、不影响倍数与执行建议。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence

from services import single_pick

MAX_LOOKBACK = 12

# 每期票面重算约几十毫秒，缓存一次结果避免同一期反复算
_CACHE: dict[tuple, dict[int, int]] = {}

_SETTING_KEYS = (
    "strategy",
    "pick_count",
    "total_amount",
    "amount_unit",
    "mode",
    "odds",
    "small_max",
    "normal_max",
)


def _settings_key(settings: Mapping[str, Any]) -> str:
    keep = {key: settings.get(key) for key in _SETTING_KEYS}
    blob = json.dumps(keep, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def streaks(
    rows: Sequence[Mapping[str, Any]], settings: Mapping[str, Any]
) -> dict[int, int]:
    """返回 ``{号码: 连推期数}``，只包含本期票面里的号；1 表示本期首次推。"""
    if len(rows) < 2:
        return {}
    key = (len(rows), int(rows[-1]["period"]), _settings_key(settings))
    if key in _CACHE:
        return _CACHE[key]

    ticket = [int(n) for n in single_pick.production_ticket(rows, settings)]
    if not ticket:
        _CACHE[key] = {}
        return {}
    streak = {number: 1 for number in ticket}
    alive = set(ticket)

    for back in range(1, MAX_LOOKBACK + 1):
        cut = len(rows) - back
        if cut < 2:
            break
        prev = {int(n) for n in single_pick.production_ticket(rows[:cut], settings)}
        if not prev:
            break
        # 掉出上一期票面的号，连推到此为止；仍在的号继续累计
        alive = {number for number in alive if number in prev}
        if not alive:
            break
        for number in alive:
            streak[number] += 1

    _CACHE[key] = streak
    return streak


def report(
    rows: Sequence[Mapping[str, Any]], settings: Mapping[str, Any]
) -> dict[str, Any]:
    streak = streaks(rows, settings)
    return {
        "target_period": int(rows[-1]["period"]) + 1 if rows else None,
        "streaks": {str(number): int(value) for number, value in sorted(streak.items())},
        "max": max(streak.values()) if streak else 0,
        "lookback": MAX_LOOKBACK,
        "note": (
            "连推期数含本期；最多回溯 12 期，超过 12 期按 12 显示。"
            "只读展示，不参与选号、不改金额。"
        ),
    }


__all__ = ["MAX_LOOKBACK", "report", "streaks"]
