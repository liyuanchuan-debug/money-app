from __future__ import annotations

import pytest

from services.deepseek import (
    PATTERN_CONFIG,
    _parse_and_validate,
    _pattern_priority_groups,
    _required_pattern_numbers,
    _validate_pattern_constraints,
    build_pattern_payload,
)


CASES = {
    "6码模式": {
        "days": {1: 90, 2: 12, 3: 45, 4: 36, 5: 37, 6: 38},
        "tiers": ([1], [2, 3], [4, 5, 6]),
    },
    "8码模式": {
        "days": {1: 90, 2: 85, 3: 45, 4: 50, 5: 12, 6: 14, 7: 3, 8: 7},
        "tiers": ([1, 7], [2, 3, 5], [4, 6, 8]),
    },
    "12码模式": {
        "days": {
            1: 90, 2: 85, 3: 100, 4: 110,
            5: 40, 6: 45, 7: 60,
            8: 8, 9: 12, 10: 15,
            11: 1, 12: 7,
        },
        "tiers": ([1, 11], [2, 5, 8, 12], [3, 4, 6, 7, 9, 10]),
    },
    "16码模式": {
        "days": {
            1: 81, 2: 85, 3: 90, 4: 100, 5: 110,
            6: 41, 7: 45, 8: 50, 9: 60,
            10: 8, 11: 12, 12: 14, 13: 15,
            14: 1, 15: 3, 16: 7,
        },
        "tiers": ([1, 14, 15], [2, 3, 6, 7, 10, 11], [4, 5, 8, 9, 12, 13, 16]),
    },
}


def parse_case(pattern_mode: str):
    case = CASES[pattern_mode]
    days = {n: case["days"].get(n, 70) for n in range(1, 50)}
    days[49] = 0
    primary, secondary, defense = case["tiers"]
    parsed = {
        "阵型模式": pattern_mode,
        "1档": [{"number": n, "reason": "测试"} for n in primary],
        "2档": [{"number": n, "reason": "测试"} for n in secondary],
        "3档": [{"number": n, "reason": "测试"} for n in defense],
    }
    picks = _parse_and_validate(
        parsed,
        zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
        extreme_cold_numbers=set(),
        recent_cold_break=set(),
        previous_number=None,
        missing_days=days,
        latest_number=49,
        z6_set=set(),
        allow_extreme_primary=True,
        ban_last_zodiac=False,
        pattern_mode=pattern_mode,
    )
    return picks, days


@pytest.mark.parametrize("pattern_mode", list(CASES))
def test_all_patterns_have_exact_tiers_amounts_and_json(pattern_mode):
    picks, days = parse_case(pattern_mode)
    cfg = PATTERN_CONFIG[pattern_mode]
    assert len(picks) == sum(int(t["count"]) for t in cfg["tiers"].values())
    assert not any(20 <= days[p["number"]] <= 35 for p in picks)
    for role, tier in cfg["tiers"].items():
        group = [p for p in picks if p["role"] == role]
        assert len(group) == tier["count"]
        assert {p["amount"] for p in group} == {tier["amount"]}

    required = _required_pattern_numbers(pattern_mode, days)
    assert required <= {p["number"] for p in picks}
    formation = build_pattern_payload(pattern_mode, picks)
    assert formation["pattern_mode"] == pattern_mode
    assert formation["pattern"] == cfg["pattern"]
    for label, role in (("1档", "primary"), ("2档", "secondary"), ("3档", "defense")):
        assert formation["tiers"][label]["numbers"] == [
            p["number"] for p in picks if p["role"] == role
        ]


def test_death_zone_cannot_be_bypassed():
    days = {n: 10 for n in range(1, 50)}
    days[2] = 25
    with pytest.raises(ValueError, match="死刑区"):
        _validate_pattern_constraints(
            "6码模式", [1], [2, 3], [4, 5, 6], days, {}, None
        )


def test_aba_ban_remains_absolute_for_six_code_primary():
    days = {n: 10 for n in range(1, 50)}
    with pytest.raises(ValueError, match="杀ABA"):
        _validate_pattern_constraints(
            "6码模式", [1], [2, 3], [4, 5, 6], days, {1: "鼠"}, ["鼠"]
        )


def test_multi_pattern_aba_is_priority_not_primary_ban():
    case = CASES["8码模式"]
    days = {n: case["days"].get(n, 70) for n in range(1, 50)}
    primary, secondary, defense = case["tiers"]
    _validate_pattern_constraints(
        "8码模式", primary, secondary, defense, days, {7: "鼠"}, ["鼠"]
    )


@pytest.mark.parametrize("pattern_mode", ["8码模式", "12码模式", "16码模式"])
def test_multi_pattern_quota_cannot_be_bypassed(pattern_mode):
    case = CASES[pattern_mode]
    days = {n: case["days"].get(n, 70) for n in range(1, 50)}
    primary, secondary, defense = case["tiers"]
    with pytest.raises(ValueError, match="配额失败"):
        _validate_pattern_constraints(
            pattern_mode,
            primary,
            secondary,
            [*defense[:-1], 20],
            days,
            {},
            None,
        )


def overcapacity_days():
    days = {n: 10 for n in range(1, 50)}
    for n in range(1, 6):
        days[n] = 90
    for n in range(6, 16):
        days[n] = 5
    for n in range(16, 31):
        days[n] = 50
    return days


def test_sixteen_quota_accepts_exact_five_four_four_three_allocation():
    _validate_pattern_constraints(
        "16码模式",
        [1, 2, 3],
        [4, 16, 17, 18, 19, 31],
        [32, 33, 34, 5, 6, 7, 8],
        overcapacity_days(),
        {},
        None,
    )


def test_sixteen_quota_rejects_cold_or_hot_overfill_and_missing_shallow():
    with pytest.raises(ValueError, match="配额失败.*5/4/4/3"):
        _validate_pattern_constraints(
            "16码模式",
            [1, 2, 3],
            [4, 5, 6, 7, 8, 9],
            [10, 11, 12, 13, 14, 15, 16],
            overcapacity_days(),
            {},
            None,
        )


def test_parser_repairs_ai_to_exact_sixteen_quotas():
    days = overcapacity_days()
    parsed = {
        "阵型模式": "16码模式",
        "1档": [{"number": n, "reason": "极寒"} for n in [1, 2, 3]],
        "2档": [{"number": n, "reason": "极热过多"} for n in [4, 5, 6, 7, 8, 9]],
        "3档": [{"number": n, "reason": "缺少浅温"} for n in [10, 11, 12, 13, 14, 15, 16]],
    }
    picks = _parse_and_validate(
        parsed,
        zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
        extreme_cold_numbers=set(),
        recent_cold_break=set(),
        previous_number=None,
        missing_days=days,
        latest_number=49,
        z6_set=set(),
        allow_extreme_primary=True,
        ban_last_zodiac=False,
        pattern_mode="16码模式",
    )

    selected = {p["number"] for p in picks}
    assert len(picks) == 16
    assert selected == _required_pattern_numbers("16码模式", days)
    quota_actual = [
        sum(days[n] > 80 for n in selected),
        sum(40 <= days[n] <= 60 for n in selected),
        sum(8 <= days[n] <= 15 for n in selected),
        sum(1 <= days[n] <= 7 for n in selected),
    ]
    assert quota_actual == [5, 4, 4, 3]


def test_sixteen_quota_repair_respects_zodiac_cap():
    days = {n: 10 for n in range(1, 50)}
    cold = {4: 111, 6: 113, 12: 88, 27: 85, 29: 134, 37: 109, 39: 91}
    hot = {3: 8, 5: 5, 7: 2, 20: 4, 26: 7, 38: 6, 41: 3, 47: 1, 48: 9}
    days.update(cold)
    days.update(hot)
    days.update({1: 60, 2: 50, 8: 40, 9: 41})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({3: "龙", 27: "龙", 39: "龙", 5: "虎", 29: "虎", 41: "虎"})
    # AI 初始分配极寒、极热过多，代码补位后仍须满足配额与同肖上限。
    parsed = {
        "阵型模式": "16码模式",
        "1档": [{"number": n, "reason": "极寒"} for n in [4, 6, 12]],
        "2档": [{"number": n, "reason": "优先"} for n in [37, 39, 3, 5, 7, 20]],
        "3档": [{"number": n, "reason": "优先"} for n in [26, 38, 41, 47, 48, 1, 2]],
    }

    picks = _parse_and_validate(
        parsed,
        zodiac_map=zodiac_map,
        extreme_cold_numbers=set(),
        recent_cold_break=set(),
        previous_number=None,
        missing_days=days,
        latest_number=49,
        z6_set=set(),
        allow_extreme_primary=True,
        ban_last_zodiac=False,
        pattern_mode="16码模式",
    )

    selected = {p["number"] for p in picks}
    assert len(picks) == 16
    assert sum(days[n] > 80 for n in selected) == 5
    assert sum(40 <= days[n] <= 60 for n in selected) == 4
    assert sum(8 <= days[n] <= 15 for n in selected) == 4
    assert sum(1 <= days[n] <= 7 for n in selected) == 3
    assert 3 in selected
    assert sum(zodiac_map[n] == "龙" for n in selected) <= 2
    assert sum(zodiac_map[n] == "虎" for n in selected) <= 2


def aba_priority_days():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 100, 2: 90, 3: 85})
    days.update({4: 60, 5: 50, 6: 40})
    days.update({7: 8, 8: 9, 9: 10})
    days.update({10: 1, 11: 2, 12: 3})
    return days


def test_every_quadrant_prefers_non_aba_zodiacs():
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({1: "鼠", 4: "鼠", 7: "鼠", 10: "鼠"})
    groups = _pattern_priority_groups(
        "8码模式", aba_priority_days(), zodiac_map, aba_zodiacs={"鼠"}
    )
    assert groups == [[2, 3], [5, 6], [8, 9], [11, 12]]


def test_every_quadrant_backfills_aba_only_when_non_aba_is_insufficient():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 90, 2: 100, 3: 50, 4: 60, 5: 9, 6: 8, 7: 2, 8: 1})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({2: "鼠", 4: "虎", 6: "兔", 8: "龙"})
    groups = _pattern_priority_groups(
        "8码模式", days, zodiac_map, aba_zodiacs={"鼠", "虎", "兔", "龙"}
    )
    assert groups == [[1, 2], [3, 4], [5, 6], [7, 8]]


def test_parser_repairs_each_quadrant_to_non_aba_numbers_first():
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({1: "鼠", 4: "鼠", 7: "鼠", 10: "鼠"})
    parsed = {
        "阵型模式": "8码模式",
        "1档": [{"number": n, "reason": "ABA"} for n in [1, 10]],
        "2档": [{"number": n, "reason": "混合"} for n in [4, 7, 11]],
        "3档": [{"number": n, "reason": "混合"} for n in [2, 5, 8]],
    }
    days = aba_priority_days()
    picks = _parse_and_validate(
        parsed,
        zodiac_map=zodiac_map,
        extreme_cold_numbers=set(),
        recent_cold_break=set(),
        previous_number=None,
        missing_days=days,
        latest_number=49,
        z6_set=set(),
        allow_extreme_primary=True,
        ban_last_zodiac=False,
        quadrant_aba_zodiacs=["鼠"],
        pattern_mode="8码模式",
    )
    assert {p["number"] for p in picks} == _required_pattern_numbers(
        "8码模式", days, zodiac_map, {"鼠"}
    )


def test_quadrant_pool_applies_camp_before_priority_selection():
    days = {n: 70 for n in range(1, 50)}
    days.update({20: 90, 21: 100, 22: 45, 23: 50, 24: 8, 25: 12, 26: 2, 27: 5})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    groups = _pattern_priority_groups(
        "8码模式",
        days,
        zodiac_map,
        allowed_numbers=set(range(20, 28)),
    )
    assert groups == [[21, 20], [23, 22], [24, 25], [26, 27]]


@pytest.mark.parametrize("camp_direction", ["heat", "cold"])
@pytest.mark.parametrize("pattern_mode", ["6码模式", "8码模式", "12码模式", "16码模式"])
def test_normal_market_keeps_every_tier_in_one_camp(pattern_mode, camp_direction):
    case = CASES[pattern_mode]
    days = {n: case["days"].get(n, 70) for n in range(1, 50)}
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    primary, secondary, defense = case["tiers"]
    selected = [*primary, *secondary, *defense]
    camp_numbers = selected if camp_direction == "heat" else [
        n for n in range(1, 50) if n not in selected
    ]
    z6_set = {zodiac_map[n] for n in camp_numbers}
    parsed = {
        "阵型模式": pattern_mode,
        "1档": [{"number": n, "reason": "测试"} for n in primary],
        "2档": [{"number": n, "reason": "测试"} for n in secondary],
        "3档": [{"number": n, "reason": "测试"} for n in defense],
    }
    picks = _parse_and_validate(
        parsed,
        zodiac_map=zodiac_map,
        extreme_cold_numbers={n for n in range(1, 50) if days[n] > 80},
        recent_cold_break=set(),
        previous_number=None,
        missing_days=days,
        latest_number=49,
        z6_set=z6_set,
        camp_direction=camp_direction,
        allow_extreme_primary=True,
        ban_last_zodiac=False,
        pattern_mode=pattern_mode,
    )
    assert all(
        (zodiac_map[p["number"]] in z6_set) == (camp_direction == "heat")
        for p in picks
    )


def test_camp_filter_never_relaxes_to_fill_a_slot():
    case = CASES["8码模式"]
    days = {n: case["days"].get(n, 70) for n in range(1, 50)}
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    primary, secondary, defense = case["tiers"]
    parsed = {
        "阵型模式": "8码模式",
        "1档": [{"number": n, "reason": "测试"} for n in primary],
        "2档": [{"number": n, "reason": "测试"} for n in secondary],
        "3档": [{"number": n, "reason": "测试"} for n in defense],
    }
    with pytest.raises(ValueError, match="primary 无法填充"):
        _parse_and_validate(
            parsed,
            zodiac_map=zodiac_map,
            extreme_cold_numbers={1, 2},
            recent_cold_break=set(),
            previous_number=None,
            missing_days=days,
            latest_number=49,
            z6_set=set(zodiac_map.values()),
            camp_direction="cold",
            allow_extreme_primary=True,
            ban_last_zodiac=False,
            pattern_mode="8码模式",
        )


@pytest.mark.parametrize(
    ("camp_direction", "primary_camp", "z6_numbers", "extreme_exception"),
    [
        ("heat", "cold", {2, 3, 4, 5}, True),
        ("cold", "heat", {1}, False),
    ],
)
def test_bipolar_market_enforces_primary_reversal_and_defense_camp(
    camp_direction, primary_camp, z6_numbers, extreme_exception
):
    case = CASES["6码模式"]
    days = {n: case["days"].get(n, 70) for n in range(1, 50)}
    if extreme_exception:
        days[6] = 90
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    z6_set = {zodiac_map[n] for n in z6_numbers}
    primary, secondary, defense = case["tiers"]
    parsed = {
        "阵型模式": "6码模式",
        "1档": [{"number": n, "reason": "测试"} for n in primary],
        "2档": [{"number": n, "reason": "测试"} for n in secondary],
        "3档": [{"number": n, "reason": "测试"} for n in defense],
    }
    picks = _parse_and_validate(
        parsed,
        zodiac_map=zodiac_map,
        extreme_cold_numbers={n for n in range(1, 50) if days[n] > 80},
        recent_cold_break=set(),
        previous_number=None,
        missing_days=days,
        latest_number=49,
        z6_set=z6_set,
        camp_direction=camp_direction,
        primary_camp=primary_camp,
        bipolar_lock=True,
        cold_defense_num=6 if extreme_exception else None,
        allow_extreme_primary=True,
        ban_last_zodiac=False,
        pattern_mode="6码模式",
    )
    for pick in picks:
        in_z6 = zodiac_map[pick["number"]] in z6_set
        if pick["role"] == "primary":
            assert in_z6 == (primary_camp == "heat")
        elif extreme_exception and pick["number"] == 6:
            assert pick["role"] == "defense" and not in_z6
        else:
            assert in_z6 == (camp_direction == "heat")


def test_json_must_echo_requested_pattern_mode():
    with pytest.raises(ValueError, match="阵型模式"):
        _parse_and_validate(
            {"阵型模式": "8码模式"},
            zodiac_map={},
            extreme_cold_numbers=set(),
            recent_cold_break=set(),
            previous_number=None,
            missing_days={n: 10 for n in range(1, 50)},
            latest_number=49,
            pattern_mode="6码模式",
        )
