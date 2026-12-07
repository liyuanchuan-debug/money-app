"""主线买入法：双极轮动过滤阵型。

本模块与现有五铁律推荐完全独立，只提供确定性的 8 码选号纯函数。
"""

from __future__ import annotations


def generate_8_codes(
    omission_data: dict[int, int],
    last_win_num: int | None = None,
) -> dict[str, list[int]]:
    """按活跃主攻 6 个、极寒防守 2 个生成 8 码。

    遗漏 40–79 天的死水号绝不进入候选；两个池不足时，依次使用
    25<遗漏<40 的剩余温号补位。相同输入必定返回相同结果。
    """
    try:
        days = {number: int(omission_data[number]) for number in range(1, 50)}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("omission_data 必须包含 1–49 的完整遗漏天数") from exc
    if any(value < 0 for value in days.values()):
        raise ValueError("遗漏天数不能为负数")
    if last_win_num is not None and not 1 <= int(last_win_num) <= 49:
        raise ValueError("last_win_num 必须在 1–49 之间")

    used: set[int] = set()
    warm_fallback = [
        number for number in range(1, 50)
        if 25 < days[number] < 40
    ]

    def fill_warm(pool: list[int], target: int) -> None:
        """用尚未入选的温号补足指定池，绝不重复使用号码。"""
        for number in warm_fallback:
            if len(pool) >= target:
                break
            if number in used:
                continue
            pool.append(number)
            used.add(number)

    # 极寒防守：同肖（相差 12）或同尾优先，其余按遗漏最大、号码最小排序。
    def extreme_order(number: int) -> tuple[int, int, int]:
        matched = bool(
            last_win_num is not None
            and (
                abs(number - int(last_win_num)) % 12 == 0
                or number % 10 == int(last_win_num) % 10
            )
        )
        return (0 if matched else 1, -days[number], number)

    extreme_candidates = sorted(
        (number for number in range(1, 50) if days[number] >= 80),
        key=extreme_order,
    )
    extreme_pool = extreme_candidates[:2]
    used.update(extreme_pool)
    fill_warm(extreme_pool, 2)

    # 活跃主攻：黄金起爆点 5–15 天优先，其次 0–4 天热号，最后 16–25 天温号。
    def active_order(number: int) -> tuple[int, int]:
        value = days[number]
        if 5 <= value <= 15:
            rank = 0
        elif 0 <= value < 5:
            rank = 1
        else:
            rank = 2
        return (rank, number)

    active_candidates = sorted(
        (number for number in range(1, 50) if days[number] <= 25),
        key=active_order,
    )
    active_pool = active_candidates[:6]
    used.update(active_pool)
    fill_warm(active_pool, 6)

    if len(active_pool) != 6 or len(extreme_pool) != 2:
        raise ValueError("排除 40–79 天死水区后，合法号码不足 8 个")

    return {
        "active_pool": sorted(active_pool),
        "extreme_pool": sorted(extreme_pool),
        "final_8_codes": sorted([*active_pool, *extreme_pool]),
    }
