from __future__ import annotations

from collections import Counter

import pytest

from services.rule_engine import (
    EIGHT_POOLS,
    EIGHT_REGULAR_QUOTAS,
    EIGHT_WARM_CYCLE_QUOTAS,
    PATTERN_CONFIG,
    POOL_QUOTAS,
    SIXTEEN_POOLS,
    SIXTEEN_QUOTAS,
    TWELVE_POOLS,
    TWELVE_QUOTAS,
    RuleEngineError,
    _in_pool,
    _pattern_priority_groups,
    _pool_of,
    _trend_reversal,
    _validate_pattern_constraints,
    build_pattern_payload,
    generate_recommendation,
)


CASES = {
    "6码模式": {
        "days": {1: 90, 2: 9, 3: 45, 4: 50, 5: 20, 6: 35},
    },
    "8码模式": {
        "days": {
            1: 90, 2: 85,
            3: 45, 4: 50,
            5: 12, 6: 19,
            7: 3, 8: 7,
        },
    },
    "12码模式": {
        "days": {
            1: 90, 2: 85,
            3: 40, 4: 45, 5: 50, 6: 60,
            7: 10, 8: 12, 9: 15, 10: 19,
            11: 3, 12: 20,
        },
    },
    "16码模式": {
        "days": {
            1: 90, 2: 85, 3: 81,
            4: 40, 5: 45, 6: 50, 7: 55, 8: 60,
            9: 10, 10: 12, 11: 15, 12: 18, 13: 19,
            14: 3, 15: 20, 16: 7,
        },
    },
}


def generate_case(pattern_mode: str, **overrides):
    days = {n: CASES[pattern_mode]["days"].get(n, 70) for n in range(1, 50)}
    days[49] = 0
    kwargs = {
        "latest_number": 49,
        "missing_days": days,
        "zodiac_map": {n: f"生肖{n}" for n in range(1, 50)},
        "pattern_mode": pattern_mode,
        "cold_defense_num": 1 if pattern_mode == "6码模式" else None,
    }
    kwargs.update(overrides)
    return generate_recommendation(**kwargs), days


def quota_actual(numbers, days):
    return [
        sum(days[n] > 80 or 0 <= days[n] < 10 for n in numbers),
        sum(40 <= days[n] <= 60 for n in numbers),
        sum(20 <= days[n] <= 35 for n in numbers),
    ]


def eight_quota_actual(numbers, days):
    return [
        sum(_in_pool(days[n], key) for n in numbers)
        for key, _ in EIGHT_POOLS
    ]


def standard_quota_actual(numbers, days, pattern_mode):
    pools = TWELVE_POOLS if pattern_mode == "12码模式" else SIXTEEN_POOLS
    return [
        sum(_in_pool(days[n], key) for n in numbers)
        for key, _ in pools
    ]


@pytest.mark.parametrize("pattern_mode", list(CASES))
def test_all_patterns_have_exact_tiers_amounts_and_json(pattern_mode):
    result, days = generate_case(pattern_mode)
    picks = result["picks"]
    cfg = PATTERN_CONFIG[pattern_mode]
    assert len(picks) == sum(int(t["count"]) for t in cfg["tiers"].values())
    for role, tier in cfg["tiers"].items():
        group = [p for p in picks if p["role"] == role]
        assert len(group) == tier["count"]
        assert {p["amount"] for p in group} == {tier["amount"]}

    numbers = [p["number"] for p in picks]
    assert sum(days[n] > 80 for n in numbers) <= (3 if pattern_mode == "16码模式" else 2)
    if pattern_mode == "8码模式":
        assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    elif pattern_mode == "12码模式":
        assert standard_quota_actual(numbers, days, pattern_mode) == list(TWELVE_QUOTAS)
        primary_days = [days[pick["number"]] for pick in picks[:2]]
        assert sum(day > 80 for day in primary_days) == 1
        assert sum(0 <= day < 10 for day in primary_days) == 1
    elif pattern_mode == "16码模式":
        assert standard_quota_actual(numbers, days, pattern_mode) == list(SIXTEEN_QUOTAS)
    else:
        assert quota_actual(numbers, days) == list(POOL_QUOTAS[pattern_mode])

    formation = build_pattern_payload(pattern_mode, picks)
    assert result["formation"] == formation
    assert formation["pattern"] == cfg["pattern"]
    for label, role in (("1档", "primary"), ("2档", "secondary"), ("3档", "defense")):
        assert formation["tiers"][label]["numbers"] == [
            p["number"] for p in picks if p["role"] == role
        ]


@pytest.mark.parametrize("pattern_mode", list(CASES))
def test_same_input_repeats_identical_result(pattern_mode):
    first, _ = generate_case(pattern_mode)
    second, _ = generate_case(pattern_mode)
    assert first == second
    assert all(p["reason"] for p in first["picks"])
    assert first["attempts"] == 0
    assert first["violations"] == []
    assert f"【回测阵型】：{pattern_mode}" in first["ai_context"]
    assert "【全量49码遗漏天数】" in first["ai_context"]
    assert "【1档主攻】" in first["ai_context"]


def test_dynamic_quota_cannot_be_bypassed():
    result, days = generate_case("8码模式")
    tiers = result["formation"]["tiers"]
    with pytest.raises(RuleEngineError, match="温号对冲期配额失败"):
        _validate_pattern_constraints(
            "8码模式",
            tiers["1档"]["numbers"],
            tiers["2档"]["numbers"],
            tiers["3档"]["numbers"],
            days,
            {},
            None,
            [25, 90, 9],
        )


def test_cold_cap_cannot_be_bypassed_by_direct_validation():
    result, days = generate_case("8码模式")
    days = dict(days)
    tiers = result["formation"]["tiers"]
    numbers = [pick["number"] for pick in result["picks"]]
    for index, number in enumerate(numbers[:3]):
        days[number] = 100 + index

    with pytest.raises(RuleEngineError, match="极寒号最多2个"):
        _validate_pattern_constraints(
            "8码模式",
            tiers["1档"]["numbers"],
            tiers["2档"]["numbers"],
            tiers["3档"]["numbers"],
            days,
            {},
            None,
        )


def test_twelve_primary_cannot_replace_hot_with_warm():
    result, days = generate_case("12码模式")
    days = dict(days)
    tiers = result["formation"]["tiers"]
    primary = tiers["1档"]["numbers"]
    days[primary[1]] = 25

    with pytest.raises(RuleEngineError, match="10元档必须1个极寒"):
        _validate_pattern_constraints(
            "12码模式",
            primary,
            tiers["2档"]["numbers"],
            tiers["3档"]["numbers"],
            days,
            {},
            None,
        )


def test_aba_ban_remains_absolute_for_six_code_primary():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 100, 2: 90, 3: 12, 4: 45, 5: 36, 6: 37, 7: 38})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({1: "鼠", 2: "鼠"})
    with pytest.raises(RuleEngineError, match="杀ABA"):
        _validate_pattern_constraints(
            "6码模式", [1], [3, 4], [2, 5, 6], days, zodiac_map, ["鼠"]
        )


@pytest.mark.parametrize("pattern_mode", ["8码模式", "12码模式", "16码模式"])
def test_multi_pattern_quota_cannot_be_bypassed(pattern_mode):
    result, days = generate_case(pattern_mode)
    numbers = [p["number"] for p in result["picks"]]
    numbers[-1] = next(n for n in range(1, 50) if days[n] == 70)
    count = PATTERN_CONFIG[pattern_mode]["tiers"]["defense"]["count"]
    primary_count = PATTERN_CONFIG[pattern_mode]["tiers"]["primary"]["count"]
    secondary_count = PATTERN_CONFIG[pattern_mode]["tiers"]["secondary"]["count"]
    with pytest.raises(RuleEngineError, match="配额失败|号码重复"):
        _validate_pattern_constraints(
            pattern_mode,
            numbers[:primary_count],
            numbers[primary_count:primary_count + secondary_count],
            numbers[-count:],
            days,
            {},
            None,
        )


def test_real_defense_regression_now_has_complete_sixteen_allocation():
    days = dynamic_days()
    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
        pattern_mode="16码模式",
        cold_defense_num=10,
    )
    picks = result["picks"]
    selected = [p["number"] for p in picks]
    assert {role: sum(p["role"] == role for p in picks) for role in ("primary", "secondary", "defense")} == {
        "primary": 3, "secondary": 6, "defense": 7,
    }
    assert standard_quota_actual(selected, days, "16码模式") == list(SIXTEEN_QUOTAS)


def test_backtracking_respects_zodiac_cap_across_pools():
    days = dynamic_days()
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({1: "龙", 2: "龙", 3: "龙"})
    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map=zodiac_map,
        pattern_mode="16码模式",
    )
    selected = [p["number"] for p in result["picks"]]
    assert len(selected) == 16
    assert 4 in selected
    assert standard_quota_actual(selected, days, "16码模式") == list(SIXTEEN_QUOTAS)
    counts = Counter(zodiac_map[n] for n in selected)
    assert counts["龙"] == 2


def test_every_pool_backfills_aba_when_candidates_are_insufficient():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 100, 2: 90, 3: 60, 4: 50, 5: 12, 6: 19, 7: 3, 8: 7})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({1: "鼠", 3: "虎", 5: "兔"})
    groups = _pattern_priority_groups(
        "8码模式", days, zodiac_map, aba_zodiacs={"鼠", "虎", "兔"}
    )
    assert groups == [[2, 1], [4, 3], [6, 5], [7, 8], []]


def test_every_pool_prefers_non_aba_when_candidates_are_sufficient():
    days = {n: 70 for n in range(1, 50)}
    days.update({
        1: 90, 2: 100, 3: 85,
        4: 50, 5: 60, 6: 55,
        7: 12, 8: 15, 9: 19,
        10: 1, 11: 2, 12: 7,
    })
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({2: "鼠", 6: "虎", 9: "兔", 12: "龙"})
    groups = _pattern_priority_groups(
        "8码模式", days, zodiac_map, aba_zodiacs={"鼠", "虎", "兔", "龙"}
    )
    assert groups == [[1, 3], [5, 4], [7, 8], [10, 11], []]


def test_true_shortage_is_diagnostic_and_does_not_relax_quota():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 90, 3: 45, 4: 50, 5: 12, 6: 19, 7: 3, 8: 7})
    with pytest.raises(RuleEngineError, match="极寒号需2个、仅1个"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="8码模式",
        )


def dynamic_days():
    days = {n: 70 for n in range(1, 50)}
    days.update({n: 150 - n for n in range(1, 9)})
    days.update({n: 1 + (n - 9) % 7 for n in range(9, 17)})
    days.update({n: 40 + (n - 17) % 21 for n in range(17, 29)})
    days.update({n: 20 + (n - 29) % 16 for n in range(29, 41)})
    days.update({n: 10 + (n - 41) for n in range(41, 50)})
    return days


def generate_dynamic(pattern_mode, recent_gap_days, zodiac_map=None):
    days = dynamic_days()
    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map=zodiac_map or {n: f"生肖{n}" for n in range(1, 50)},
        pattern_mode=pattern_mode,
        cold_defense_num=1 if pattern_mode == "6码模式" else None,
        recent_gap_days=recent_gap_days,
    )
    return result, days


ALL_EXTREME_QUOTAS = {
    "6码模式": (2, 2, 2),
}


@pytest.mark.parametrize("pattern_mode", list(ALL_EXTREME_QUOTAS))
def test_all_extreme_state_has_exact_quota_cold_cap_and_determinism(pattern_mode):
    recent_gap_days = [90, 9, None]
    result, days = generate_dynamic(pattern_mode, recent_gap_days)
    repeated, _ = generate_dynamic(pattern_mode, recent_gap_days)
    numbers = [pick["number"] for pick in result["picks"]]

    assert quota_actual(numbers, days) == list(ALL_EXTREME_QUOTAS[pattern_mode])
    assert sum(days[n] > 80 for n in numbers) <= 2
    assert "近3期全极端" in result["market_judgment"]
    assert result == repeated


def test_eight_warm_cycle_has_exact_quota_and_determinism():
    result, days = generate_dynamic("8码模式", [25, 90, 9])
    repeated, _ = generate_dynamic("8码模式", [25, 90, 9])
    numbers = [pick["number"] for pick in result["picks"]]

    assert eight_quota_actual(numbers, days) == list(EIGHT_WARM_CYCLE_QUOTAS)
    assert len(numbers) == 8
    assert "温号对冲期" in result["market_judgment"]
    assert result == repeated


def test_eight_all_extreme_history_keeps_regular_four_pool_quota():
    result, days = generate_dynamic("8码模式", [90, 9, None])
    numbers = [pick["number"] for pick in result["picks"]]

    assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert "8码常规期" in result["market_judgment"]


@pytest.mark.parametrize(
    "pattern_mode, quotas",
    [("12码模式", TWELVE_QUOTAS), ("16码模式", SIXTEEN_QUOTAS)],
)
@pytest.mark.parametrize("recent_gap_days", [None, [90, 9, None], [25, 90, 9]])
def test_standard_patterns_ignore_old_dynamic_thermal_states(
    pattern_mode, quotas, recent_gap_days
):
    result, days = generate_dynamic(pattern_mode, recent_gap_days)
    repeated, _ = generate_dynamic(pattern_mode, recent_gap_days)
    numbers = [pick["number"] for pick in result["picks"]]

    assert standard_quota_actual(numbers, days, pattern_mode) == list(quotas)
    assert f"{pattern_mode[:2]}码标准期" in result["market_judgment"]
    assert result == repeated


def test_twelve_primary_requires_one_hot_number():
    days = dynamic_days()
    days.update({n: 20 + (n - 9) for n in range(9, 17)})
    with pytest.raises(RuleEngineError, match="10元档需要1个极热号"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="12码模式",
        )


def test_insufficient_recent_history_uses_normal_quota():
    result, days = generate_dynamic("8码模式", [90, 9])
    numbers = [pick["number"] for pick in result["picks"]]

    assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert "8码常规期" in result["market_judgment"]


@pytest.mark.parametrize(
    "days, expected",
    [
        (0, "extreme"),
        (9, "extreme"),
        (10, None),
        (19, None),
        (20, "warm"),
        (35, "warm"),
        (36, None),
        (40, "deep"),
        (60, "deep"),
        (61, None),
        (80, None),
        (81, "extreme"),
    ],
)
def test_pool_boundaries(days, expected):
    assert _pool_of(days) == expected


@pytest.mark.parametrize(
    "days, pool, expected",
    [
        (19, "shallow", True),
        (20, "shallow", False),
        (20, "warm", True),
        (7, "hot", True),
        (8, "hot", False),
        (19, "recent", False),
        (20, "recent", True),
    ],
)
def test_eight_pool_boundaries_are_mutually_exclusive(days, pool, expected):
    assert _in_pool(days, pool) is expected


def test_all_extreme_state_requires_two_warm_numbers():
    days = dynamic_days()
    days.update({n: 70 for n in range(30, 50)})
    with pytest.raises(RuleEngineError, match="温号需2个、仅1个"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="6码模式",
            recent_gap_days=[90, 9, None],
        )


def test_sixteen_rejects_a_fourth_cold_number():
    result, days = generate_case("16码模式")
    days = dict(days)
    tiers = result["formation"]["tiers"]
    numbers = [pick["number"] for pick in result["picks"]]
    for index, number in enumerate(numbers[:4]):
        days[number] = 100 + index

    with pytest.raises(RuleEngineError, match="极寒号最多3个"):
        _validate_pattern_constraints(
            "16码模式",
            tiers["1档"]["numbers"],
            tiers["2档"]["numbers"],
            tiers["3档"]["numbers"],
            days,
            {},
            None,
        )


def test_warm_cycle_does_not_relax_zodiac_cap():
    with pytest.raises(RuleEngineError, match="同肖最多2注"):
        generate_dynamic(
            "8码模式", [25, 90, 9], zodiac_map={n: "鼠" for n in range(1, 50)}
        )


@pytest.mark.parametrize(
    "latest, previous, expected",
    [
        (35, [23, 10], -1),
        (10, [23, 35], 1),
        (35, [23, 23], 0),
        (35, [10], 0),
        (35, [10, 40], 0),
    ],
)
def test_three_draw_trend_reversal_direction(latest, previous, expected):
    assert _trend_reversal(latest, previous) == expected


def test_three_draw_trend_prioritizes_opposite_side_without_changing_quota():
    days = {n: 70 for n in range(1, 50)}
    days.update({28: 100, 30: 110, 32: 120, 37: 130, 39: 140, 41: 150})
    days.update({1: 40, 2: 50, 3: 10, 4: 19, 5: 1, 6: 7})

    def generate(previous):
        return generate_recommendation(
            latest_number=35,
            previous_numbers=previous,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="8码模式",
        )

    rising = generate([23, 10])
    falling = generate([40, 45])
    rising_numbers = {pick["number"] for pick in rising["picks"]}
    falling_numbers = {pick["number"] for pick in falling["picks"]}

    assert {30, 32} <= rising_numbers
    assert {39, 41} <= falling_numbers
    assert eight_quota_actual(rising_numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert eight_quota_actual(falling_numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert "连升反转偏小" in rising["market_judgment"]
    assert "连降反转偏大" in falling["market_judgment"]
