from __future__ import annotations

from collections import Counter

import pytest

from services.rule_engine import (
    PATTERN_CONFIG,
    POOL_QUOTAS,
    RuleEngineError,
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
            1: 90, 2: 85, 3: 9,
            4: 45, 5: 50, 6: 60,
            7: 20, 8: 35,
        },
    },
    "12码模式": {
        "days": {
            1: 90, 2: 85, 3: 100, 4: 110, 5: 9,
            6: 40, 7: 45, 8: 50, 9: 60,
            10: 20, 11: 25, 12: 35,
        },
    },
    "16码模式": {
        "days": {
            1: 81, 2: 85, 3: 90, 4: 100, 5: 110, 6: 9,
            7: 40, 8: 41, 9: 45, 10: 50, 11: 60,
            12: 20, 13: 22, 14: 25, 15: 30, 16: 35,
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

    assert quota_actual([p["number"] for p in picks], days) == list(
        POOL_QUOTAS[pattern_mode]
    )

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
    assert first["ai_context"] == ""


def test_dynamic_quota_cannot_be_bypassed():
    result, days = generate_case("8码模式")
    tiers = result["formation"]["tiers"]
    with pytest.raises(RuleEngineError, match="温号拉黑期配额失败"):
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
    days = {n: 70 for n in range(1, 50)}
    days.update({
        1: 9, 2: 44, 3: 25, 4: 30, 6: 96, 8: 135, 10: 136, 13: 20,
        15: 2, 16: 91, 18: 45, 21: 58, 22: 1, 24: 110, 25: 44,
        27: 50, 31: 55, 37: 1, 38: 125, 39: 22, 40: 2, 41: 94,
        44: 4, 47: 42, 48: 35,
    })
    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map={n: str(n % 12) for n in range(1, 50)},
        pattern_mode="16码模式",
        cold_defense_num=10,
    )
    picks = result["picks"]
    selected = [p["number"] for p in picks]
    assert {role: sum(p["role"] == role for p in picks) for role in ("primary", "secondary", "defense")} == {
        "primary": 3, "secondary": 6, "defense": 7,
    }
    assert quota_actual(selected, days) == [6, 5, 5]


def test_backtracking_respects_zodiac_cap_across_pools():
    days = {n: 70 for n in range(1, 50)}
    days.update({4: 111, 6: 113, 12: 88, 27: 85, 29: 134, 37: 109, 39: 91})
    days.update({3: 8, 5: 5, 7: 2, 20: 4, 26: 7, 38: 6, 41: 3, 47: 1, 48: 9})
    days.update({1: 60, 2: 50, 8: 40, 9: 41, 11: 45})
    days.update({13: 20, 14: 25, 15: 30, 16: 35, 17: 22})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({3: "龙", 27: "龙", 39: "龙", 5: "虎", 29: "虎", 41: "虎"})
    result = generate_recommendation(
        latest_number=49,
        missing_days=days,
        zodiac_map=zodiac_map,
        pattern_mode="16码模式",
    )
    selected = {p["number"] for p in result["picks"]}
    assert len(selected) == 16
    assert quota_actual(selected, days) == [6, 5, 5]
    counts = Counter(zodiac_map[n] for n in selected)
    assert counts["龙"] <= 2
    assert counts["虎"] <= 2


def test_every_pool_backfills_aba_when_candidates_are_insufficient():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 100, 2: 90, 3: 85, 4: 60, 5: 50, 6: 40, 7: 20, 8: 35})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({1: "鼠", 4: "虎", 7: "兔"})
    groups = _pattern_priority_groups(
        "8码模式", days, zodiac_map, aba_zodiacs={"鼠", "虎", "兔"}
    )
    assert groups == [[2, 3, 1], [5, 6, 4], [8, 7]]


def test_every_pool_prefers_non_aba_when_candidates_are_sufficient():
    days = {n: 70 for n in range(1, 50)}
    days.update({
        1: 90, 2: 100, 3: 85, 4: 9,
        5: 50, 6: 60, 7: 40, 8: 55,
        9: 20, 10: 25, 11: 30,
    })
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({2: "鼠", 8: "虎", 11: "兔"})
    groups = _pattern_priority_groups(
        "8码模式", days, zodiac_map, aba_zodiacs={"鼠", "虎", "兔"}
    )
    assert groups == [[1, 3, 4], [6, 5, 7], [9, 10]]


def test_true_shortage_is_diagnostic_and_does_not_relax_quota():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 90, 4: 45, 5: 50, 6: 60, 7: 20, 8: 35})
    with pytest.raises(RuleEngineError, match="极端号需3个、仅1个"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="8码模式",
        )


def dynamic_days():
    days = {n: 70 for n in range(1, 50)}
    days.update({n: 150 - n for n in range(1, 18)})
    days.update({n: 40 + (n - 18) % 21 for n in range(18, 34)})
    days.update({n: 20 + (n - 34) % 16 for n in range(34, 50)})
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


DYNAMIC_CASES = [
    (
        [25, 90, 9],
        {
            "6码模式": (6, 0, 0),
            "8码模式": (8, 0, 0),
            "12码模式": (12, 0, 0),
            "16码模式": (16, 0, 0),
        },
        "温号拉黑期",
    ),
    (
        [90, 9, None],
        {
            "6码模式": (2, 2, 2),
            "8码模式": (3, 3, 2),
            "12码模式": (6, 4, 2),
            "16码模式": (8, 6, 2),
        },
        "近3期全极端",
    ),
]


@pytest.mark.parametrize("pattern_mode", list(CASES))
@pytest.mark.parametrize("recent_gap_days, expected, label", DYNAMIC_CASES)
def test_dynamic_states_have_exact_quotas_and_stay_deterministic(
    pattern_mode, recent_gap_days, expected, label
):
    result, days = generate_dynamic(pattern_mode, recent_gap_days)
    repeated, _ = generate_dynamic(pattern_mode, recent_gap_days)
    numbers = [pick["number"] for pick in result["picks"]]

    assert quota_actual(numbers, days) == list(expected[pattern_mode])
    assert label in result["market_judgment"]
    assert result == repeated


def test_insufficient_recent_history_uses_normal_quota():
    result, days = generate_dynamic("8码模式", [90, 9])
    numbers = [pick["number"] for pick in result["picks"]]

    assert quota_actual(numbers, days) == list(POOL_QUOTAS["8码模式"])
    assert "常规三足期" in result["market_judgment"]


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


def test_all_extreme_state_requires_two_warm_numbers():
    days = dynamic_days()
    days.update({n: 70 for n in range(35, 50)})
    with pytest.raises(RuleEngineError, match="温号需2个、仅1个"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="8码模式",
            recent_gap_days=[90, 9, None],
        )


def test_blacklist_state_diagnoses_extreme_shortage():
    days = {n: 70 for n in range(1, 50)}
    days.update({n: 100 + n for n in range(1, 8)})
    with pytest.raises(RuleEngineError, match="极端号需8个、仅7个"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="8码模式",
            recent_gap_days=[25, 90, 9],
        )


def test_blacklist_state_does_not_relax_zodiac_cap():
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
    days.update({1: 40, 2: 50, 3: 60, 4: 20, 5: 25, 6: 35})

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

    assert {28, 30, 32} <= rising_numbers
    assert {37, 39, 41} <= falling_numbers
    assert quota_actual(rising_numbers, days) == [3, 3, 2]
    assert quota_actual(falling_numbers, days) == [3, 3, 2]
    assert "连升反转偏小" in rising["market_judgment"]
    assert "连降反转偏大" in falling["market_judgment"]
