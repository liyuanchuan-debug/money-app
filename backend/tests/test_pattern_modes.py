from __future__ import annotations

import pytest

from services.deepseek import (
    PATTERN_CONFIG,
    _parse_and_validate,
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
        "days": {1: 90, 2: 5, 3: 12, 4: 45, 5: 36, 6: 37, 7: 38, 8: 39},
        "tiers": ([1, 2], [3, 4, 5], [6, 7, 8]),
    },
    "12码模式": {
        "days": {
            1: 90, 2: 85, 3: 5, 4: 7, 5: 12, 6: 45,
            7: 36, 8: 37, 9: 38, 10: 39, 11: 40, 12: 41,
        },
        "tiers": ([1, 3, 4], [5, 6, 7, 8], [2, 9, 10, 11, 12]),
    },
    "16码模式": {
        "days": {
            1: 1, 2: 3, 3: 5, 4: 7, 5: 81, 6: 85, 7: 90, 8: 100,
            9: 41, 10: 45, 11: 50, 12: 60, 13: 12, 14: 36, 15: 37, 16: 38,
        },
        "tiers": ([1, 2, 3, 4], [5, 6, 9, 10, 11, 13], [7, 8, 12, 14, 15, 16]),
    },
}


def parse_case(pattern_mode: str):
    case = CASES[pattern_mode]
    days = {n: case["days"].get(n, 10) for n in range(1, 50)}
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


def test_aba_ban_applies_to_every_primary_slot():
    days = {n: 10 for n in range(1, 50)}
    with pytest.raises(ValueError, match="杀ABA"):
        _validate_pattern_constraints(
            "8码模式",
            [1, 2],
            [3, 4, 5],
            [6, 7, 8],
            days,
            {2: "鼠"},
            ["鼠"],
        )


def test_full_coverage_cannot_silently_omit_required_numbers():
    days = {n: 10 for n in range(1, 50)}
    days[1] = 90
    with pytest.raises(ValueError, match="全包规则失败"):
        _validate_pattern_constraints(
            "12码模式",
            [2, 3, 4],
            [5, 6, 7, 8],
            [9, 10, 11, 12, 13],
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


def test_over_capacity_allows_priority_selection_within_sixteen_slots():
    _validate_pattern_constraints(
        "16码模式",
        [1, 2, 3, 4],
        [5, 6, 7, 8, 9, 10],
        [11, 12, 13, 14, 15, 16],
        overcapacity_days(),
        {},
        None,
    )


def test_over_capacity_cannot_replace_high_priority_or_use_filler_numbers():
    with pytest.raises(ValueError, match="缺少高优先级号码"):
        _validate_pattern_constraints(
            "16码模式",
            [2, 3, 4, 17],
            [5, 6, 7, 8, 9, 10],
            [11, 12, 13, 14, 15, 16],
            overcapacity_days(),
            {},
            None,
        )

    days = overcapacity_days()
    days[31] = 12
    with pytest.raises(ValueError, match="低优先级号码占用名额"):
        _validate_pattern_constraints(
            "16码模式",
            [1, 2, 3, 4],
            [5, 6, 7, 8, 9, 10],
            [11, 12, 13, 14, 15, 31],
            days,
            {},
            None,
        )


def test_parser_accepts_valid_priority_selection_over_capacity():
    days = overcapacity_days()
    parsed = {
        "阵型模式": "16码模式",
        "1档": [{"number": n, "reason": "极寒"} for n in [1, 2, 3, 4]],
        "2档": [{"number": n, "reason": "优先"} for n in [5, 6, 7, 8, 9, 10]],
        "3档": [{"number": n, "reason": "优先"} for n in [11, 12, 13, 14, 15, 16]],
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

    assert len(picks) == 16
    assert len(_required_pattern_numbers("16码模式", days)) == 30


def test_sixteen_priority_repair_keeps_cold_when_zodiac_cap_conflicts():
    days = {n: 10 for n in range(1, 50)}
    cold = {4: 111, 6: 113, 12: 88, 27: 85, 29: 134, 37: 109, 39: 91}
    hot = {3: 8, 5: 5, 7: 2, 20: 4, 26: 7, 38: 6, 41: 3, 47: 1, 48: 9}
    days.update(cold)
    days.update(hot)
    days.update({1: 69, 2: 47})
    zodiac_map = {n: f"生肖{n}" for n in range(1, 50)}
    zodiac_map.update({3: "龙", 27: "龙", 39: "龙", 5: "虎", 29: "虎", 41: "虎"})
    # AI 为守住同肖上限，错误地漏掉极寒 27/29，改选低优先级极热 3/5。
    parsed = {
        "阵型模式": "16码模式",
        "1档": [{"number": n, "reason": "极寒"} for n in [4, 6, 12, 37]],
        "2档": [{"number": n, "reason": "优先"} for n in [39, 3, 5, 7, 20, 26]],
        "3档": [{"number": n, "reason": "优先"} for n in [38, 41, 47, 48, 1, 2]],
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
    assert set(cold) <= selected
    assert not {3, 5} & selected
    assert sum(zodiac_map[n] == "龙" for n in selected) <= 2
    assert sum(zodiac_map[n] == "虎" for n in selected) <= 2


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
