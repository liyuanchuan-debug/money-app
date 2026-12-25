"""连肖组合、触发信号与逐期结算的无未来函数约束。"""

from datetime import date, timedelta

from services import chain


def _history_row(zodiacs, special="虎"):
    return {"zodiac_set": set(zodiacs), "special_zodiac": special}


def test_five_uses_set_heat_and_double_special_heat():
    history = [
        _history_row(["鼠", "马", "羊"], special="虎" if index >= 3 else "兔")
        for index in range(8)
    ]
    picks = chain.five_zodiacs(history)
    assert picks[0] == "虎"  # 近 5 期特码热度翻倍：5 × 2 = 10
    assert "鼠" in picks and "马" in picks and "羊" in picks
    assert len(picks) == len(set(picks)) == 5


def test_anchor_four_uses_highest_amount_then_smallest_number(monkeypatch):
    monkeypatch.setattr(
        chain,
        "hunter_strategy",
        lambda *_args: {"picks": [29, 8, 15], "amounts": [12, 12, 3]},
    )
    history = [_history_row(["鼠", "牛", "虎", "兔", "龙", "蛇"]) for _ in range(8)]
    ticket = chain.anchor_four(
        [{"period": index} for index in range(120)],
        history,
        359,
        date(2026, 12, 24),
    )
    assert ticket is not None
    assert ticket["anchor_number"] == 8
    assert ticket["zodiacs"][0] == ticket["anchor_zodiac"]
    assert len(ticket["zodiacs"]) == len(set(ticket["zodiacs"])) == 4


def test_signal_threshold_and_auxiliary_special_zodiacs():
    active = chain.signal_state([
        _history_row(
            ["鼠", "牛", "虎", "兔", "龙", "蛇"],
            special=["虎", "兔", "龙"][index % 3],
        )
        for index in range(10)
    ])
    assert active["active"] is True
    assert active["average_zodiac_count"] == 6
    assert active["special3_distinct"] is True

    quiet = chain.signal_state([_history_row(["鼠", "牛", "虎", "兔", "龙"]) for _ in range(10)])
    assert quiet["active"] is False
    assert quiet["special3_distinct"] is False


def _keys(period_count: int, last_special_offset: int = 0):
    start = date(2025, 2, 1)
    draws = []
    regular = []
    for index in range(period_count):
        period = index + 1
        special = (index + 42) % 49 + 1
        if index == period_count - 1:
            special = (special + last_special_offset - 1) % 49 + 1
        numbers = tuple((index + 7 * offset) % 49 + 1 for offset in range(6))
        draws.append((period, (start + timedelta(days=index)).isoformat(), special))
        regular.append((period, numbers))
    return tuple(draws), tuple(regular)


def test_replay_ticket_does_not_use_target_draw_and_auto_settles():
    draws, regular = _keys(31)
    report = chain.build_chain_report(draws, regular)
    changed_draws, changed_regular = _keys(31, last_special_offset=3)
    changed = chain.build_chain_report(changed_draws, changed_regular)

    assert report["target_period"] == 32
    assert report["sample"]["settled_periods"] == 1
    assert len(report["tickets"]) == 1  # 4 连肖需至少 120 期重炮历史
    assert report["tickets"][0]["chain_size"] == 5
    assert (
        report["recent_results"][0]["bets"][0]["zodiacs"]
        == changed["recent_results"][0]["bets"][0]["zodiacs"]
    )

    settled = report["recent_results"][0]
    bet = settled["bets"][0]
    assert settled["period"] == 31
    assert bet["hit"] == (set(bet["zodiacs"]) <= set(settled["actual_zodiacs"]))
    stats = report["tickets"][0]["stats_all"]
    assert stats["periods"] == 1
    assert stats["total_profit"] == bet["theoretical_profit"]


def test_contains_horse_odds_and_no_play_settlement():
    ticket = {"chain_size": 4, "zodiacs": ["虎", "马", "蛇", "羊"]}
    hit = chain._settled_bet(ticket, {"虎", "马", "蛇", "羊"}, True)
    assert hit["odds"] == 28
    assert hit["payout"] == 280
    assert hit["profit"] == 270

    skipped = chain._settled_bet(ticket, {"虎", "马", "蛇", "羊"}, False)
    assert skipped["hit"] is True
    assert skipped["stake"] == skipped["payout"] == skipped["profit"] == 0
