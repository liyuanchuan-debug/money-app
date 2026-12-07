"""纯本地、确定性的财富密码规则引擎。

选号、三类池动态配额、生肖上限、档位和理由均由此模块统一生成；
不读取 API Key、不访问网络、不使用随机数或当前时间。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Callable

from services.pnl import normalize_pattern_mode

POOL_QUOTAS: dict[str, tuple[int, int, int]] = {
    "6码模式": (2, 4, 0),
}
SIX_WARM_CYCLE_QUOTAS = (2, 3, 1)

POOLS = (
    ("extreme", "极端号"),
    ("deep", "深水号"),
    ("warm", "温号"),
)

EIGHT_POOLS = (
    ("hot_zone", "动态热区主力"),
    ("dead_zone", "死温区刺客"),
    ("same_zodiac", "同肖接力"),
    ("hot_tail", "热尾追踪"),
    ("cold_zone", "冷区防守"),
    ("deep_fill", "死水补位"),
)
# 前五步是顺序配额上限；死水补位按实际剩余名额填充，候选不足可少于8码。
EIGHT_REGULAR_QUOTAS = (4, 1, 1, 1, 1, 0)

TWELVE_POOLS = (
    ("extreme_cold", "极寒号"),
    ("deep", "深水号"),
    ("shallow", "浅温号"),
    ("recent", "极热/温号"),
)
TWELVE_QUOTAS = (2, 4, 4, 2)
SIXTEEN_POOLS = TWELVE_POOLS
SIXTEEN_QUOTAS = (3, 5, 5, 3)

THERMAL_STATE_LABELS = {
    "all_extreme": "近3期全极端",
    "normal": "常规三足期",
}

PATTERN_CONFIG: dict[str, dict[str, Any]] = {
    "6码模式": {
        "pattern": "1-2-3",
        "tiers": {
            "primary": {"count": 1, "amount": 20, "key": "1档_主攻_20元"},
            "secondary": {"count": 2, "amount": 10, "key": "2档_中坚_10元"},
            "defense": {"count": 3, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": "常规2极端+4深水禁温；近两期均20-35天则2极端+3深水+1温号；阵营过滤；上期号强制5元防回马枪",
    },
    "8码模式": {
        "pattern": "8码平推",
        "tiers": {
            "primary": {"count": 0, "amount": 5, "key": "平推_5元"},
            "secondary": {"count": 0, "amount": 5, "key": "平推_5元"},
            "defense": {"count": 8, "amount": 5, "key": "平推_5元"},
        },
        "pool_rule": "五铁律8码各5元；近30期动态热冷区；热区极热/死水最多4个+25-35天死温1个+上期同肖<20天1个+近10期前2热尾1个+冷区1个；各阶段遗漏5-20天温热号优先、40-60天死水号降权；剔除遗漏≥100天；40-60天死水顺序补位；同肖最多2注且双温必须换一个80-100天次极寒，无次极寒才用极寒兜底；候选不足允许少于8码",
    },
    "12码模式": {
        "pattern": "2-4-6",
        "tiers": {
            "primary": {"count": 2, "amount": 10, "key": "1档_主攻_10元"},
            "secondary": {"count": 4, "amount": 5, "key": "2档_中坚_5元"},
            "defense": {"count": 6, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": "固定2极寒+4深水+4浅温+2极热/温号；10元档一冷一热",
    },
    "16码模式": {
        "pattern": "3-6-7",
        "tiers": {
            "primary": {"count": 3, "amount": 10, "key": "1档_主攻_10元"},
            "secondary": {"count": 6, "amount": 5, "key": "2档_中坚_5元"},
            "defense": {"count": 7, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": "固定3极寒+5深水+5浅温+3极热/近期温号",
    },
}


class RuleEngineError(ValueError):
    """硬规则下确实无可行解。"""


def _pool_of(days: int) -> str | None:
    if days > 80 or 0 <= days < 10:
        return "extreme"
    if 40 <= days <= 60:
        return "deep"
    if 20 <= days <= 35:
        return "warm"
    return None


def _pool_label(days: int) -> str:
    if days > 80:
        return "极寒号"
    if 0 <= days < 10:
        return "极热号"
    if 10 <= days < 20:
        return "浅温号"
    if 60 < days <= 80:
        return "冷温号"
    return {"deep": "深水号", "warm": "温号"}.get(_pool_of(days), "过渡号")


def _in_pool(days: int, pool: str) -> bool:
    if pool == "extreme_cold":
        return days > 80
    if pool == "shallow":
        return 10 <= days < 20
    if pool == "hot":
        return 0 <= days < 10
    if pool == "recent":
        return 0 <= days < 10 or 20 <= days <= 35
    return _pool_of(days) == pool


def _thermal_state(recent_gap_days: list[int | None] | None) -> str:
    gaps = list(recent_gap_days or [])[:3]
    if len(gaps) >= 3 and all(gap is None or gap > 80 or gap < 10 for gap in gaps):
        return "all_extreme"
    return "normal"


def _is_recent_two_warm(recent_gap_days: list[int | None] | None) -> bool:
    """动态温区开关：近两期开奖遗漏必须同时在20-35天。"""
    gaps = list(recent_gap_days or [])[:2]
    return len(gaps) == 2 and all(
        gap is not None and 20 <= gap <= 35 for gap in gaps
    )


def _trend_reversal(latest_number: int, previous_numbers: list[int] | None) -> int:
    """返回反转偏好：-1 偏小、1 偏大、0 无连续三期严格趋势。"""
    recent = [latest_number, *(int(n) for n in list(previous_numbers or [])[:2])]
    if len(recent) < 3:
        return 0
    if recent[0] < recent[1] < recent[2]:
        return 1
    if recent[0] > recent[1] > recent[2]:
        return -1
    return 0


def _pool_state_label(
    pattern_mode: str,
    recent_gap_days: list[int | None] | None,
    camp_direction: str = "heat",
) -> str:
    if pattern_mode == "8码模式":
        return "五铁律动态追踪期"
    if pattern_mode in ("12码模式", "16码模式"):
        return f"{pattern_mode[:2]}码标准期"
    if pattern_mode == "6码模式" and _is_recent_two_warm(recent_gap_days):
        return "温号回补期"
    return THERMAL_STATE_LABELS[_thermal_state(recent_gap_days)]


def _pool_specs(
    pattern_mode: str,
    recent_gap_days: list[int | None] | None,
    camp_direction: str = "heat",
) -> list[tuple[str, str, int]]:
    if pattern_mode == "8码模式":
        return [
            (key, label, quota)
            for (key, label), quota in zip(EIGHT_POOLS, EIGHT_REGULAR_QUOTAS)
        ]
    if pattern_mode == "12码模式":
        return [
            (key, label, quota)
            for (key, label), quota in zip(TWELVE_POOLS, TWELVE_QUOTAS)
        ]
    if pattern_mode == "16码模式":
        return [
            (key, label, quota)
            for (key, label), quota in zip(SIXTEEN_POOLS, SIXTEEN_QUOTAS)
        ]
    quotas = (
        SIX_WARM_CYCLE_QUOTAS
        if _is_recent_two_warm(recent_gap_days)
        else POOL_QUOTAS[pattern_mode]
    )
    return [
        (key, label, quota) for (key, label), quota in zip(POOLS, quotas)
    ]


def _cold_cap(pattern_mode: str) -> int:
    if pattern_mode == "8码模式":
        return 1
    return 3 if pattern_mode == "16码模式" else 2


def build_pattern_payload(pattern_mode: str, picks: list[dict[str, Any]]) -> dict[str, Any]:
    """把扁平 picks 转成前端阵型 JSON。"""
    pattern_mode = normalize_pattern_mode(pattern_mode)
    cfg = PATTERN_CONFIG[pattern_mode]
    tiers: dict[str, Any] = {}
    for label, role in (("1档", "primary"), ("2档", "secondary"), ("3档", "defense")):
        tier = cfg["tiers"][role]
        numbers = [int(p["number"]) for p in picks if p.get("role") == role]
        tiers[label] = {
            "amount": int(tier["amount"]),
            "count": len(numbers),
            "numbers": numbers,
        }
    return {"pattern_mode": pattern_mode, "pattern": cfg["pattern"], "tiers": tiers}


def _validate_pattern_constraints(
    pattern_mode: str,
    primary: list[int],
    secondary: list[int],
    defense: list[int],
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
    aba_zodiacs: list[str] | None,
    recent_gap_days: list[int | None] | None = None,
    z6_set: set[str] | None = None,
    camp_direction: str = "heat",
    latest_number: int | None = None,
) -> None:
    """终检只守硬规则，不做任何静默降级。"""
    pattern_mode = normalize_pattern_mode(pattern_mode)
    tiers = PATTERN_CONFIG[pattern_mode]["tiers"]
    actual = {"primary": primary, "secondary": secondary, "defense": defense}
    for role, numbers in actual.items():
        expected = int(tiers[role]["count"])
        if pattern_mode == "8码模式" and role == "defense":
            if len(numbers) > expected:
                raise RuleEngineError(f"8码模式最多8注，实际{len(numbers)}")
            continue
        if len(numbers) != expected:
            raise RuleEngineError(
                f"{pattern_mode} 档位数量不符：{role} 应为 {expected}，实际 {len(numbers)}"
            )
    all_numbers = [*primary, *secondary, *defense]
    if len(set(all_numbers)) != len(all_numbers):
        raise RuleEngineError(f"{pattern_mode} 号码重复：{all_numbers}")
    zodiac_counts = Counter(zodiac_map.get(n, "") for n in all_numbers if zodiac_map.get(n))
    over_cap = {z: count for z, count in zodiac_counts.items() if count > 2}
    if over_cap:
        raise RuleEngineError(f"同肖最多2注校验失败：{over_cap}")
    if pattern_mode == "6码模式":
        warm_violations = [n for n in all_numbers if 20 <= missing_days.get(n, 999) <= 35]
        if warm_violations and not _is_recent_two_warm(recent_gap_days):
            raise RuleEngineError(f"6码模式禁选20-35天温号：{warm_violations}")
        banned = set(aba_zodiacs or [])
        violations = [n for n in primary if zodiac_map.get(n, "") in banned]
        if violations:
            raise RuleEngineError(f"杀ABA规律失败：主攻号码 {violations} 属于禁选生肖")
        if missing_days.get(defense[0], 0) <= 80:
            raise RuleEngineError("6码模式防守第一槽必须为极寒兜底号")
    if pattern_mode == "6码模式" and z6_set and camp_direction in ("cold", "heat"):
        expect_hot = camp_direction == "heat"
        camp_violations = [
            n for n in all_numbers
            if (zodiac_map.get(n, "") in z6_set) != expect_hot
        ]
        if camp_violations:
            rule = "顺热期只能选最新6肖" if expect_hot else "顺冷期禁选最新6肖"
            raise RuleEngineError(f"{pattern_mode}{rule}：{camp_violations}")
    if pattern_mode == "8码模式":
        numbers_by_zodiac: dict[str, list[int]] = {}
        for number in all_numbers:
            zodiac = zodiac_map.get(number, "")
            if zodiac:
                numbers_by_zodiac.setdefault(zodiac, []).append(number)
        warm_pairs = {
            zodiac: numbers
            for zodiac, numbers in numbers_by_zodiac.items()
            if len(numbers) == 2
            and all(20 <= missing_days.get(n, 999) <= 35 for n in numbers)
        }
        if warm_pairs:
            raise RuleEngineError(
                "8码模式同肖双温必须换一个80-100天次极寒号，"
                f"无次极寒才用极寒号兜底：{warm_pairs}"
            )
        extreme_cold = []
        for number in all_numbers:
            if missing_days.get(number, 999) < 100:
                continue
            zodiac = zodiac_map.get(number, "")
            pair = numbers_by_zodiac.get(zodiac, [])
            has_warm_mate = len(pair) == 2 and any(
                n != number and 20 <= missing_days.get(n, 999) <= 35
                for n in pair
            )
            has_secondary_cold = any(
                n != number
                and zodiac_map.get(n, "") == zodiac
                and 80 <= missing_days.get(n, 999) < 100
                for n in range(1, 50)
            )
            if not has_warm_mate or has_secondary_cold:
                extreme_cold.append(number)
        if extreme_cold:
            raise RuleEngineError(
                "8码模式剔除遗漏≥100天号码；仅同肖双温无次极寒时可用极寒兜底："
                f"{extreme_cold}"
            )
        return
    if pattern_mode == "12码模式":
        if not (
            sum(missing_days.get(n, 999) > 80 for n in primary) == 1
            and sum(0 <= missing_days.get(n, 999) < 10 for n in primary) == 1
        ):
            raise RuleEngineError("12码模式10元档必须1个极寒+1个极热")
    cold_count = sum(missing_days.get(n, 999) > 80 for n in all_numbers)
    cold_cap = _cold_cap(pattern_mode)
    if cold_count > cold_cap:
        raise RuleEngineError(f"{pattern_mode}极寒号最多{cold_cap}个，实际{cold_count}个")
    specs = _pool_specs(pattern_mode, recent_gap_days, camp_direction)
    quota_actual = [
        sum(_in_pool(missing_days.get(n, 999), key) for n in all_numbers)
        for key, _, _ in specs
    ]
    quotas = [quota for _, _, quota in specs]
    if quota_actual != quotas:
        state = _pool_state_label(pattern_mode, recent_gap_days, camp_direction)
        labels = "/".join(label for _, label, _ in specs)
        raise RuleEngineError(
            f"{pattern_mode}{state}配额失败：{labels}实际为 "
            f"{'/'.join(map(str, quota_actual))}，必须为 {'/'.join(map(str, quotas))}"
        )


def _primary_order(days: int, number: int) -> tuple[int, int, int]:
    if days > 80:
        return (0, -days, number)
    if 1 <= days <= 9:
        return (1, abs(days - 5), number)
    if 10 <= days <= 15:
        return (2, abs(days - 12), number)
    return (3, abs(days - 25), number)


def _support_order(days: int, number: int) -> tuple[int, int, int]:
    if 10 <= days <= 15:
        return (0, abs(days - 12), number)
    if 40 <= days <= 60:
        return (1, abs(days - 50), number)
    if 36 <= days < 40:
        return (2, abs(days - 38), number)
    if days > 80:
        return (3, -days, number)
    if 1 <= days <= 9:
        return (4, abs(days - 5), number)
    return (5, abs(days - 25), number)


def _solve_slots(
    slots: list[dict[str, Any]],
    zodiac_map: dict[int, str],
    missing_days: dict[int, int] | None = None,
    cold_cap: int | None = None,
) -> dict[str, int] | None:
    """MRV + 回溯；同类槽按候选顺序递增，避免无意义排列搜索。"""
    assigned: dict[str, int] = {}
    used: set[int] = set()
    zodiac_counts: Counter[str] = Counter()
    group_positions: dict[str, list[int]] = {}
    cold_count = 0

    def legal(slot: dict[str, Any], number: int, position: int) -> bool:
        if number in used:
            return False
        if (
            cold_cap is not None
            and cold_count >= cold_cap
            and (missing_days or {}).get(number, 999) > 80
        ):
            return False
        zodiac = zodiac_map.get(number, "")
        if zodiac and zodiac_counts[zodiac] >= 2:
            return False
        group = slot.get("group")
        if group is not None:
            positions = group_positions.get(group, [])
            if positions and position <= max(positions):
                return False
        return True

    def options(slot: dict[str, Any]) -> list[tuple[int, int]]:
        return [
            (position, number)
            for position, number in enumerate(slot["candidates"])
            if legal(slot, number, position)
        ]

    def visit() -> bool:
        nonlocal cold_count
        if len(assigned) == len(slots):
            return True
        remaining = [slot for slot in slots if slot["name"] not in assigned]
        choices = [(slot, options(slot)) for slot in remaining]
        if any(not values for _, values in choices):
            return False
        slot, values = min(choices, key=lambda item: (len(item[1]), item[0]["order"]))
        for position, number in values:
            assigned[slot["name"]] = number
            used.add(number)
            is_cold = (missing_days or {}).get(number, 999) > 80
            if is_cold:
                cold_count += 1
            zodiac = zodiac_map.get(number, "")
            if zodiac:
                zodiac_counts[zodiac] += 1
            group = slot.get("group")
            if group is not None:
                group_positions.setdefault(group, []).append(position)
            if visit():
                return True
            if group is not None:
                group_positions[group].pop()
            if is_cold:
                cold_count -= 1
            if zodiac:
                zodiac_counts[zodiac] -= 1
            used.remove(number)
            del assigned[slot["name"]]
        return False

    return dict(assigned) if visit() else None


def _no_solution(pattern_mode: str, detail: str) -> RuleEngineError:
    return RuleEngineError(f"{pattern_mode}在当前硬规则下无合法解：{detail}")


def _select_eight_five_rules(
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
    latest_number: int,
    recent_numbers: list[int] | None,
    previous_numbers: list[int] | None,
) -> dict[str, list[int]]:
    """五铁律顺序选号：列表顺序即优先级，不使用随机补位或回溯降级。"""
    recent = [
        int(n)
        for n in (
            recent_numbers
            if recent_numbers is not None
            else [latest_number, *list(previous_numbers or [])]
        )
    ][:30]
    zones = {
        "z1": range(1, 13),
        "z2": range(13, 25),
        "z3": range(25, 37),
        "z4": range(37, 50),
    }
    zone_counts = {name: 0 for name in zones}
    for number in recent:
        for name, zone in zones.items():
            if number in zone:
                zone_counts[name] += 1
                break
    hot_zone = zones[max(zone_counts, key=zone_counts.get)]
    cold_zone = zones[min(zone_counts, key=zone_counts.get)]

    valid_pool = [n for n in range(1, 50) if missing_days.get(n, 999) < 100]
    groups = {key: [] for key, _ in EIGHT_POOLS}

    def add_pick(candidates: list[int], pick_count: int, group: str) -> None:
        if pick_count <= 0:
            return
        added = 0
        candidates = sorted(
            candidates,
            key=lambda n: (
                0 if 5 <= missing_days.get(n, 999) <= 20
                else 2 if 40 <= missing_days.get(n, 999) <= 60
                else 1,
                n,
            ),
        )
        for number in candidates:
            selected = [n for numbers in groups.values() for n in numbers]
            if number in selected:
                continue
            zodiac = zodiac_map.get(number, "")
            zodiac_count = (
                sum(zodiac_map.get(n, "") == zodiac for n in selected)
                if zodiac
                else 0
            )
            if zodiac_count >= 2:
                continue
            groups[group].append(number)
            added += 1
            if added >= pick_count:
                break

    hot_candidates = [
        n for n in valid_pool
        if n in hot_zone
        and (missing_days.get(n, 999) <= 10 or 40 <= missing_days.get(n, 999) <= 60)
    ]
    add_pick(hot_candidates, 4, "hot_zone")
    add_pick(
        [n for n in valid_pool if 25 <= missing_days.get(n, 999) <= 35],
        1,
        "dead_zone",
    )

    last_zodiac = zodiac_map.get(latest_number, "")
    add_pick(
        [
            n for n in valid_pool
            if n != latest_number
            and zodiac_map.get(n, "") == last_zodiac
            and missing_days.get(n, 999) < 20
        ],
        1,
        "same_zodiac",
    )

    hot_tails = [
        tail
        for tail, _ in Counter(n % 10 for n in recent[:10]).most_common(2)
    ]
    add_pick(
        [n for n in valid_pool if n % 10 in hot_tails],
        1,
        "hot_tail",
    )
    add_pick([n for n in valid_pool if n in cold_zone], 1, "cold_zone")

    selected = [n for numbers in groups.values() for n in numbers]
    add_pick(
        [
            n for n in valid_pool
            if n not in selected and 40 <= missing_days.get(n, 999) <= 60
        ],
        8 - len(selected),
        "deep_fill",
    )

    # 同肖双温不能原样保留：后进入的低优先级温号换成同肖次极寒，
    # 没有80-100天次极寒才允许使用≥100天极寒；两者都没有则撤掉该温号。
    locations = {
        number: (group_index, number_index)
        for group_index, (_, numbers) in enumerate(groups.items())
        for number_index, number in enumerate(numbers)
    }
    selected = set(locations)
    numbers_by_zodiac: dict[str, list[int]] = {}
    for number in selected:
        zodiac = zodiac_map.get(number, "")
        if zodiac:
            numbers_by_zodiac.setdefault(zodiac, []).append(number)
    for zodiac, pair in numbers_by_zodiac.items():
        if len(pair) != 2 or not all(
            20 <= missing_days.get(n, 999) <= 35 for n in pair
        ):
            continue
        cold_candidates = [
            n for n in range(1, 50)
            if n not in selected
            and zodiac_map.get(n, "") == zodiac
            and 80 <= missing_days.get(n, 999) < 100
        ]
        if not cold_candidates:
            cold_candidates = [
                n for n in range(1, 50)
                if n not in selected
                and zodiac_map.get(n, "") == zodiac
                and missing_days.get(n, 999) >= 100
            ]
        cold_candidates.sort(key=lambda n: (abs(missing_days[n] - 90), n))
        replacement = cold_candidates[0] if cold_candidates else None
        removed = max(pair, key=lambda n: locations[n])
        group_index, number_index = locations[removed]
        group = EIGHT_POOLS[group_index][0]
        selected.remove(removed)
        if replacement is None:
            groups[group].pop(number_index)
        else:
            groups[group][number_index] = replacement
            selected.add(replacement)
    return groups


def _select_pools(
    pattern_mode: str,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
    latest_number: int,
    aba_zodiacs: set[str],
    recent_gap_days: list[int | None] | None,
    previous_numbers: list[int] | None,
    z6_set: set[str] | None = None,
    camp_direction: str = "heat",
    recent_numbers: list[int] | None = None,
) -> dict[str, list[int]]:
    if pattern_mode == "8码模式":
        return _select_eight_five_rules(
            missing_days,
            zodiac_map,
            latest_number,
            recent_numbers,
            previous_numbers,
        )
    specs = _pool_specs(pattern_mode, recent_gap_days, camp_direction)
    state = _pool_state_label(pattern_mode, recent_gap_days, camp_direction)
    trend = _trend_reversal(latest_number, previous_numbers)
    slots: list[dict[str, Any]] = []
    shortages: list[str] = []
    order = 0

    def camp_ok(number: int, pool: str | None = None) -> bool:
        if not z6_set or pattern_mode != "6码模式":
            return True
        in_hot_camp = zodiac_map.get(number, "") in z6_set
        if camp_direction == "cold":
            return not in_hot_camp
        if camp_direction == "heat":
            return in_hot_camp
        return True

    for pool_index, (pool, label, quota) in enumerate(specs):
        candidates = [
            n
            for n in range(1, 50)
            if (n != latest_number or pattern_mode == "6码模式")
            and camp_ok(n, pool)
            and _in_pool(missing_days.get(n, 999), pool)
        ]
        candidates.sort(
            key=lambda n: (
                zodiac_map.get(n, "") in aba_zodiacs,
                (
                    0
                    if trend == 0
                    or (trend < 0 and n < latest_number)
                    or (trend > 0 and n > latest_number)
                    else 1
                ),
                (
                    0
                    if pool not in ("extreme", "extreme_cold")
                    or missing_days.get(n, 999) > 80
                    else 1
                ),
                (
                    -missing_days.get(n, 999)
                    if pool in ("extreme", "extreme_cold", "deep")
                    else missing_days.get(n, 999)
                ),
                n,
            )
        )
        if len(candidates) < quota:
            shortages.append(f"{label}需{quota}个、仅{len(candidates)}个")
        for index in range(quota):
            slot_candidates = candidates
            pin_latest = (
                pattern_mode == "6码模式"
                and pool == "extreme"
                and index == 0
                and camp_ok(latest_number)
                and _in_pool(missing_days.get(latest_number, 999), "extreme")
            )
            if pin_latest:
                # 防回马枪优先占一个极端名额，避免被其他极热号挤出。
                slot_candidates = [latest_number]
            slots.append(
                {
                    "name": f"{pool}_{index}",
                    "group": None if pin_latest else pool,
                    "candidates": slot_candidates,
                    "order": order,
                    "pool_index": pool_index,
                }
            )
            order += 1
    if shortages:
        raise _no_solution(pattern_mode, f"{state}：" + "；".join(shortages))
    solved = _solve_slots(
        slots,
        zodiac_map,
        missing_days,
        cold_cap=_cold_cap(pattern_mode),
    )
    if solved is None:
        raise _no_solution(pattern_mode, f"{state}候选与极寒上限或同肖最多2注约束冲突")
    return {
        pool: [solved[f"{pool}_{index}"] for index in range(quota)]
        for pool, _, quota in specs
    }


def _pattern_priority_groups(
    pattern_mode: str,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    excluded_zodiacs: set[str] | None = None,
    aba_zodiacs: set[str] | None = None,
    recent_gap_days: list[int | None] | None = None,
    previous_numbers: list[int] | None = None,
    camp_direction: str = "heat",
) -> list[list[int]]:
    """公开三类池选号结果，供规则审计和测试使用。"""
    zodiac_map = dict(zodiac_map or {})
    if excluded_zodiacs:
        zodiac_map = {
            n: (z if z not in excluded_zodiacs else f"__excluded_{n}")
            for n, z in zodiac_map.items()
        }
    groups = _select_pools(
        normalize_pattern_mode(pattern_mode),
        missing_days,
        zodiac_map,
        latest_number=49,
        aba_zodiacs=set(aba_zodiacs or set()),
        recent_gap_days=recent_gap_days,
        previous_numbers=previous_numbers,
        camp_direction=camp_direction,
    )
    return [groups[key] for key, _, _ in _pool_specs(pattern_mode, recent_gap_days, camp_direction)]


def _allocate_multi_tiers(
    pattern_mode: str,
    selected: list[int],
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
) -> dict[str, list[int]]:
    if pattern_mode == "8码模式":
        return {"primary": [], "secondary": [], "defense": sorted(selected)}
    slots: list[dict[str, Any]] = []
    order = 0
    for role in ("primary", "secondary", "defense"):
        count = int(PATTERN_CONFIG[pattern_mode]["tiers"][role]["count"])
        candidates = list(selected)
        key: Callable[[int], tuple] = (
            (lambda n: (n,))
            if pattern_mode == "8码模式"
            else (
                (lambda n: _primary_order(missing_days.get(n, 999), n))
                if role == "primary"
                else (lambda n: _support_order(missing_days.get(n, 999), n))
            )
        )
        candidates.sort(key=key)
        for index in range(count):
            slot_candidates = candidates
            if pattern_mode == "12码模式" and role == "primary":
                slot_candidates = [
                    n
                    for n in candidates
                    if (
                        missing_days.get(n, 999) > 80
                        if index == 0
                        else 0 <= missing_days.get(n, 999) < 10
                    )
                ]
            slots.append(
                {
                    "name": f"{role}_{index}",
                    "group": role,
                    "candidates": slot_candidates,
                    "order": order,
                }
            )
            order += 1
    solved = _solve_slots(slots, zodiac_map)
    if solved is None:
        raise _no_solution(pattern_mode, "配额号码无法完成三档分配")
    return {
        role: [
            solved[f"{role}_{index}"]
            for index in range(int(PATTERN_CONFIG[pattern_mode]["tiers"][role]["count"]))
        ]
        for role in ("primary", "secondary", "defense")
    }


def _allocate_six(
    selected: list[int],
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
    latest_number: int,
    previous_number: int | None,
    recent_cold_break: set[int],
    z6_set: set[str],
    camp_direction: str,
    primary_zodiac_required: str | None,
    cold_defense_num: int | None,
    return_zodiac: str | None,
    aba_zodiacs: set[str],
    ban_last_zodiac: bool,
    allow_last_zodiac_weak: bool,
    allow_extreme_primary: bool,
) -> dict[str, list[int]]:
    def common_ok(n: int, slot: str) -> bool:
        days = missing_days.get(n, 999)
        if z6_set:
            in_hot_camp = zodiac_map.get(n, "") in z6_set
            if camp_direction == "cold" and in_hot_camp:
                return False
            if camp_direction == "heat" and not in_hot_camp:
                return False
        if slot == "primary":
            if n == previous_number or n in recent_cold_break:
                return False
            if zodiac_map.get(n, "") in aba_zodiacs:
                return False
            if days > 80 and not allow_extreme_primary:
                return False
        if ban_last_zodiac and zodiac_map.get(n, "") == zodiac_map.get(latest_number, ""):
            if not (allow_last_zodiac_weak and 10 <= days <= 15):
                return False
        return True

    cold_candidates = [
        n for n in range(1, 50)
        if n != latest_number
        and missing_days.get(n, 0) > 80
        and common_ok(n, "defense")
    ]
    if not cold_candidates:
        raise _no_solution("6码模式", "阵营过滤后缺少极寒防守号（>80天）")
    cold = max(cold_candidates, key=lambda n: (missing_days[n], -n))
    horse_guard = latest_number in selected and common_ok(latest_number, "defense")

    def primary_candidates(relax_range: bool, relax_zodiac: bool) -> list[int]:
        required = None if relax_zodiac else (return_zodiac or primary_zodiac_required)
        result = []
        for n in selected:
            if not common_ok(n, "primary"):
                continue
            days = missing_days.get(n, 999)
            zodiac = zodiac_map.get(n, "")
            if required and zodiac != required:
                continue
            if horse_guard:
                # 上期号与极寒兜底已占两个极端名额，主攻改由深水号承担。
                band_ok = 40 <= days <= 60
            elif aba_zodiacs:
                band_ok = days > 60 if relax_range else days > 80
            elif return_zodiac:
                band_ok = _pool_of(days) is not None if relax_range else (days > 80 or 20 <= days <= 35)
            else:
                band_ok = days > 80 or 0 <= days < 10
                if required and (20 <= days <= 35 or 40 <= days <= 60):
                    band_ok = True
            if band_ok:
                result.append(n)
        result.sort(key=lambda n: _primary_order(missing_days.get(n, 999), n))
        return result

    support = [n for n in selected if common_ok(n, "support")]
    support.sort(key=lambda n: _support_order(missing_days[n], n))
    attempts: list[tuple[bool, bool]] = [(False, False)]
    if return_zodiac or aba_zodiacs:
        attempts.append((True, False))
    if primary_zodiac_required and not return_zodiac:
        attempts.append((False, True))

    for relax_range, relax_zodiac in attempts:
        primary = primary_candidates(relax_range, relax_zodiac)
        if not primary:
            continue
        slots = [
            {"name": "primary_0", "candidates": primary, "order": 0},
            {"name": "defense_0", "candidates": [cold], "order": 1},
            {"name": "secondary_0", "group": "secondary", "candidates": support, "order": 2},
            {"name": "secondary_1", "group": "secondary", "candidates": support, "order": 3},
            {
                "name": "defense_1",
                "group": "defense",
                "candidates": [latest_number] if horse_guard else support,
                "order": 4,
            },
            {"name": "defense_2", "group": "defense", "candidates": support, "order": 5},
        ]
        solved = _solve_slots(slots, zodiac_map)
        if solved is not None:
            return {
                role: [solved[f"{role}_{index}"] for index in range(count)]
                for role, count in (("primary", 1), ("secondary", 2), ("defense", 3))
            }
    raise _no_solution(
        "6码模式",
        "动态三类配额号码无法完成主攻、分档、极寒兜底及同肖上限分配",
    )


def _make_reasons(
    pattern_mode: str,
    tiers: dict[str, list[int]],
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
    aba_zodiacs: set[str],
    cold_defense_num: int | None,
    latest_number: int,
) -> dict[int, str]:
    all_numbers = [n for numbers in tiers.values() for n in numbers]
    zodiac_members: dict[str, list[int]] = {}
    for n in all_numbers:
        zodiac = zodiac_map.get(n, "")
        if zodiac:
            zodiac_members.setdefault(zodiac, []).append(n)
    role_labels = {"primary": "主攻", "secondary": "中坚", "defense": "防守"}
    if pattern_mode == "8码模式":
        role_labels["defense"] = "平推"
    if pattern_mode == "6码模式":
        cold_defense_num = tiers["defense"][0]
    reasons: dict[int, str] = {}
    for role, numbers in tiers.items():
        for n in numbers:
            days = missing_days.get(n, 999)
            zodiac = zodiac_map.get(n, "")
            parts = [f"遗漏{days}天", _pool_label(days), f"{role_labels[role]}位"]
            if pattern_mode != "6码模式" and zodiac in aba_zodiacs:
                parts.append("ABA回补·非ABA合法候选不足")
            elif pattern_mode != "6码模式" and aba_zodiacs:
                parts.append("避开近3期ABA生肖")
            if pattern_mode == "6码模式" and n == latest_number and role == "defense":
                parts.append("上期号防回马枪")
            if pattern_mode == "8码模式" and zodiac and zodiac == zodiac_map.get(latest_number, ""):
                parts.append("上期号防回马枪" if n == latest_number else "上期同肖防回马枪")
            if n == cold_defense_num and role == "defense":
                parts.append("最冷极寒兜底")
            siblings = [x for x in zodiac_members.get(zodiac, []) if x != n]
            if siblings:
                parts.append(f"与{siblings[0]:02d}号同肖双保险")
            reasons[n] = "·".join(parts)
    return reasons


def _twelve_primary_order(
    groups: dict[str, list[int]], missing_days: dict[int, int]
) -> list[int]:
    hot = next(
        (n for n in groups["recent"] if 0 <= missing_days.get(n, 999) < 10),
        None,
    )
    if hot is None:
        raise _no_solution("12码模式", "10元档需要1个极热号，但极热/温号池只有温号")
    return (
        [groups["extreme_cold"][0], hot, groups["extreme_cold"][1]]
        + groups["deep"]
        + groups["shallow"]
        + [n for n in groups["recent"] if n != hot]
    )


def _build_ai_context(
    *,
    target_period: str | int | None,
    latest_number: int,
    latest_gap: int | None,
    previous_numbers: list[int] | None,
    zodiac_map: dict[int, str],
    z6_set: set[str] | None,
    missing_days: dict[int, int],
    pattern_mode: str,
    picks: list[dict[str, Any]],
) -> str:
    """生成可手动粘贴给 AI 的本期数据与当前推荐。"""
    def ztag(number: int) -> str:
        return zodiac_map.get(int(number), "?")

    recent = [latest_number, *list(previous_numbers or [])[:2]]
    cold = [n for n in range(1, 50) if missing_days.get(n, 0) > 80]
    role_labels = {"primary": "1档主攻", "secondary": "2档中坚", "defense": "3档防守"}
    roles = ("primary", "secondary", "defense")
    if pattern_mode == "8码模式":
        role_labels["defense"] = "8码平推"
        roles = ("defense",)
    pick_lines = []
    for role in roles:
        items = [pick for pick in picks if pick["role"] == role]
        pick_lines.append(
            f"【{role_labels[role]}】："
            + "，".join(
                f"{int(pick['number']):02d}({ztag(int(pick['number']))})/{pick['amount']}元"
                for pick in items
            )
        )
    return "\n".join([
        f"【目标预测期数】：第{target_period or 'XXX'}期",
        f"【回测阵型】：{pattern_mode}",
        (
            f"【上期开奖】：号码{latest_number:02d}，生肖{ztag(latest_number)}，"
            f"开出时遗漏{latest_gap if latest_gap is not None else '?'}天"
        ),
        "【近3期开奖】：" + "，".join(f"{n:02d}({ztag(n)})" for n in recent),
        "【最新6肖】：" + ("、".join(sorted(z6_set)) if z6_set else "无"),
        "【当前极寒号（>80天）】：" + (
            "，".join(f"{n:02d}(遗漏{missing_days[n]}天)" for n in cold) if cold else "无"
        ),
        "【全量49码遗漏天数】：",
        ", ".join(f"{n}:{missing_days.get(n, '?')}" for n in range(1, 50)),
        *pick_lines,
    ])


def generate_recommendation(
    *,
    latest_number: int,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    pattern_mode: str | None = None,
    previous_number: int | None = None,
    recent_cold_break: set[int] | None = None,
    z6_set: set[str] | None = None,
    camp_direction: str = "heat",
    primary_zodiac_required: str | None = None,
    cold_defense_num: int | None = None,
    return_zodiac: str | None = None,
    aba_zodiacs: list[str] | None = None,
    quadrant_aba_zodiacs: list[str] | None = None,
    ban_last_zodiac: bool = False,
    allow_last_zodiac_weak: bool = False,
    allow_extreme_primary: bool = True,
    previous_numbers: list[int] | None = None,
    recent_numbers: list[int] | None = None,
    recent_gap_days: list[int | None] | None = None,
    target_period: str | int | None = None,
    latest_gap: int | None = None,
    **_: Any,
) -> dict[str, Any]:
    """同步生成完整推荐；相同输入必定得到相同号码、金额、理由和投注串基础。"""
    pattern_mode = normalize_pattern_mode(pattern_mode)
    zodiac_map = dict(zodiac_map or {})
    missing_days = {int(n): int(d) for n, d in missing_days.items()}
    latest_number = int(latest_number)
    if latest_gap is not None:
        normalized_gaps = list(recent_gap_days or [])
        if normalized_gaps:
            normalized_gaps[0] = latest_gap
        else:
            normalized_gaps = [latest_gap]
        recent_gap_days = normalized_gaps
    groups = _select_pools(
        pattern_mode,
        missing_days,
        zodiac_map,
        latest_number,
        set() if pattern_mode == "6码模式" else set(quadrant_aba_zodiacs or []),
        recent_gap_days,
        previous_numbers,
        z6_set=z6_set,
        camp_direction=camp_direction,
        recent_numbers=recent_numbers,
    )
    if pattern_mode == "12码模式":
        selected = _twelve_primary_order(groups, missing_days)
    else:
        selected = [
            n
            for key, _, _ in _pool_specs(pattern_mode, recent_gap_days, camp_direction)
            for n in groups[key]
        ]
    if pattern_mode == "6码模式":
        tiers = _allocate_six(
            selected=selected,
            missing_days=missing_days,
            zodiac_map=zodiac_map,
            latest_number=latest_number,
            previous_number=previous_number,
            recent_cold_break=set(recent_cold_break or set()),
            z6_set=set(z6_set or set()),
            camp_direction=camp_direction,
            primary_zodiac_required=primary_zodiac_required,
            cold_defense_num=cold_defense_num,
            return_zodiac=return_zodiac,
            aba_zodiacs=set(aba_zodiacs or []),
            ban_last_zodiac=ban_last_zodiac,
            allow_last_zodiac_weak=allow_last_zodiac_weak,
            allow_extreme_primary=allow_extreme_primary,
        )
    else:
        tiers = _allocate_multi_tiers(pattern_mode, selected, missing_days, zodiac_map)

    _validate_pattern_constraints(
        pattern_mode,
        tiers["primary"],
        tiers["secondary"],
        tiers["defense"],
        missing_days,
        zodiac_map,
        aba_zodiacs if pattern_mode == "6码模式" else None,
        recent_gap_days,
        z6_set=z6_set,
        camp_direction=camp_direction,
        latest_number=latest_number,
    )
    aba_for_reason = set(
        (aba_zodiacs if pattern_mode == "6码模式" else quadrant_aba_zodiacs) or []
    )
    reasons = _make_reasons(
        pattern_mode,
        tiers,
        missing_days,
        zodiac_map,
        aba_for_reason,
        cold_defense_num,
        latest_number,
    )
    picks: list[dict[str, Any]] = []
    for role in ("primary", "secondary", "defense"):
        amount = int(PATTERN_CONFIG[pattern_mode]["tiers"][role]["amount"])
        for n in tiers[role]:
            picks.append({"number": n, "amount": amount, "role": role, "reason": reasons[n]})
    state = _pool_state_label(pattern_mode, recent_gap_days, camp_direction)
    specs = _pool_specs(pattern_mode, recent_gap_days, camp_direction)
    quota_text = "/".join(str(quota) for _, _, quota in specs)
    pool_text = "/".join(label for _, label, _ in specs)
    trend = _trend_reversal(latest_number, previous_numbers)
    trend_text = {-1: "·连升反转偏小", 1: "·连降反转偏大"}.get(trend, "")
    camp_text = ""
    if pattern_mode == "8码模式" and z6_set:
        camp_text = "顺热期·" if camp_direction == "heat" else "顺冷期·"
    market_judgment = (
        (
            f"本地规则·{camp_text}{state}·动态热区4+死温1+同肖1+热尾1+冷区1，"
            "40-60天死水降权补位·5-20天温热号各阶段优先·同肖最多2注·双温必换次极寒，无则极寒兜底"
        )
        if pattern_mode == "8码模式"
        else (
            f"本地规则·{camp_text}{state}·{pool_text}配额{quota_text}，"
            f"极寒最多{_cold_cap(pattern_mode)}注，同肖最多2注{trend_text}"
        )
    )
    return {
        "picks": picks,
        "pattern_mode": pattern_mode,
        "formation": build_pattern_payload(pattern_mode, picks),
        "market_judgment": market_judgment,
        "logic_brief": (
            "五铁律顺序配额·确定性去重与同肖上限"
            if pattern_mode == "8码模式"
            else "确定性回溯分配·首个完整合法解"
        ),
        "attempts": 0,
        "violations": [],
        "ai_context": _build_ai_context(
            target_period=target_period,
            latest_number=latest_number,
            latest_gap=latest_gap,
            previous_numbers=previous_numbers,
            zodiac_map=zodiac_map,
            z6_set=z6_set,
            missing_days=missing_days,
            pattern_mode=pattern_mode,
            picks=picks,
        ),
    }
