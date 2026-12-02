from __future__ import annotations

from collections import Counter

import pytest

from services.rule_engine import (
    EIGHT_POOLS,
    EIGHT_REGULAR_QUOTAS,
    PATTERN_CONFIG,
    POOL_QUOTAS,
    SIX_WARM_CYCLE_QUOTAS,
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
        "days": {1: 90, 2: 9, 3: 45, 4: 50, 5: 20, 6: 35, 7: 40, 8: 60},
    },
    "8码模式": {
        "days": {
            1: 90, 2: 85,
            3: 45, 4: 50,
            5: 4, 6: 3,
            7: 19, 8: 20, 9: 10,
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
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    kwargs = {
        "latest_number": 49,
        "missing_days": days,
        "zodiac_map": zodiac_map,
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
        sum(80 <= days[n] <= 120 for n in numbers),
        sum(40 <= days[n] <= 60 for n in numbers),
        sum(0 <= days[n] <= 9 for n in numbers),
        sum(10 <= days[n] <= 24 for n in numbers),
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
        if tier["count"]:
            assert {p["amount"] for p in group} == {tier["amount"]}

    numbers = [p["number"] for p in picks]
    assert sum(days[n] > 80 for n in numbers) <= (
        3 if pattern_mode == "16码模式" else 1 if pattern_mode == "8码模式" else 2
    )
    if pattern_mode == "8码模式":
        assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)
        assert len(picks) == 8
        assert {p["amount"] for p in picks} == {5}
        assert sum(p["amount"] for p in picks) == 40
        assert {p["role"] for p in picks} == {"defense"}
        assert not result["formation"]["tiers"]["1档"]["numbers"]
        assert not result["formation"]["tiers"]["2档"]["numbers"]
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
    if pattern_mode == "8码模式":
        assert "【8码平推】" in first["ai_context"]
        assert "【1档主攻】" not in first["ai_context"]
    else:
        assert "【1档主攻】" in first["ai_context"]


def test_eight_quota_cannot_be_bypassed():
    result, days = generate_case("8码模式")
    days = dict(days)
    tiers = result["formation"]["tiers"]
    numbers = [pick["number"] for pick in result["picks"]]
    days[numbers[-1]] = 70
    with pytest.raises(RuleEngineError, match="30期动态防连庄期配额失败"):
        _validate_pattern_constraints(
            "8码模式",
            tiers["1档"]["numbers"],
            tiers["2档"]["numbers"],
            tiers["3档"]["numbers"],
            days,
            {},
            None,
            [25, 30, 9],
        )


def test_cold_cap_cannot_be_bypassed_by_direct_validation():
    result, days = generate_case("8码模式")
    days = dict(days)
    tiers = result["formation"]["tiers"]
    numbers = [pick["number"] for pick in result["picks"]]
    for index, number in enumerate(numbers[:2]):
        days[number] = 100 + index

    with pytest.raises(RuleEngineError, match="极寒号最多1个"):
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
    days.update({1: 100, 2: 90, 3: 60, 4: 50, 5: 12, 6: 19, 7: 3, 8: 4, 9: 20, 10: 24, 11: 32, 49: 0})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({1: "鼠", 3: "虎", 5: "兔"})
    groups = _pattern_priority_groups(
        "8码模式", days, zodiac_map, aba_zodiacs={"鼠", "虎", "兔"}
    )
    assert groups == [[2], [4, 3], [7, 8], [6, 9, 5]]


def test_every_pool_prefers_non_aba_when_candidates_are_sufficient():
    days = {n: 70 for n in range(1, 50)}
    days.update({
        1: 100, 2: 90, 3: 85,
        4: 50, 5: 60, 6: 55,
        7: 12, 8: 15, 9: 19,
        10: 1, 11: 2, 12: 7,
        13: 20, 14: 24, 15: 32, 49: 0,
    })
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({2: "鼠", 6: "虎", 9: "兔", 12: "龙"})
    groups = _pattern_priority_groups(
        "8码模式", days, zodiac_map, aba_zodiacs={"鼠", "虎", "兔", "龙"}
    )
    assert groups == [[2], [5, 4], [11, 10], [8, 13, 7]]


def test_true_shortage_is_diagnostic_and_does_not_relax_quota():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 70, 3: 45, 4: 50, 5: 12, 6: 19, 7: 3, 8: 7, 9: 35, 10: 35})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map[3] = zodiac_map[49]
    with pytest.raises(RuleEngineError, match="次级极寒区需1个、仅0个"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map=zodiac_map,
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
    if pattern_mode == "8码模式":
        days.update({n: 121 - n for n in range(1, 9)})
    zodiac_map = dict(zodiac_map or {n: f"生肖{n}" for n in range(1, 50)})
    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map=zodiac_map,
        pattern_mode=pattern_mode,
        cold_defense_num=1 if pattern_mode == "6码模式" else None,
        recent_gap_days=recent_gap_days,
    )
    return result, days


ALL_EXTREME_QUOTAS = {
    "6码模式": (2, 4, 0),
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


def test_eight_warm_cycle_history_keeps_heat_defense_quota():
    result, days = generate_dynamic("8码模式", [25, 30, 9])
    repeated, _ = generate_dynamic("8码模式", [25, 30, 9])
    numbers = [pick["number"] for pick in result["picks"]]

    assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert len(numbers) == 8
    assert {pick["amount"] for pick in result["picks"]} == {5}
    assert sum(pick["amount"] for pick in result["picks"]) == 40
    assert "30期动态防连庄期" in result["market_judgment"]
    assert result == repeated


def test_eight_all_extreme_history_keeps_heat_defense_quota():
    result, days = generate_dynamic("8码模式", [90, 9, None])
    numbers = [pick["number"] for pick in result["picks"]]

    assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert "30期动态防连庄期" in result["market_judgment"]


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
    assert "30期动态防连庄期" in result["market_judgment"]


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
        (0, "recent_hot", True),
        (1, "recent_hot", True),
        (9, "recent_hot", True),
        (10, "recent_hot", False),
        (24, "recent_hot", False),
        (25, "recent_hot", False),
        (9, "shallow_warm", False),
        (10, "shallow_warm", True),
        (19, "shallow_warm", True),
        (20, "shallow_warm", True),
        (24, "shallow_warm", True),
        (25, "shallow_warm", False),
        (80, "extreme_cold", False),
        (81, "extreme_cold", True),
        (79, "secondary_cold", False),
        (80, "secondary_cold", True),
        (120, "secondary_cold", True),
        (121, "secondary_cold", False),
        (131, "secondary_cold", False),
        (39, "deep", False),
        (40, "deep", True),
        (60, "deep", True),
        (61, "deep", False),
    ],
)
def test_eight_pool_boundaries(days, pool, expected):
    assert _in_pool(days, pool) is expected


@pytest.mark.parametrize("boundary", [20, 35])
def test_six_validation_rejects_warm_boundaries(boundary):
    result, days = generate_case("6码模式")
    days = dict(days)
    tiers = result["formation"]["tiers"]
    numbers = [pick["number"] for pick in result["picks"]]
    days[numbers[-1]] = boundary

    with pytest.raises(RuleEngineError, match="禁选20-35天温号"):
        _validate_pattern_constraints(
            "6码模式",
            tiers["1档"]["numbers"],
            tiers["2档"]["numbers"],
            tiers["3档"]["numbers"],
            days,
            {n: f"生肖{n}" for n in range(1, 50)},
            None,
        )


def test_six_recent_two_warm_gaps_unlock_exactly_one_warm_number():
    result, days = generate_case("6码模式", recent_gap_days=[20, 35])
    numbers = [pick["number"] for pick in result["picks"]]

    assert quota_actual(numbers, days) == list(SIX_WARM_CYCLE_QUOTAS)
    assert sum(20 <= days[n] <= 35 for n in numbers) == 1
    assert result["formation"]["tiers"]["3档"]["numbers"][1] == 49
    assert "温号回补期" in result["market_judgment"]


@pytest.mark.parametrize("recent_gap_days", [[20, 19], [20, None], [20]])
def test_six_warm_pool_stays_banned_without_two_recent_warm_gaps(recent_gap_days):
    result, days = generate_case("6码模式", recent_gap_days=recent_gap_days)
    numbers = [pick["number"] for pick in result["picks"]]

    assert quota_actual(numbers, days) == [2, 4, 0]
    assert all(not 20 <= days[n] <= 35 for n in numbers)
    assert "温号回补期" not in result["market_judgment"]


@pytest.mark.parametrize("camp_direction", ["cold", "heat"])
def test_six_enforces_whole_ticket_camp_filter(camp_direction):
    days = dynamic_days()
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    z6_set = {f"生肖{n}" for n in (1, 9, 17, 18, 19, 20)}
    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map=zodiac_map,
        z6_set=z6_set,
        camp_direction=camp_direction,
        cold_defense_num=1 if camp_direction == "heat" else 2,
        pattern_mode="6码模式",
    )
    numbers = [pick["number"] for pick in result["picks"]]

    assert len(numbers) == 6
    assert all(not 20 <= days[n] <= 35 for n in numbers)
    assert all((zodiac_map[n] in z6_set) == (camp_direction == "heat") for n in numbers)


def generate_eight_case():
    days = dynamic_days()
    days.update({n: 121 - n for n in range(1, 9)})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map[17] = zodiac_map[9]
    z6_set = {f"生肖{n}" for n in (9, 17, 18, 19, 10, 11)}
    result = generate_recommendation(
        latest_number=9,
        missing_days=days,
        zodiac_map=zodiac_map,
        z6_set=z6_set,
        camp_direction="heat",
        pattern_mode="8码模式",
    )
    return result, days, zodiac_map, z6_set


def test_eight_enforces_heat_defense_quota_and_zodiac_caps():
    result, days, zodiac_map, _ = generate_eight_case()
    picks = result["picks"]
    numbers = [pick["number"] for pick in picks]

    assert len(numbers) == 8
    assert numbers == sorted(numbers)
    assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert 9 not in numbers
    assert all(days[n] >= 1 for n in numbers)
    assert all(not 25 <= days[n] <= 35 for n in numbers)
    assert max(Counter(zodiac_map[n] for n in numbers).values()) <= 2
    assert {pick["amount"] for pick in picks} == {5}
    assert sum(pick["amount"] for pick in picks) == 40
    assert "30期动态防连庄期" in result["market_judgment"]


def test_eight_validation_requires_exact_quota_in_every_zone():
    result, days = generate_dynamic("8码模式", [90, 9])
    numbers = [pick["number"] for pick in result["picks"]]
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    groups = [
        [n for n in numbers if 80 <= days[n] <= 120],
        [n for n in numbers if 40 <= days[n] <= 60],
        [n for n in numbers if 1 <= days[n] <= 9],
        [n for n in numbers if 10 <= days[n] <= 24],
    ]

    assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    for zone_numbers, quota in zip(groups, EIGHT_REGULAR_QUOTAS):
        assert len(zone_numbers) == quota
        changed_days = {**days, **{n: 70 for n in zone_numbers}}
        with pytest.raises(RuleEngineError, match="30期动态防连庄期配额失败"):
            _validate_pattern_constraints(
                "8码模式", [], [], numbers, changed_days, zodiac_map, None,
                [90, 9], None, "heat", 49,
            )


def test_eight_allows_one_day_hot_number():
    result, days = generate_case("8码模式")
    numbers = [pick["number"] for pick in result["picks"]]
    hot_number = next(n for n in numbers if 1 <= days[n] <= 9)
    changed_days = {**days, hot_number: 1}

    _validate_pattern_constraints(
        "8码模式", [], [], numbers, changed_days,
        {n: f"生肖{n}" for n in range(1, 50)}, None,
        [90, 9], None, "heat", 49,
    )


def test_eight_validation_rejects_one_hot_plus_four_shallow_or_warm():
    result, days = generate_case("8码模式")
    numbers = [pick["number"] for pick in result["picks"]]
    hot_numbers = [n for n in numbers if 1 <= days[n] <= 9]
    changed_days = {**days, hot_numbers[1]: 12}

    with pytest.raises(RuleEngineError, match="实际为 1/2/1/4"):
        _validate_pattern_constraints(
            "8码模式", [], [], numbers, changed_days,
            {n: f"生肖{n}" for n in range(1, 50)}, None,
            [90, 9], None, "heat", 49,
        )


def test_eight_validation_rejects_all_teen_near_group():
    result, days = generate_case("8码模式")
    numbers = [pick["number"] for pick in result["picks"]]
    hot_numbers = [n for n in numbers if 1 <= days[n] <= 9]
    changed_days = {**days, hot_numbers[0]: 12, hot_numbers[1]: 13}

    with pytest.raises(RuleEngineError, match="实际为 1/2/0/5"):
        _validate_pattern_constraints(
            "8码模式", [], [], numbers, changed_days,
            {n: f"生肖{n}" for n in range(1, 50)}, None,
            [90, 9], None, "heat", 49,
        )


def test_eight_dead_zone_numbers_cannot_backfill_shallow_warm_pool():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 90, 2: 85, 3: 45, 4: 50, 5: 25, 6: 25, 8: 3, 9: 4, 26: 25, 27: 19, 49: 0})
    with pytest.raises(RuleEngineError, match="浅温/温号区需3个、仅1个"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="8码模式",
        )


def test_eight_real_matrix_regression_uses_mathematical_quota_without_hardcoded_picks():
    days = {
        1: 75, 2: 53, 3: 5, 4: 117, 5: 11, 6: 2, 7: 8,
        8: 32, 9: 68, 10: 50, 11: 54, 12: 94, 13: 21, 14: 55,
        15: 24, 16: 78, 17: 27, 18: 48, 19: 45, 20: 10, 21: 26,
        22: 62, 23: 4, 24: 44, 25: 35, 26: 0, 27: 91, 28: 36,
        29: 140, 30: 69, 31: 16, 32: 46, 33: 57, 34: 19, 35: 60,
        36: 38, 37: 115, 38: 12, 39: 97, 40: 40, 41: 9, 42: 23,
        43: 6, 44: 1, 45: 3, 46: 20, 47: 7, 48: 15, 49: 66,
    }
    zodiac_groups = {
        "鼠": [7, 19, 31, 43], "牛": [6, 18, 30, 42],
        "虎": [5, 17, 29, 41], "兔": [4, 16, 28, 40],
        "龙": [3, 15, 27, 39], "蛇": [2, 14, 26, 38],
        "马": [1, 13, 25, 37, 49], "羊": [12, 24, 36, 48],
        "猴": [11, 23, 35, 47], "鸡": [10, 22, 34, 46],
        "狗": [9, 21, 33, 45], "猪": [8, 20, 32, 44],
    }
    zodiac_map = {
        number: zodiac
        for zodiac, group in zodiac_groups.items()
        for number in group
    }

    result = generate_recommendation(
        latest_number=26,
        previous_numbers=[26, 44, 6],
        recent_gap_days=[13],
        missing_days=days,
        zodiac_map=zodiac_map,
        z6_set={"牛", "狗", "猪", "猴", "蛇", "龙"},
        camp_direction="heat",
        cold_defense_num=29,
        pattern_mode="8码模式",
    )
    numbers = [pick["number"] for pick in result["picks"]]

    assert numbers == [13, 23, 33, 35, 38, 39, 45, 48]
    assert eight_quota_actual(numbers, days) == [1, 2, 2, 3]
    assert 26 not in numbers
    assert 38 in numbers and zodiac_map[38] == zodiac_map[26]
    assert max(Counter(zodiac_map[n] for n in numbers).values()) <= 2
    assert {pick["amount"] for pick in result["picks"]} == {5}
    assert sum(pick["amount"] for pick in result["picks"]) == 40


def test_eight_validation_cannot_bypass_absolute_dead_zones():
    result, days, zodiac_map, z6_set = generate_eight_case()
    numbers = [pick["number"] for pick in result["picks"]]

    with pytest.raises(RuleEngineError, match="25-35天死温区"):
        _validate_pattern_constraints(
            "8码模式", [], [], [*numbers[:-1], 34], days, zodiac_map, None,
            [90, 9], z6_set, "heat", 9,
        )


def test_eight_latest_original_requires_thirty_period_gap():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 90, 3: 45, 4: 50, 5: 4, 7: 19, 8: 20, 9: 10, 49: 0})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    kwargs = {
        "latest_number": 49,
        "missing_days": days,
        "zodiac_map": zodiac_map,
        "pattern_mode": "8码模式",
    }

    allowed = generate_recommendation(**kwargs, latest_gap=30)
    numbers = [pick["number"] for pick in allowed["picks"]]
    assert 49 in numbers
    assert eight_quota_actual(numbers, days) == list(EIGHT_REGULAR_QUOTAS)

    with pytest.raises(RuleEngineError, match="遗漏不足30期"):
        _validate_pattern_constraints(
            "8码模式", [], [], numbers, days, zodiac_map, None,
            [29], None, "heat", 49,
        )
    with pytest.raises(RuleEngineError, match="近期热号区需2个、仅1个"):
        generate_recommendation(**kwargs, latest_gap=29)


def test_eight_allows_two_but_rejects_three_previous_zodiac_picks():
    result, days = generate_case("8码模式", recent_gap_days=[90, 9])
    numbers = [pick["number"] for pick in result["picks"]]
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({numbers[0]: "牛", numbers[1]: "牛", 49: "牛"})

    _validate_pattern_constraints(
        "8码模式", [], [], numbers, days, zodiac_map, None,
        [90, 9], set(zodiac_map.values()), "heat", 49,
    )

    zodiac_map[numbers[2]] = "牛"
    with pytest.raises(RuleEngineError, match="同肖最多2注校验失败"):
        _validate_pattern_constraints(
            "8码模式", [], [], numbers, days, zodiac_map, None,
            [90, 9], set(zodiac_map.values()), "heat", 49,
        )


def test_six_latest_number_takes_defense_slot_over_previous_hot_number():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 100, 23: 1, 45: 0, 3: 40, 4: 45, 5: 50, 35: 57, 6: 60})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({23: "猴", 35: "猴", 45: "狗"})
    z6_set = {"猪", "猴", "虎", "蛇", "鼠", "龙"}

    result = generate_recommendation(
        latest_number=45,
        previous_number=23,
        missing_days=days,
        zodiac_map=zodiac_map,
        z6_set=z6_set,
        camp_direction="cold",
        cold_defense_num=1,
        aba_zodiacs=["猴"],
        pattern_mode="6码模式",
    )
    tiers = result["formation"]["tiers"]
    numbers = [pick["number"] for pick in result["picks"]]
    latest_pick = next(pick for pick in result["picks"] if pick["number"] == 45)

    assert tiers["3档"]["numbers"][1] == 45
    assert tiers["3档"]["numbers"][0] != 45
    assert latest_pick["role"] == "defense"
    assert latest_pick["amount"] == 5
    assert "上期号防回马枪" in latest_pick["reason"]
    assert 23 not in numbers
    assert quota_actual(numbers, days) == [2, 4, 0]
    assert all(count <= 2 for count in Counter(zodiac_map[n] for n in numbers).values())
    assert all(zodiac_map[n] not in z6_set for n in numbers)
    assert zodiac_map[tiers["1档"]["numbers"][0]] != "猴"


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
    zodiac_map = {n: "鼠" for n in range(1, 50)}
    zodiac_map[49] = "牛"
    with pytest.raises(RuleEngineError, match="同肖最多2注"):
        generate_dynamic(
            "8码模式", [25, 90, 9], zodiac_map=zodiac_map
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


@pytest.mark.parametrize("camp_direction", ["heat", "cold"])
def test_three_draw_trend_prioritizes_opposite_side_without_changing_quota(camp_direction):
    days = {n: 70 for n in range(1, 50)}
    days.update({28: 100, 30: 110, 32: 120, 37: 130, 39: 140, 41: 150})
    days.update({1: 40, 2: 50, 3: 4, 4: 19, 5: 4, 6: 7, 7: 20, 8: 24, 9: 30, 10: 35, 40: 4})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}

    def generate(previous):
        return generate_recommendation(
            latest_number=35,
            previous_numbers=previous,
            missing_days=days,
            zodiac_map=zodiac_map,
            camp_direction=camp_direction,
            pattern_mode="8码模式",
        )

    rising = generate([23, 10])
    falling = generate([40, 45])
    rising_numbers = {pick["number"] for pick in rising["picks"]}
    falling_numbers = {pick["number"] for pick in falling["picks"]}

    assert {n for n in rising_numbers if 80 <= days[n] <= 120} == {32}
    assert {n for n in falling_numbers if 80 <= days[n] <= 120} == {32}
    assert {n for n in rising_numbers if 0 <= days[n] < 10} == {3, 5}
    assert {n for n in falling_numbers if 0 <= days[n] < 10} == {3, 40}
    assert eight_quota_actual(rising_numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert eight_quota_actual(falling_numbers, days) == list(EIGHT_REGULAR_QUOTAS)
    assert "连升反转偏小" in rising["market_judgment"]
    assert "连降反转偏大" in falling["market_judgment"]
