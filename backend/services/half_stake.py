"""1.5× 半注期专用选号：趋势 + 热尾 3 分层取号。

背景（221 期 aggro 8 码回测）：
  · 1.5× 档沿用原口径：150 期 22 中、净 +130，基本打平；
  · 改用「上一步方向 + 近 30 期最热 3 个尾」分层取号：31 中、净 +3059；
  · 冷尾 3 尾的反面对照只有 20 中、净 −1530，说明热尾不是随机筛选；
  · 5× 档复用同一套会剔掉极寒重炮（5× 从 19 中掉到 11 中、净少约 8000），
    因此本模块**只允许 1.5× 档调用**，5× 与其它档一律走原引擎。

分层顺序（先严后松，每层都按原遗漏优先级排序）：
  ① 热尾 3 尾 ∧ 上一步方向 ② 热尾 3 尾 ③ 热尾扩到 6 尾 ④ 全部号码。
配额仍是 5 活跃（0–20 天）+ 3 极寒（≥70 天），21–69 天禁区由分组天然排除。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

HOT_TAIL_COUNT = 3
WIDE_TAIL_COUNT = 6
ACTIVE_MAX_DAYS = 20
EXTREME_MIN_DAYS = 70
ACTIVE_QUOTA = 5
EXTREME_QUOTA = 3
TARGET_CODES = 8


def _fill(pool: Sequence[int], want: int, layers, latest_number: int) -> list[int]:
    """按层级从 pool 取 want 个号；同层内保持 pool 原有优先级。"""
    chosen: list[int] = []
    used: set[int] = set()
    for tails, direction in layers:
        for number in pool:
            if len(chosen) >= want:
                return chosen
            if number in used or number % 10 not in tails:
                continue
            if direction is True and number <= latest_number:
                continue
            if direction is False and number >= latest_number:
                continue
            chosen.append(number)
            used.add(number)
    return chosen


def select_trend_hot_tail(
    days: Mapping[int, int],
    latest_number: int,
    previous_numbers: Sequence[int],
    tail_heat: Mapping[int, int] | None,
    selector: Any,
    base_selection: Mapping[str, Any],
    band: tuple[int, int] | None = None,
) -> dict[str, Any] | None:
    """返回 1.5× 档的新票面；凑不满 8 码时返回 None（由调用方回退原票）。

    ``band``：可选的号码区间硬限（含端点）。只给前向影子票的「向上反弹限池」
    变体使用，默认 None = 生产行为，一字不变。
    """
    counts = {tail: int((tail_heat or {}).get(tail, 0)) for tail in range(10)}
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    hot = {tail for tail, _ in ranked[:HOT_TAIL_COUNT]}
    wide = {tail for tail, _ in ranked[:WIDE_TAIL_COUNT]}
    previous = int(previous_numbers[0]) if previous_numbers else int(latest_number)
    up = int(latest_number) > previous

    layers = [(hot, up), (hot, None), (wide, None), (set(range(10)), None)]
    active = [n for n in range(1, 50) if 0 <= int(days.get(n, 9999)) <= ACTIVE_MAX_DAYS]
    warm = [n for n in range(1, 50) if int(days.get(n, 0)) >= EXTREME_MIN_DAYS]
    if band is not None:
        low, high = band
        active = [n for n in active if low <= n <= high]
        warm = [n for n in warm if low <= n <= high]
    active.sort(key=lambda n: (
        selector._trend_penalty(n),
        selector._active_order(n)[0],
        -counts[n % 10],
        n,
    ))
    warm.sort(key=lambda n: (selector._trend_penalty(n), n))

    active_pool = _fill(active, ACTIVE_QUOTA, layers, int(latest_number))
    warm_pool = _fill(warm, EXTREME_QUOTA, layers, int(latest_number))
    used = set(active_pool) | set(warm_pool)
    for number in active + warm:
        if len(active_pool) + len(warm_pool) >= TARGET_CODES:
            break
        if number not in used:
            active_pool.append(number)
            used.add(number)

    final_codes = sorted(active_pool + warm_pool)
    if len(final_codes) != TARGET_CODES:
        return None
    if any(21 <= int(days.get(n, 0)) <= 69 for n in final_codes):
        return None
    # 池归属按遗漏天数还原：0–20 天归活跃，≥70 天归极寒，避免下游把极寒号当温号展示。
    return {
        "final_codes": final_codes,
        "active_pool": [n for n in final_codes if int(days.get(n, 9999)) <= ACTIVE_MAX_DAYS],
        "warm_pool": [],
        "extreme_pool": [n for n in final_codes if int(days.get(n, 0)) >= EXTREME_MIN_DAYS],
        "banned_codes": list(base_selection.get("banned_codes") or []),
        "strategy": base_selection.get("strategy"),
        "strategy_display": base_selection.get("strategy_display"),
    }
