from __future__ import annotations

import pytest

from services.mainline import QuantLotterySelector
from services.rule_engine import (
    PATTERN_CONFIG,
    RuleEngineError,
    _select_heavy_picks,
    _validate_pattern_constraints,
    build_pattern_payload,
    generate_recommendation,
)


DAYS = {
    1: 85, 2: 3, 3: 15, 4: 127, 5: 21, 6: 12, 7: 18, 8: 42,
    9: 78, 10: 60, 11: 64, 12: 104, 13: 8, 14: 1, 15: 34,
    16: 88, 17: 37, 18: 58, 19: 55, 20: 20, 21: 36, 22: 5,
    23: 14, 24: 6, 25: 45, 26: 10, 27: 0, 28: 46, 29: 150,
    30: 79, 31: 26, 32: 56, 33: 67, 34: 29, 35: 70, 36: 48,
    37: 125, 38: 22, 39: 107, 40: 50, 41: 19, 42: 2, 43: 7,
    44: 11, 45: 13, 46: 30, 47: 17, 48: 25, 49: 76,
}

# 26蛇、27/39龙、17/29虎；02/14/26同肖，用于构造用户给出的主线样例。
_ZODIAC_SEQUENCE = ["蛇", "龙", "兔", "虎", "牛", "鼠", "猪", "狗", "鸡", "猴", "羊", "马"]
ZODIAC = {n: _ZODIAC_SEQUENCE[(n - 26) % 12] for n in range(1, 50)}


@pytest.mark.parametrize("mode", [8, 12, 16, 24])
def test_all_patterns_use_quant_selector_with_base_amounts_and_json(mode):
    pattern_mode = f"{mode}码模式"
    result = generate_recommendation(
        latest_number=27,
        missing_days=DAYS,
        zodiac_map={n: f"生肖{n}" for n in range(1, 50)},
        pattern_mode=pattern_mode,
        target_period=101,
    )
    expected = QuantLotterySelector(DAYS, 27).generate(mode)
    picks = result["picks"]
    numbers = [pick["number"] for pick in picks]

    assert numbers == expected["final_codes"]
    assert result["final_codes"] == expected["final_codes"]
    assert result["active_pool"] == expected["active_pool"]
    assert result["warm_pool"] == expected["warm_pool"]
    assert result["extreme_pool"] == expected["extreme_pool"]
    assert result["banned_codes"] == expected["banned_codes"]
    assert len(picks) == mode
    assert {pick["base_amount"] for pick in picks} == {5}
    heavy_total = sum(pick["add_amount"] for pick in result["heavy_picks"])
    assert sum(pick["amount"] for pick in picks) == mode * 5 + heavy_total
    assert all(pick["amount"] == 5 + pick["add_amount"] for pick in picks)
    assert len({pick["number"] for pick in result["heavy_picks"]}) == len(result["heavy_picks"])
    assert all(pick["number"] in numbers for pick in result["heavy_picks"])
    assert {pick["role"] for pick in picks} == {"defense"}
    assert all(pick["reason"] for pick in picks)
    assert all(not 40 <= DAYS[n] <= 79 for n in numbers)

    cfg = PATTERN_CONFIG[pattern_mode]
    formation = build_pattern_payload(pattern_mode, picks)
    assert result["formation"] == formation
    assert formation["pattern"] == cfg["pattern"]
    assert formation["tiers"]["1档"]["numbers"] == []
    assert formation["tiers"]["2档"]["numbers"] == []
    assert formation["tiers"]["3档"]["numbers"] == numbers
    assert f"【回测阵型】：{pattern_mode}" in result["ai_context"]
    assert "【40-79天死水禁选】" in result["ai_context"]
    assert "双极轮动" in result["market_judgment"]
    assert result["attempts"] == 0
    assert result["violations"] == []


@pytest.mark.parametrize("pattern", ["8", "8码", "8码模式", None])
def test_eight_pattern_input_aliases_are_deterministic(pattern):
    kwargs = {
        "latest_number": 27,
        "missing_days": DAYS,
        "zodiac_map": {n: f"生肖{n}" for n in range(1, 50)},
    }
    first = generate_recommendation(pattern_mode=pattern, **kwargs)
    second = generate_recommendation(pattern_mode=pattern, **kwargs)
    assert first == second
    assert first["pattern_mode"] == "8码模式"


def test_engine_passes_hot_tail_priority_to_extreme_selection():
    result = generate_recommendation(
        latest_number=27,
        missing_days=DAYS,
        pattern_mode="8码模式",
        tail_heat={2: 4, 7: 3, 9: 2},
    )

    assert result["extreme_pool"] == [12, 37]
    assert 12 in result["final_codes"]
    assert "极寒热尾/同肖同尾优先" in result["market_judgment"]
    assert "近30期热尾次数降序 → 上期同肖/同尾 → 遗漏天数降序" in result["logic_brief"]
    reasons = {pick["number"]: pick["reason"] for pick in result["picks"]}
    assert "2尾近30期4次" in reasons[12]
    assert "7尾近30期3次·上期同尾优先" in reasons[37]


def test_old_zodiac_caps_trends_and_recent_states_do_not_change_selection():
    base = generate_recommendation(
        latest_number=27,
        missing_days=DAYS,
        zodiac_map={n: "鼠" for n in range(1, 50)},
        pattern_mode="8码模式",
    )
    changed = generate_recommendation(
        latest_number=27,
        missing_days=DAYS,
        zodiac_map={n: "鼠" for n in range(1, 50)},
        pattern_mode="8码模式",
        previous_numbers=[3, 2],
        recent_gap_days=[25, 30, 9],
        quadrant_aba_zodiacs=["鼠"],
        camp_direction="cold",
        cold_defense_num=1,
    )
    assert changed["final_codes"] == base["final_codes"]
    assert changed["market_judgment"] == base["market_judgment"]


def test_engine_uses_warm_fallback_and_never_returns_partial_ticket():
    days = {number: 40 for number in range(1, 50)}
    days.update({1: 100, 2: 5, 3: 6, 4: 7, 5: 8, 6: 9, 7: 10, 8: 26, 9: 27})
    result = generate_recommendation(
        latest_number=27,
        missing_days=days,
        pattern_mode="8码模式",
    )
    assert result["final_codes"] == list(range(1, 9))
    assert result["warm_pool"] == [8]
    assert result["extreme_pool"] == [1]

    days.update({8: 40, 9: 79})
    with pytest.raises(RuleEngineError, match="合法号码不足8个"):
        generate_recommendation(
            latest_number=27,
            missing_days=days,
            pattern_mode="8码模式",
        )


def test_eight_validation_enforces_exact_count_uniqueness_and_dead_water_ban():
    days = {n: 10 for n in range(1, 50)}
    with pytest.raises(RuleEngineError, match="应为8"):
        _validate_pattern_constraints("8码模式", [], [], [1], days)
    with pytest.raises(RuleEngineError, match="号码重复"):
        _validate_pattern_constraints("8码模式", [], [], [1, 1, 2, 3, 4, 5, 6, 7], days)
    days[5] = 79
    with pytest.raises(RuleEngineError, match="死水号"):
        _validate_pattern_constraints("8码模式", [], [], list(range(1, 9)), days)


def test_dynamic_heavy_picks_follow_mainline_links_and_merge_amounts():
    result = generate_recommendation(
        latest_number=27,
        previous_numbers=[2, 14, 42, 38],
        missing_days=DAYS,
        zodiac_map=ZODIAC,
        pattern_mode="16码模式",
    )

    heavy = result["heavy_picks"]
    assert [(p["number"], p["label"]) for p in heavy] == [
        (26, "绝杀主攻"),
        (39, "极寒接力"),
        (17, "同尾奇兵"),
        # 29不在平推票内；当前票内最大遗漏是37的125天。
        (37, "明牌妖王"),
    ]
    assert [p["add_amount"] for p in heavy] == [10, 10, 5, 5]
    assert 29 not in result["final_codes"]
    assert all(p["number"] != 29 for p in heavy)
    amounts = {p["number"]: p["amount"] for p in result["picks"]}
    assert {n: amounts[n] for n in (26, 39, 17, 37)} == {
        26: 15, 39: 15, 17: 10, 37: 10,
    }
    assert sum(amounts.values()) == 16 * 5 + 30 == 110
    assert "基础平推（16码）" in result["heavy_copy_text"]
    assert "26（绝杀主攻）：再加10元，单压15元" in result["heavy_copy_text"]
    assert "加注小计：30元；总投注：110元" in result["heavy_copy_text"]
    assert "【重炮加注】：26(绝杀主攻)额外+10元" in result["ai_context"]


@pytest.mark.parametrize(
    ("mode", "expected_count"),
    [(8, 2), (12, 3), (16, 4), (24, 4)],
)
def test_heavy_counts_follow_mode_limits_without_forcing_unqualified_numbers(mode, expected_count):
    result = generate_recommendation(
        latest_number=27,
        previous_numbers=[2, 14, 42, 38],
        missing_days=DAYS,
        zodiac_map=ZODIAC,
        pattern_mode=f"{mode}码模式",
    )
    # 当前样例24码只有4个合格题材；其余2个绝不拿普通平推号凑数。
    assert len(result["heavy_picks"]) == expected_count
    assert len(result["heavy_picks"]) <= {8: 2, 12: 3, 16: 4, 24: 6}[mode]


def test_24_mode_selects_six_when_enough_qualified_candidates_exist():
    days = {n: 0 for n in range(1, 50)}
    days.update({3: 10, 6: 11, 13: 12, 17: 37, 37: 125, 39: 107})
    selection = {
        "final_codes": [3, 6, 13, 17, 37, 39],
        "active_pool": [3, 6, 13],
        "warm_pool": [17],
        "extreme_pool": [37, 39],
        "banned_codes": [],
    }
    heavy = _select_heavy_picks(
        selection=selection,
        missing_days=days,
        latest_number=27,
        previous_numbers=[2, 14],
        zodiac_map={n: "蛇" for n in range(1, 50)},
        limit=6,
    )
    assert [(p["number"], p["label"]) for p in heavy] == [
        (3, "绝杀主攻"),
        (39, "极寒接力"),
        (17, "同尾奇兵"),
        (37, "明牌妖王"),
        (6, "绝杀主攻"),
        (13, "绝杀主攻"),
    ]


def test_heavy_slots_are_skipped_instead_of_forcing_four_numbers():
    # 唯一的极寒号39先被极寒接力选中，明牌妖王不能重复占同号。
    selection = {
        "final_codes": [3, 17, 39],
        "active_pool": [3],
        "warm_pool": [17],
        "extreme_pool": [39],
        "banned_codes": [],
    }
    heavy = _select_heavy_picks(
        selection=selection,
        missing_days={n: DAYS[n] for n in range(1, 50)},
        latest_number=27,
        previous_numbers=[],
        zodiac_map=ZODIAC,
    )
    assert [(p["number"], p["label"]) for p in heavy] == [
        (39, "极寒接力"),
        (17, "同尾奇兵"),
    ]


def test_legacy_six_mode_is_not_a_wealth_password_option():
    with pytest.raises(RuleEngineError, match="仅支持8、12、16、24"):
        generate_recommendation(
            latest_number=27,
            missing_days=DAYS,
            pattern_mode="6码模式",
        )
