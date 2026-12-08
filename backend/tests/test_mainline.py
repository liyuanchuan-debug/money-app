from __future__ import annotations

import pytest

from services.mainline import QuantLotterySelector


SAMPLE_OMISSION = {
    1: 85, 2: 3, 3: 15, 4: 127, 5: 21, 6: 12, 7: 18, 8: 42,
    9: 78, 10: 60, 11: 64, 12: 104, 13: 8, 14: 1, 15: 34,
    16: 88, 17: 37, 18: 58, 19: 55, 20: 20, 21: 36, 22: 5,
    23: 14, 24: 6, 25: 45, 26: 10, 27: 0, 28: 46, 29: 150,
    30: 79, 31: 26, 32: 56, 33: 67, 34: 29, 35: 70, 36: 48,
    37: 125, 38: 22, 39: 107, 40: 50, 41: 19, 42: 2, 43: 7,
    44: 11, 45: 13, 46: 30, 47: 17, 48: 25, 49: 76,
}


def test_quant_selector_prints_and_validates_all_sample_modes():
    selector = QuantLotterySelector(SAMPLE_OMISSION, last_win_num=27)
    expected_pool_sizes = {
        8: (6, 0, 2),
        12: (6, 4, 2),
        16: (8, 6, 2),
        # 样例仅6个温号，缺少的4个由剩余活跃号补齐。
        24: (16, 6, 2),
    }

    for mode in (8, 12, 16, 24):
        result = selector.generate(mode=mode)
        print(f"{mode}码模式：{result}")
        assert list(result) == [
            "final_codes", "active_pool", "warm_pool", "extreme_pool", "banned_codes"
        ]
        assert len(result["final_codes"]) == mode
        assert result["final_codes"] == sorted(set(result["final_codes"]))
        assert sorted(
            result["active_pool"] + result["warm_pool"] + result["extreme_pool"]
        ) == result["final_codes"]
        assert not set(result["final_codes"]) & set(result["banned_codes"])
        assert all(0 <= SAMPLE_OMISSION[n] <= 25 for n in result["active_pool"])
        assert (
            len(result["active_pool"]),
            len(result["warm_pool"]),
            len(result["extreme_pool"]),
        ) == expected_pool_sizes[mode]


def test_quant_selector_matches_provided_eight_code_sample_and_is_deterministic():
    result = QuantLotterySelector(SAMPLE_OMISSION, last_win_num=27).generate()

    # 37与27同尾、39与27同肖，因此优先于其他极寒号。
    assert result["active_pool"] == [3, 6, 13, 22, 23, 24]
    assert result["warm_pool"] == []
    assert result["extreme_pool"] == [37, 39]
    assert result["final_codes"] == [3, 6, 13, 22, 23, 24, 37, 39]
    assert result["banned_codes"] == [
        8, 9, 10, 11, 18, 19, 25, 28, 30, 32, 33, 35, 36, 40, 49
    ]
    assert QuantLotterySelector(SAMPLE_OMISSION, 27).generate(8) == result


def test_quant_selector_prioritizes_hot_tail_before_last_win_links():
    result = QuantLotterySelector(
        SAMPLE_OMISSION,
        last_win_num=27,
        tail_heat={2: 4, 7: 3, 9: 2},
    ).generate(8)

    # 12的2尾近30期出现4次，先于37的7尾3次与39的9尾2次。
    assert result["extreme_pool"] == [12, 37]
    assert 39 not in result["final_codes"]


def test_quant_selector_respects_active_group_boundaries():
    days = {number: 40 for number in range(1, 50)}
    days.update({
        1: 80, 2: 90, 3: 0, 4: 5, 5: 15, 6: 16, 7: 25,
        8: 26, 9: 39, 10: 4, 11: 12,
    })

    result = QuantLotterySelector(days).generate(8)

    assert result["active_pool"] == [3, 4, 5, 6, 10, 11]
    assert result["extreme_pool"] == [1, 2]  # 输出升序；选择时2因遗漏更大而先入选
    assert result["warm_pool"] == []
    assert 8 not in result["final_codes"]


def test_quant_selector_uses_warm_numbers_when_extreme_pool_is_short():
    days = {number: 79 for number in range(1, 50)}
    days.update({1: 100, 2: 5, 3: 6, 4: 7, 5: 8, 6: 9, 7: 10, 8: 26, 9: 27})

    result = QuantLotterySelector(days).generate(8)

    assert result["active_pool"] == [2, 3, 4, 5, 6, 7]
    assert result["extreme_pool"] == [1]
    assert result["warm_pool"] == [8]
    assert result["final_codes"] == list(range(1, 9))


@pytest.mark.parametrize(
    ("boundary", "is_banned"),
    [(39, False), (40, True), (79, True), (80, False)],
)
def test_quant_selector_dead_water_filter_includes_both_boundaries(boundary, is_banned):
    days = {number: 0 for number in range(1, 50)}
    days[1] = boundary

    result = QuantLotterySelector(days).generate(8)

    assert (1 in result["banned_codes"]) is is_banned
    assert not any(40 <= days[n] <= 79 for n in result["final_codes"])


def test_quant_selector_final_guard_rejects_any_dead_water_number():
    selector = QuantLotterySelector(SAMPLE_OMISSION)

    with pytest.raises(ValueError, match="最终阵型包含40–79天绝对死水号：08、30"):
        selector._assert_no_dead_water([3, 8, 30], selector.omission_data)


def test_quant_selector_rejects_instead_of_using_dead_water_or_duplicates():
    days = {number: 40 for number in range(1, 50)}
    days.update({1: 80, 2: 3, 3: 5, 4: 6, 5: 7, 6: 8, 7: 9})

    with pytest.raises(ValueError, match="合法号码不足8个"):
        QuantLotterySelector(days).generate(8)


@pytest.mark.parametrize("mode", [0, 6, 9, 32])
def test_quant_selector_rejects_unsupported_modes(mode):
    with pytest.raises(ValueError, match="仅支持"):
        QuantLotterySelector(SAMPLE_OMISSION).generate(mode)
