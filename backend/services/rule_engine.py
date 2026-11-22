"""纯本地、确定性的财富密码规则引擎。

选号、四象限配额、生肖上限、档位和理由均由此模块统一生成；
不读取 API Key、不访问网络、不使用随机数或当前时间。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Callable

from services.pnl import normalize_pattern_mode


QUADRANT_QUOTAS: dict[str, tuple[int, int, int, int]] = {
    "8码模式": (2, 2, 2, 2),
    "12码模式": (4, 3, 3, 2),
    "16码模式": (5, 4, 4, 3),
}

QUADRANTS = (
    ("extreme_cold", "极寒"),
    ("deep", "深水"),
    ("shallow", "浅温"),
    ("hot", "极热"),
)

PATTERN_CONFIG: dict[str, dict[str, Any]] = {
    "6码模式": {
        "pattern": "1-2-3",
        "tiers": {
            "primary": {"count": 1, "amount": 20, "key": "1档_主攻_20元"},
            "secondary": {"count": 2, "amount": 10, "key": "2档_中坚_10元"},
            "defense": {"count": 3, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": "主攻极寒/极热；中坚一浅温一深水；防守一极寒加两中深水",
    },
    "8码模式": {
        "pattern": "2-3-3",
        "tiers": {
            "primary": {"count": 2, "amount": 10, "key": "1档_主攻_10元"},
            "secondary": {"count": 3, "amount": 5, "key": "2档_中坚_5元"},
            "defense": {"count": 3, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": "极寒/深水/浅温/极热严格按 2/2/2/2 配额",
    },
    "12码模式": {
        "pattern": "2-4-6",
        "tiers": {
            "primary": {"count": 2, "amount": 10, "key": "1档_主攻_10元"},
            "secondary": {"count": 4, "amount": 5, "key": "2档_中坚_5元"},
            "defense": {"count": 6, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": "极寒/深水/浅温/极热严格按 4/3/3/2 配额",
    },
    "16码模式": {
        "pattern": "3-6-7",
        "tiers": {
            "primary": {"count": 3, "amount": 10, "key": "1档_主攻_10元"},
            "secondary": {"count": 6, "amount": 5, "key": "2档_中坚_5元"},
            "defense": {"count": 7, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": "极寒/深水/浅温/极热严格按 5/4/4/3 配额",
    },
}


class RuleEngineError(ValueError):
    """硬规则下确实无可行解。"""


def _quadrant_of(days: int) -> str | None:
    if days > 80:
        return "extreme_cold"
    if 40 <= days <= 60:
        return "deep"
    if 8 <= days <= 15:
        return "shallow"
    if 1 <= days <= 7:
        return "hot"
    return None


def _quadrant_label(days: int) -> str:
    return {
        "extreme_cold": "极寒号",
        "deep": "深水号",
        "shallow": "浅温号",
        "hot": "极热号",
    }.get(_quadrant_of(days), "中深水号" if 36 <= days <= 50 else "过渡号")


def _in_quadrant(days: int, quadrant: str) -> bool:
    return _quadrant_of(days) == quadrant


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
) -> None:
    """终检只守硬规则，不做任何静默降级。"""
    pattern_mode = normalize_pattern_mode(pattern_mode)
    tiers = PATTERN_CONFIG[pattern_mode]["tiers"]
    actual = {"primary": primary, "secondary": secondary, "defense": defense}
    for role, numbers in actual.items():
        expected = int(tiers[role]["count"])
        if len(numbers) != expected:
            raise RuleEngineError(
                f"{pattern_mode} 档位数量不符：{role} 应为 {expected}，实际 {len(numbers)}"
            )
    all_numbers = [*primary, *secondary, *defense]
    if len(set(all_numbers)) != len(all_numbers):
        raise RuleEngineError(f"{pattern_mode} 号码重复：{all_numbers}")
    death_zone = sorted(n for n in all_numbers if 20 <= missing_days.get(n, 999) <= 35)
    if death_zone:
        raise RuleEngineError(f"20-35天死刑区过滤失败：{death_zone}")
    zodiac_counts = Counter(zodiac_map.get(n, "") for n in all_numbers if zodiac_map.get(n))
    over_cap = {z: count for z, count in zodiac_counts.items() if count > 2}
    if over_cap:
        raise RuleEngineError(f"同肖最多2注校验失败：{over_cap}")
    if pattern_mode == "6码模式":
        banned = set(aba_zodiacs or [])
        violations = [n for n in primary if zodiac_map.get(n, "") in banned]
        if violations:
            raise RuleEngineError(f"杀ABA规律失败：主攻号码 {violations} 属于禁选生肖")
        if not (10 <= missing_days.get(secondary[0], 999) <= 15):
            raise RuleEngineError("6码模式中坚第一槽必须为10-15天浅温号")
        if not (40 <= missing_days.get(secondary[1], 999) <= 60):
            raise RuleEngineError("6码模式中坚第二槽必须为40-60天深水号")
        if missing_days.get(defense[0], 0) <= 80:
            raise RuleEngineError("6码模式防守第一槽必须为极寒兜底号")
        if any(not 36 <= missing_days.get(n, 999) <= 50 for n in defense[1:]):
            raise RuleEngineError("6码模式防守后两槽必须为36-50天中深水号")
        return
    quotas = QUADRANT_QUOTAS[pattern_mode]
    quota_actual = [
        sum(_in_quadrant(missing_days.get(n, 999), key) for n in all_numbers)
        for key, _ in QUADRANTS
    ]
    if quota_actual != list(quotas):
        raise RuleEngineError(
            f"{pattern_mode} 配额失败：极寒/深水/浅温/极热实际为 "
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
) -> dict[str, int] | None:
    """MRV + 回溯；同类槽按候选顺序递增，避免无意义排列搜索。"""
    assigned: dict[str, int] = {}
    used: set[int] = set()
    zodiac_counts: Counter[str] = Counter()
    group_positions: dict[str, list[int]] = {}

    def legal(slot: dict[str, Any], number: int, position: int) -> bool:
        if number in used:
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
            if zodiac:
                zodiac_counts[zodiac] -= 1
            used.remove(number)
            del assigned[slot["name"]]
        return False

    return dict(assigned) if visit() else None


def _no_solution(pattern_mode: str, detail: str) -> RuleEngineError:
    return RuleEngineError(f"{pattern_mode}在当前硬规则下无合法解：{detail}")


def _select_quadrants(
    pattern_mode: str,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
    latest_number: int,
    aba_zodiacs: set[str],
) -> dict[str, list[int]]:
    quotas = QUADRANT_QUOTAS[pattern_mode]
    slots: list[dict[str, Any]] = []
    shortages: list[str] = []
    order = 0
    for quota_index, ((quadrant, label), quota) in enumerate(zip(QUADRANTS, quotas)):
        candidates = [
            n
            for n in range(1, 50)
            if n != latest_number and _in_quadrant(missing_days.get(n, 999), quadrant)
        ]
        candidates.sort(
            key=lambda n: (
                zodiac_map.get(n, "") in aba_zodiacs,
                -missing_days[n] if quadrant in ("extreme_cold", "deep") else missing_days[n],
                n,
            )
        )
        if len(candidates) < quota:
            shortages.append(f"{label}需{quota}个、仅{len(candidates)}个")
        for index in range(quota):
            slots.append(
                {
                    "name": f"{quadrant}_{index}",
                    "group": quadrant,
                    "candidates": candidates,
                    "order": order,
                    "quota_index": quota_index,
                }
            )
            order += 1
    if shortages:
        raise _no_solution(pattern_mode, "；".join(shortages))
    solved = _solve_slots(slots, zodiac_map)
    if solved is None:
        raise _no_solution(pattern_mode, "四象限候选与同肖最多2注约束冲突")
    return {
        quadrant: [solved[f"{quadrant}_{index}"] for index in range(quotas[i])]
        for i, (quadrant, _) in enumerate(QUADRANTS)
    }


def _pattern_priority_groups(
    pattern_mode: str,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    excluded_zodiacs: set[str] | None = None,
    aba_zodiacs: set[str] | None = None,
) -> list[list[int]]:
    """公开四象限选号结果，供规则审计和测试使用。"""
    zodiac_map = dict(zodiac_map or {})
    if excluded_zodiacs:
        zodiac_map = {
            n: (z if z not in excluded_zodiacs else f"__excluded_{n}")
            for n, z in zodiac_map.items()
        }
    groups = _select_quadrants(
        normalize_pattern_mode(pattern_mode),
        missing_days,
        zodiac_map,
        latest_number=49,
        aba_zodiacs=set(aba_zodiacs or set()),
    )
    return [groups[key] for key, _ in QUADRANTS]


def _required_pattern_numbers(
    pattern_mode: str,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    aba_zodiacs: set[str] | None = None,
) -> set[int]:
    if normalize_pattern_mode(pattern_mode) not in QUADRANT_QUOTAS:
        return set()
    return {
        n
        for group in _pattern_priority_groups(
            pattern_mode, missing_days, zodiac_map, aba_zodiacs=aba_zodiacs
        )
        for n in group
    }


def _allocate_multi_tiers(
    pattern_mode: str,
    selected: list[int],
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
) -> dict[str, list[int]]:
    slots: list[dict[str, Any]] = []
    order = 0
    for role in ("primary", "secondary", "defense"):
        count = int(PATTERN_CONFIG[pattern_mode]["tiers"][role]["count"])
        candidates = [
            n for n in selected if role != "secondary" or missing_days.get(n, 999) <= 80
        ]
        key: Callable[[int], tuple] = (
            (lambda n: _primary_order(missing_days.get(n, 999), n))
            if role == "primary"
            else (lambda n: _support_order(missing_days.get(n, 999), n))
        )
        candidates.sort(key=key)
        for index in range(count):
            slots.append(
                {
                    "name": f"{role}_{index}",
                    "group": role,
                    "candidates": candidates,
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
    pool = [n for n in range(1, 50) if n != latest_number]

    def common_ok(n: int, slot: str) -> bool:
        days = missing_days.get(n, 999)
        if 20 <= days <= 35:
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

    def defense_camp_ok(n: int) -> bool:
        if not z6_set:
            return True
        in_z6 = zodiac_map.get(n, "") in z6_set
        return in_z6 if camp_direction == "heat" else not in_z6

    cold = cold_defense_num
    if cold is None or cold == latest_number or missing_days.get(cold, 0) <= 80:
        raise _no_solution("6码模式", "防守档缺少最冷极寒号（>80天）")
    mid = [
        n for n in pool
        if 36 <= missing_days.get(n, 999) <= 50 and defense_camp_ok(n) and common_ok(n, "defense")
    ]
    mid.sort(key=lambda n: _support_order(missing_days[n], n))
    if len(mid) < 2:
        raise _no_solution("6码模式", f"防守档需2个36-50天中深水号，当前仅{len(mid)}个")

    def primary_candidates(relax_range: bool, relax_zodiac: bool) -> list[int]:
        required = None if relax_zodiac else (return_zodiac or primary_zodiac_required)
        result = []
        for n in pool:
            if not common_ok(n, "primary"):
                continue
            days = missing_days.get(n, 999)
            zodiac = zodiac_map.get(n, "")
            if required and zodiac != required:
                continue
            if aba_zodiacs:
                band_ok = days > 60 if relax_range else days > 80
            elif return_zodiac:
                band_ok = not (20 <= days <= 35) if relax_range else (days > 80 or 10 <= days <= 15)
            else:
                band_ok = days > 80 or 1 <= days <= 9
                if required and 10 <= days <= 20:
                    band_ok = True
            if band_ok:
                result.append(n)
        result.sort(key=lambda n: _primary_order(missing_days.get(n, 999), n))
        return result

    attempts: list[tuple[bool, bool]] = [(False, False)]
    if return_zodiac or aba_zodiacs:
        attempts.append((True, False))
    if primary_zodiac_required and not return_zodiac:
        attempts.append((False, True))

    for relax_range, relax_zodiac in attempts:
        primary = primary_candidates(relax_range, relax_zodiac)
        if not primary:
            continue
        shallow = [
            n for n in pool if 10 <= missing_days.get(n, 999) <= 15 and common_ok(n, "secondary")
        ]
        deep = [
            n for n in pool if 40 <= missing_days.get(n, 999) <= 60 and common_ok(n, "secondary")
        ]
        shallow.sort(key=lambda n: _support_order(missing_days[n], n))
        deep.sort(key=lambda n: _support_order(missing_days[n], n))
        slots = [
            {"name": "primary_0", "candidates": primary, "order": 0},
            {"name": "secondary_0", "candidates": shallow, "order": 1},
            {"name": "secondary_1", "candidates": deep, "order": 2},
            {"name": "defense_0", "candidates": [cold], "order": 3},
            {"name": "defense_1", "group": "mid_defense", "candidates": mid, "order": 4},
            {"name": "defense_2", "group": "mid_defense", "candidates": mid, "order": 5},
        ]
        solved = _solve_slots(slots, zodiac_map)
        if solved is not None:
            return {
                role: [solved[f"{role}_{index}"] for index in range(count)]
                for role, count in (("primary", 1), ("secondary", 2), ("defense", 3))
            }
    raise _no_solution(
        "6码模式",
        "主攻、浅温/深水中坚及极寒/中深水防守在号码互斥和同肖上限下冲突",
    )


def _make_reasons(
    pattern_mode: str,
    tiers: dict[str, list[int]],
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
    aba_zodiacs: set[str],
    cold_defense_num: int | None,
) -> dict[int, str]:
    all_numbers = [n for numbers in tiers.values() for n in numbers]
    zodiac_members: dict[str, list[int]] = {}
    for n in all_numbers:
        zodiac = zodiac_map.get(n, "")
        if zodiac:
            zodiac_members.setdefault(zodiac, []).append(n)
    role_labels = {"primary": "主攻", "secondary": "中坚", "defense": "防守"}
    reasons: dict[int, str] = {}
    for role, numbers in tiers.items():
        for n in numbers:
            days = missing_days.get(n, 999)
            zodiac = zodiac_map.get(n, "")
            parts = [f"遗漏{days}天", _quadrant_label(days), f"{role_labels[role]}位"]
            if pattern_mode != "6码模式" and zodiac in aba_zodiacs:
                parts.append("ABA回补·非ABA合法候选不足")
            elif pattern_mode != "6码模式" and aba_zodiacs:
                parts.append("避开近3期ABA生肖")
            if n == cold_defense_num and role == "defense":
                parts.append("最冷极寒兜底")
            siblings = [x for x in zodiac_members.get(zodiac, []) if x != n]
            if siblings:
                parts.append(f"与{siblings[0]:02d}号同肖双保险")
            reasons[n] = "·".join(parts)
    return reasons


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
    **_: Any,
) -> dict[str, Any]:
    """同步生成完整推荐；相同输入必定得到相同号码、金额、理由和投注串基础。"""
    del previous_numbers  # 路由已把 ABA / 阵营等历史信息归约为明确参数
    pattern_mode = normalize_pattern_mode(pattern_mode)
    zodiac_map = dict(zodiac_map or {})
    missing_days = {int(n): int(d) for n, d in missing_days.items()}
    latest_number = int(latest_number)
    if pattern_mode == "6码模式":
        tiers = _allocate_six(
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
        aba_set = set(quadrant_aba_zodiacs or [])
        groups = _select_quadrants(
            pattern_mode, missing_days, zodiac_map, latest_number, aba_set
        )
        selected = [n for key, _ in QUADRANTS for n in groups[key]]
        tiers = _allocate_multi_tiers(pattern_mode, selected, missing_days, zodiac_map)

    _validate_pattern_constraints(
        pattern_mode,
        tiers["primary"],
        tiers["secondary"],
        tiers["defense"],
        missing_days,
        zodiac_map,
        aba_zodiacs if pattern_mode == "6码模式" else None,
    )
    aba_for_reason = set(
        (aba_zodiacs if pattern_mode == "6码模式" else quadrant_aba_zodiacs) or []
    )
    reasons = _make_reasons(
        pattern_mode, tiers, missing_days, zodiac_map, aba_for_reason, cold_defense_num
    )
    picks: list[dict[str, Any]] = []
    for role in ("primary", "secondary", "defense"):
        amount = int(PATTERN_CONFIG[pattern_mode]["tiers"][role]["amount"])
        for n in tiers[role]:
            picks.append({"number": n, "amount": amount, "role": role, "reason": reasons[n]})
    if pattern_mode == "6码模式":
        market_judgment = "本地规则·三线并行，1-2-3分档，20-35天禁区及同肖上限已终检"
    else:
        quota_text = "/".join(map(str, QUADRANT_QUOTAS[pattern_mode]))
        market_judgment = f"本地规则·四象限配额{quota_text}，非ABA优先，同肖最多2注"
    return {
        "picks": picks,
        "pattern_mode": pattern_mode,
        "formation": build_pattern_payload(pattern_mode, picks),
        "market_judgment": market_judgment,
        "logic_brief": "确定性回溯分配·首个完整合法解",
        "attempts": 0,
        "violations": [],
        "ai_context": "",
    }
