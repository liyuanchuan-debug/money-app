from __future__ import annotations

from collections import Counter

import pytest

from services.rule_engine import (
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
    _select_eight_five_rules,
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
            1: 90, 2: 85, 3: 45, 4: 50,
            5: 25, 6: 3, 7: 19, 8: 20, 9: 10, 26: 19,
            37: 5, 38: 45, 39: 50, 40: 60,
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
    if pattern_mode == "8码模式":
        zodiac_map[26] = zodiac_map[49]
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
        assert numbers == [5, 7, 9, 26, 37, 38, 39, 49]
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


def test_eight_validation_rejects_hundred_day_extreme_cold():
    result, days = generate_case("8码模式")
    days = dict(days)
    tiers = result["formation"]["tiers"]
    numbers = [pick["number"] for pick in result["picks"]]
    days[numbers[-1]] = 100
    with pytest.raises(RuleEngineError, match="剔除遗漏≥100天"):
        _validate_pattern_constraints(
            "8码模式",
            tiers["1档"]["numbers"],
            tiers["2档"]["numbers"],
            tiers["3档"]["numbers"],
            days,
            {},
            None,
        )


def test_cold_cap_cannot_be_bypassed_by_direct_validation():
    result, days = generate_case("12码模式")
    days = dict(days)
    tiers = result["formation"]["tiers"]
    numbers = [pick["number"] for pick in result["picks"]]
    for index, number in enumerate(numbers[-3:]):
        days[number] = 100 + index

    with pytest.raises(RuleEngineError, match="极寒号最多2个"):
        _validate_pattern_constraints(
            "12码模式",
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


@pytest.mark.parametrize("pattern_mode", ["12码模式", "16码模式"])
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


@pytest.mark.parametrize("recent_gap_days", [[25, 30, 9], [90, 9, None], [90, 9]])
def test_eight_ignores_old_thermal_states(recent_gap_days):
    result, days = generate_dynamic("8码模式", recent_gap_days)
    repeated, _ = generate_dynamic("8码模式", recent_gap_days)
    numbers = [pick["number"] for pick in result["picks"]]

    assert len(numbers) <= 8
    assert all(days[n] < 100 for n in numbers)
    assert {pick["amount"] for pick in result["picks"]} == {5}
    assert "五铁律动态追踪期" in result["market_judgment"]
    assert result == repeated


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


def test_eight_five_rules_stage_order_and_sorted_output():
    days = {n: 70 for n in range(1, 50)}
    days.update({
        1: 90, 5: 25, 9: 10, 26: 19, 49: 0,
        37: 5, 38: 45, 39: 50, 40: 60,
    })
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map[26] = zodiac_map[49]

    groups = _select_eight_five_rules(days, zodiac_map, 49, [49], None)
    assert groups == {
        "hot_zone": [37, 49, 38, 39],
        "dead_zone": [5],
        "same_zodiac": [26],
        "hot_tail": [9],
        "cold_zone": [1],
        "deep_fill": [],
    }

    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map=zodiac_map,
        recent_numbers=[49],
        pattern_mode="8码模式",
    )
    numbers = [pick["number"] for pick in result["picks"]]
    assert numbers == [1, 5, 9, 26, 37, 38, 39, 49]
    assert sum(pick["amount"] for pick in result["picks"]) == 40
    assert "五铁律动态追踪期" in result["market_judgment"]


def test_eight_dynamic_hot_and_cold_zones_use_recent_thirty():
    days = {n: 70 for n in range(1, 50)}
    days.update({13: 5, 14: 45, 15: 50, 16: 60, 49: 0})
    recent = [13, 14, 15, 16] * 5 + [25, 26, 27, 28, 29] + [37, 38, 39, 40, 41]

    groups = _select_eight_five_rules(
        days,
        {n: f"生肖{n}" for n in range(1, 50)},
        49,
        recent,
        None,
    )
    assert groups["hot_zone"] == [13, 14, 15, 16]
    # 01-12零次为冷区，13-24频次最高为热区。
    assert groups["cold_zone"] == [1]


def test_eight_prioritizes_five_to_twenty_day_warm_hot_candidates():
    days = {n: 70 for n in range(1, 50)}
    days.update({
        2: 12, 3: 15, 5: 25,
        37: 2, 38: 7, 39: 45, 40: 9, 41: 50, 42: 18, 49: 0,
    })
    groups = _select_eight_five_rules(
        days,
        {n: f"生肖{n}" for n in range(1, 50)},
        49,
        [37, 42],
        None,
    )

    assert groups["hot_zone"] == [38, 40, 37, 49]
    assert groups["hot_tail"] == [2]
    assert groups["cold_zone"] == [3]


def test_eight_deprioritizes_forty_to_sixty_day_dead_water():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 45, 2: 50, 3: 2, 4: 7, 5: 60, 49: 0})

    groups = _select_eight_five_rules(
        days,
        {n: f"生肖{n}" for n in range(1, 50)},
        49,
        [1],
        None,
    )

    assert groups["hot_zone"] == [4, 3, 1, 2]


def test_eight_hot_tail_uses_top_two_and_skips_invalid_first_tail():
    days = {n: 70 for n in range(1, 50)}
    for number in (1, 11, 21, 31, 41):
        days[number] = 100
    days[2] = 5

    groups = _select_eight_five_rules(
        days,
        {n: f"生肖{n}" for n in range(1, 50)},
        49,
        [11, 21, 12, 22],
        None,
    )
    assert groups["hot_tail"] == [12]
    assert all(days[n] < 100 for numbers in groups.values() for n in numbers)


@pytest.mark.parametrize("cold_days, expected_tail", [(85, [7]), (120, [7]), (None, [])])
def test_eight_same_zodiac_double_warm_requires_cold(cold_days, expected_tail):
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 5, 5: 25, 6: 25, 49: 0})
    if cold_days is not None:
        days[7] = cold_days
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({5: "蛇", 6: "蛇", 7: "蛇"})

    groups = _select_eight_five_rules(days, zodiac_map, 49, [6, 1], None)

    assert groups["dead_zone"] == [5]
    assert groups["hot_tail"] == expected_tail
    assert 6 not in {n for numbers in groups.values() for n in numbers}
    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map=zodiac_map,
        recent_numbers=[6, 1],
        pattern_mode="8码模式",
    )
    numbers = [pick["number"] for pick in result["picks"]]
    assert 6 not in numbers
    assert (7 in numbers) == (cold_days is not None)


def test_eight_validation_rejects_warm_pair_and_unnecessary_extreme_fallback():
    days = {n: 70 for n in range(1, 50)}
    days.update({5: 25, 6: 25, 7: 120})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({5: "蛇", 6: "蛇", 7: "蛇"})
    with pytest.raises(RuleEngineError, match="同肖双温"):
        _validate_pattern_constraints(
            "8码模式", [], [], [5, 6], days, zodiac_map, None,
        )

    days[6] = 85
    with pytest.raises(RuleEngineError, match="剔除遗漏≥100天"):
        _validate_pattern_constraints(
            "8码模式", [], [], [5, 7], days, zodiac_map, None,
        )


def test_eight_candidate_shortage_returns_partial_ticket():
    days = {n: 100 for n in range(1, 50)}
    days.update({3: 45, 5: 25, 14: 5})
    result = generate_recommendation(
        latest_number=14,
        missing_days=days,
        zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
        recent_numbers=[14],
        pattern_mode="8码模式",
    )

    numbers = [pick["number"] for pick in result["picks"]]
    assert numbers == [3, 5, 14]
    assert sum(pick["amount"] for pick in result["picks"]) == 15
    assert result["formation"]["tiers"]["3档"]["count"] == 3


def test_eight_validation_allows_dead_zone_but_not_eight_plus_numbers():
    days = {n: 10 for n in range(1, 50)}
    _validate_pattern_constraints(
        "8码模式", [], [], [5], {**days, 5: 25},
        {n: f"生肖{n}" for n in range(1, 50)}, None,
    )
    with pytest.raises(RuleEngineError, match="最多8注"):
        _validate_pattern_constraints(
            "8码模式", [], [], list(range(1, 10)), days,
            {n: f"生肖{n}" for n in range(1, 50)}, None,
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


def test_eight_greedy_selection_never_relaxes_zodiac_cap():
    zodiac_map = {n: "鼠" for n in range(1, 50)}
    zodiac_map[49] = "牛"
    result, _ = generate_dynamic(
        "8码模式", [25, 90, 9], zodiac_map=zodiac_map
    )
    numbers = [pick["number"] for pick in result["picks"]]
    assert max(Counter(zodiac_map[n] for n in numbers).values()) <= 2
    assert len(numbers) < 8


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


def test_eight_five_rules_ignore_old_three_draw_trend():
    rising, _ = generate_case(
        "8码模式", previous_numbers=[23, 10], recent_numbers=[49]
    )
    falling, _ = generate_case(
        "8码模式", previous_numbers=[44, 45], recent_numbers=[49]
    )

    assert rising["picks"] == falling["picks"]
    assert rising["market_judgment"] == falling["market_judgment"]
    assert "连升反转" not in rising["market_judgment"]
    assert "连降反转" not in rising["market_judgment"]
