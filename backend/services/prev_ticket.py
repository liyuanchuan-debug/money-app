"""上期票面（页面同源实时口径）：用当前引擎重算最近若干期「当时那张票」。

## 为什么不用前瞻账本的票面

账本记录是**冻结时**的快照：金额分配规则、预算、倍数都可能已经变了，所以账本里的
「第 N 期票面」与推荐页当时展示的票面会不一致（实测 365 期：账本 51 元 / 重注 32 号
16 元，而页面是 40 元 / 重注 10 号 10 元）。

这里改用与 ``/api/recommend`` **完全相同的引擎与设置**按可用前缀重算，
保证「上期票面」「重注肖」「追号窗口」三个口径同源、自洽。

只读展示：不参与选号、不改金额、不影响倍数与执行建议。
"""

from __future__ import annotations

from datetime import date
from typing import Any, Mapping, Sequence

from services import forward_ledger as FL
from services.mark_six import zodiac_label, zodiac_of

DEFAULT_LOOKBACK = 6


def _zodiac_of(number: int, draw_date: str | None) -> str | None:
    if not draw_date:
        return None
    try:
        animal = zodiac_of(int(number), date.fromisoformat(str(draw_date)[:10]))
    except (TypeError, ValueError):
        return None
    return zodiac_label(animal) if animal else None


def _ticket(prefix: Sequence[Mapping[str, Any]], settings: Mapping[str, Any],
            period: int, draw_date: str | None) -> dict[str, Any] | None:
    """按可用前缀重算该期票面（与 /api/recommend 同引擎、同设置）。"""
    if len(prefix) < 2:
        return None
    try:
        result = FL.hunter_strategy(prefix, settings, period)
    except Exception:  # pragma: no cover - 历史不足等罕见情况
        return None
    if not result:
        return None
    picks = [
        {"number": int(number), "amount": int(amount)}
        for number, amount in zip(result.get("picks") or [], result.get("amounts") or [])
    ]
    if not picks:
        return None
    heavy = max(picks, key=lambda item: (item["amount"], -item["number"]))
    return {
        "period": int(period),
        "picks": picks,
        "heavy": {
            "number": int(heavy["number"]),
            "amount": int(heavy["amount"]),
            "zodiac": _zodiac_of(heavy["number"], draw_date),
        },
        "cost": int(sum(item["amount"] for item in picks)),
        "bet_advice": str(result.get("bet_advice") or ""),
    }


def report(
    rows: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    lookback: int = DEFAULT_LOOKBACK,
) -> dict[str, Any]:
    """返回最近 ``lookback`` 期的票面（最新在前），第 1 条就是「上期票面」。"""
    ordered = sorted(
        (
            {
                "period": int(row["period"]),
                "draw_date": str(row["draw_date"])[:10],
                "special_number": int(row["special_number"]),
            }
            for row in rows
        ),
        key=lambda item: (item["draw_date"], item["period"]),
    )
    if len(ordered) < 3:
        return {"available": False, "reason": "历史不足 3 期", "history": []}

    tickets: list[dict[str, Any]] = []
    last_index = len(ordered) - 1
    for back in range(min(lookback, last_index - 1)):
        index = last_index - back
        row = ordered[index]
        item = _ticket(ordered[:index], settings, row["period"], row["draw_date"])
        if item:
            tickets.append(item)
    if not tickets:
        return {"available": False, "reason": "最近几期都算不出票面", "history": []}
    return {
        "available": True,
        "ticket": tickets[0],
        "history": tickets,
        "note": (
            "用与 /api/recommend 相同的引擎与设置按当期可用前缀重算，"
            "可能与前瞻账本里冻结时的旧金额规则票面不同；只读展示。"
        ),
    }


__all__ = ["DEFAULT_LOOKBACK", "report"]
