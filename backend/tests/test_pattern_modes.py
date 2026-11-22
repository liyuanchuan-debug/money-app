from __future__ import annotations

from collections import Counter

import pytest

from services.rule_engine import (
    PATTERN_CONFIG,
    QUADRANT_QUOTAS,
    RuleEngineError,
    _pattern_priority_groups,
    _validate_pattern_constraints,
    build_pattern_payload,
    generate_recommendation,
)


CASES = {
    "6码模式": {
        "days": {1: 90, 2: 12, 3: 45, 4: 36, 5: 37, 6: 38, 7: 95},
    },
    "8码模式": {
        "days": {1: 90, 2: 85, 3: 45, 4: 50, 5: 12, 6: 14, 7: 3, 8: 7},
    },
    "12码模式": {
        "days": {
            1: 90, 2: 85, 3: 100, 4: 110,
            5: 40, 6: 45, 7: 60,
            8: 8, 9: 12, 10: 15,
            11: 1, 12: 7,
        },
    },
    "16码模式": {
        "days": {
            1: 81, 2: 85, 3: 90, 4: 100, 5: 110,
            6: 41, 7: 45, 8: 50, 9: 60,
            10: 8, 11: 12, 12: 14, 13: 15,
            14: 1, 15: 3, 16: 7,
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
        sum(days[n] > 80 for n in numbers),
        sum(40 <= days[n] <= 60 for n in numbers),
        sum(8 <= days[n] <= 15 for n in numbers),
        sum(1 <= days[n] <= 7 for n in numbers),
    ]


@pytest.mark.parametrize("pattern_mode", list(CASES))
def test_all_patterns_have_exact_tiers_amounts_and_json(pattern_mode):
    result, days = generate_case(pattern_mode)
    picks = result["picks"]
    cfg = PATTERN_CONFIG[pattern_mode]
    assert len(picks) == sum(int(t["count"]) for t in cfg["tiers"].values())
    assert not any(20 <= days[p["number"]] <= 35 for p in picks)
    for role, tier in cfg["tiers"].items():
        group = [p for p in picks if p["role"] == role]
        assert len(group) == tier["count"]
        assert {p["amount"] for p in group} == {tier["amount"]}

    if pattern_mode in QUADRANT_QUOTAS:
        assert quota_actual([p["number"] for p in picks], days) == list(
            QUADRANT_QUOTAS[pattern_mode]
        )
    else:
        assert [p["number"] for p in picks] == [7, 2, 3, 1, 6, 5]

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


def test_death_zone_cannot_be_bypassed():
    days = {n: 10 for n in range(1, 50)}
    days[3] = 25
    with pytest.raises(RuleEngineError, match="死刑区"):
        _validate_pattern_constraints(
            "6码模式", [1], [2, 3], [4, 5, 6], days, {}, None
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
        1: 9, 2: 44, 6: 96, 8: 135, 10: 136, 13: 12, 15: 2,
        16: 91, 18: 45, 21: 58, 22: 1, 24: 110, 25: 44, 27: 50,
        31: 55, 37: 1, 38: 125, 39: 11, 40: 2, 41: 94, 44: 4,
        47: 42, 48: 14,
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
    assert quota_actual(selected, days) == [5, 4, 4, 3]


def test_backtracking_respects_zodiac_cap_across_quadrants():
    days = {n: 10 for n in range(1, 50)}
    days.update({4: 111, 6: 113, 12: 88, 27: 85, 29: 134, 37: 109, 39: 91})
    days.update({3: 8, 5: 5, 7: 2, 20: 4, 26: 7, 38: 6, 41: 3, 47: 1, 48: 9})
    days.update({1: 60, 2: 50, 8: 40, 9: 41})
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
    assert quota_actual(selected, days) == [5, 4, 4, 3]
    counts = Counter(zodiac_map[n] for n in selected)
    assert counts["龙"] <= 2
    assert counts["虎"] <= 2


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


def test_true_shortage_is_diagnostic_and_does_not_relax_quota():
    days = {n: 70 for n in range(1, 50)}
    days.update({1: 90, 3: 45, 4: 50, 5: 12, 6: 14, 7: 3, 8: 7})
    with pytest.raises(RuleEngineError, match="极寒需2个、仅1个"):
        generate_recommendation(
            latest_number=49,
            missing_days=days,
            zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
            pattern_mode="8码模式",
        )
