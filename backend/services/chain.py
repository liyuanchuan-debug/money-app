"""连肖票面与无未来函数的回放结算。

连肖只使用每期 6 个平码 + 特码共 7 个号码的生肖集合，与特码 8 码票面完全独立。
4 连肖锚定生产引擎当期重炮号的生肖，再以 decay5 集合热度补足；5 连肖不锚定。
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from functools import lru_cache
from typing import Any, Mapping, Sequence

from services.forward_ledger import hunter_strategy
from services.mark_six import zodiac_label, zodiac_of

ZODIAC_ORDER = ("鼠", "牛", "虎", "兔", "龙", "蛇", "马", "羊", "猴", "鸡", "狗", "猪")
CHAIN_ODDS = {4: (30, 28), 5: (100, 90)}
STAKE = 10
MIN_HISTORY = 30
ANCHOR_MIN_HISTORY = 120
SIGNAL_THRESHOLD = 5.8
RECENT_RESULT_LIMIT = 16

DrawKey = tuple[tuple[int, str, int], ...]
RegularKey = tuple[tuple[int, tuple[int, ...]], ...]


def _as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _zodiac(number: int, draw_date: date) -> str | None:
    return zodiac_label(zodiac_of(int(number), draw_date))


def _ordered(values: set[str]) -> list[str]:
    return [zodiac for zodiac in ZODIAC_ORDER if zodiac in values]


def five_zodiacs(history: Sequence[Mapping[str, Any]]) -> list[str]:
    """近 8 期集合热度 + 2 × 近 5 期特码生肖热度，同分按固定生肖序。"""
    set_heat = Counter(
        zodiac for row in history[-8:] for zodiac in row["zodiac_set"]
    )
    special_heat = Counter(row["special_zodiac"] for row in history[-5:])
    ranked = sorted(
        ZODIAC_ORDER,
        key=lambda zodiac: (
            -(set_heat[zodiac] + 2 * special_heat[zodiac]),
            ZODIAC_ORDER.index(zodiac),
        ),
    )
    return ranked[:5]


def decay_ranking(history: Sequence[Mapping[str, Any]]) -> list[str]:
    """最近一期 age=0，权重 0.5 ** (age/5)；每期每生肖最多计一次。"""
    scores: Counter[str] = Counter()
    for age, row in enumerate(reversed(history)):
        if age > 40:
            break
        for zodiac in row["zodiac_set"]:
            scores[zodiac] += 0.5 ** (age / 5)
    return sorted(
        ZODIAC_ORDER,
        key=lambda zodiac: (-scores[zodiac], ZODIAC_ORDER.index(zodiac)),
    )


def anchor_four(
    all_history: Sequence[Mapping[str, Any]],
    history: Sequence[Mapping[str, Any]],
    target_period: int,
    reference_date: date,
) -> dict[str, Any] | None:
    """重炮号取金额最高者，同额取较小程序号；保持既定回测口径。"""
    if len(all_history) < ANCHOR_MIN_HISTORY or len(history) < 8:
        return None
    entry = hunter_strategy(all_history, {}, int(target_period))
    if not entry:
        return None
    picks = [int(number) for number in entry.get("picks") or []]
    amounts = [int(amount) for amount in entry.get("amounts") or []]
    if not picks or len(picks) != len(amounts):
        return None
    heavy = max(zip(picks, amounts), key=lambda item: (item[1], -item[0]))[0]
    anchor_zodiac = _zodiac(heavy, reference_date)
    if anchor_zodiac is None:
        return None
    fill = [zodiac for zodiac in decay_ranking(history) if zodiac != anchor_zodiac]
    return {
        "chain_size": 4,
        "zodiacs": [anchor_zodiac, *fill[:3]],
        "anchor_number": heavy,
        "anchor_zodiac": anchor_zodiac,
    }


def odds_for(chain_size: int, zodiacs: Sequence[str]) -> int:
    normal, contains_horse = CHAIN_ODDS[chain_size]
    return contains_horse if "马" in zodiacs else normal


def signal_state(history: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    recent = history[-10:]
    available = len(recent) >= 10
    average = (
        sum(len(row["zodiac_set"]) for row in recent) / len(recent)
        if available
        else None
    )
    special_zodiacs = [row["special_zodiac"] for row in history[-3:]]
    special3_distinct = len(history) >= 3 and len(set(special_zodiacs)) == 3
    active = bool(available and average is not None and average >= SIGNAL_THRESHOLD)
    if active:
        reason = f"近 10 期平均生肖集合 {average:.1f}，达到 {SIGNAL_THRESHOLD:.1f}，本期可打"
    elif available:
        reason = f"近 10 期平均生肖集合 {average:.1f}，低于 {SIGNAL_THRESHOLD:.1f}，本期观望"
    else:
        reason = "完整生肖集合不足 10 期，本期观望"
    return {
        "active": active,
        "label": "本期可打" if active else "本期观望",
        "average_zodiac_count": average,
        "threshold": SIGNAL_THRESHOLD,
        "recent_set_sizes": [len(row["zodiac_set"]) for row in recent],
        "recent_special_zodiacs": special_zodiacs,
        "special3_distinct": special3_distinct,
        "auxiliary_label": "近 3 期特码生肖全不同" if special3_distinct else "近 3 期特码生肖有重复，辅助信号偏弱",
        "reason": reason,
    }


def _period(
    draw: Mapping[str, Any], regular_numbers: Sequence[int]
) -> dict[str, Any]:
    draw_date = _as_date(draw["draw_date"])
    special = int(draw["special_number"])
    numbers = [int(number) for number in regular_numbers]
    zodiac_set = {
        zodiac
        for number in [*numbers, special]
        if (zodiac := _zodiac(number, draw_date)) is not None
    }
    special_zodiac = _zodiac(special, draw_date)
    return {
        "period": int(draw["period"]),
        "draw_date": draw_date,
        "regular_numbers": numbers,
        "special_number": special,
        "zodiac_set": zodiac_set,
        "special_zodiac": special_zodiac,
    }


def _settled_bet(
    ticket: Mapping[str, Any], actual: set[str], active: bool
) -> dict[str, Any]:
    zodiacs = list(ticket["zodiacs"])
    chain_size = int(ticket["chain_size"])
    hit = set(zodiacs) <= actual
    odds = odds_for(chain_size, zodiacs)
    stake = STAKE if active else 0
    payout = STAKE * odds if active and hit else 0
    theoretical_payout = STAKE * odds if hit else 0
    return {
        "chain_size": chain_size,
        "zodiacs": zodiacs,
        "contains_horse": "马" in zodiacs,
        "odds": odds,
        "hit": hit,
        "signal_active": active,
        "stake": stake,
        "payout": payout,
        "profit": payout - stake,
        "theoretical_payout": theoretical_payout,
        "theoretical_profit": theoretical_payout - STAKE,
    }


def _summarize(
    results: Sequence[Mapping[str, Any]], chain_size: int, *, signal_only: bool
) -> dict[str, Any]:
    selected: list[Mapping[str, Any]] = []
    for row in results:
        if signal_only and not row["signal"]["active"]:
            continue
        bet = next(
            (item for item in row["bets"] if item["chain_size"] == chain_size), None
        )
        if bet is not None:
            selected.append(bet)

    hits = 0
    equity = 0
    peak = 0
    max_drawdown = 0
    losing_streak = 0
    max_losing_streak = 0
    total_stake = 0
    total_payout = 0
    for bet in selected:
        hit = bool(bet["hit"])
        hits += int(hit)
        if signal_only:
            stake = int(bet["stake"])
            payout = int(bet["payout"])
        else:
            stake = STAKE
            payout = int(bet["theoretical_payout"])
        total_stake += stake
        total_payout += payout
        equity += payout - stake
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
        losing_streak = 0 if hit else losing_streak + 1
        max_losing_streak = max(max_losing_streak, losing_streak)

    periods = len(selected)
    return {
        "periods": periods,
        "hits": hits,
        "hit_rate": hits / periods if periods else None,
        "total_stake": total_stake,
        "total_payout": total_payout,
        "total_profit": total_payout - total_stake,
        "roi": (total_payout - total_stake) / total_stake if total_stake else None,
        "max_losing_streak": max_losing_streak,
        "max_drawdown": max_drawdown,
    }


def _ticket_view(
    ticket: Mapping[str, Any], results: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    chain_size = int(ticket["chain_size"])
    zodiacs = list(ticket["zodiacs"])
    odds = odds_for(chain_size, zodiacs)
    contains_horse = "马" in zodiacs
    strategy = (
        "重炮生肖锚定 + decay5 衰减热度"
        if chain_size == 4
        else "近 8 期集合热度 + 2 × 近 5 期特码生肖热度"
    )
    return {
        "chain_size": chain_size,
        "title": f"{chain_size} 连肖",
        "strategy": strategy,
        "zodiacs": zodiacs,
        "anchor_number": ticket.get("anchor_number"),
        "anchor_zodiac": ticket.get("anchor_zodiac"),
        "contains_horse": contains_horse,
        "odds": odds,
        "stake": STAKE,
        "potential_payout": STAKE * odds,
        "potential_profit": STAKE * odds - STAKE,
        "copy_text": (
            f"{chain_size}连肖：{'-'.join(zodiacs)}｜{STAKE}元｜{odds}倍"
            f"{'（含马）' if contains_horse else ''}"
        ),
        "stats_all": _summarize(results, chain_size, signal_only=False),
        "stats_signal": _summarize(results, chain_size, signal_only=True),
    }


def _result_view(row: Mapping[str, Any]) -> dict[str, Any]:
    current = row["current"]
    return {
        "period": current["period"],
        "draw_date": current["draw_date"].isoformat(),
        "regular_numbers": current["regular_numbers"],
        "special_number": current["special_number"],
        "actual_zodiacs": _ordered(current["zodiac_set"]),
        "signal_active": row["signal"]["active"],
        "bets": row["bets"],
    }


@lru_cache(maxsize=4)
def build_chain_report(draws_key: DrawKey, regular_key: RegularKey) -> dict[str, Any]:
    """按完整数据键缓存；任一历史开奖或平码修正都会得到新键并重算。"""
    draws = [
        {"period": period, "draw_date": _as_date(day), "special_number": special}
        for period, day, special in sorted(draws_key, key=lambda row: (row[1], row[0]))
    ]
    regular_by_period = {period: numbers for period, numbers in regular_key}
    periods = [
        _period(draw, regular_by_period[int(draw["period"])])
        for draw in draws
        if int(draw["period"]) in regular_by_period
    ]

    results: list[dict[str, Any]] = []
    for index in range(MIN_HISTORY, len(periods)):
        history = periods[:index]
        current = periods[index]
        current_key = (current["draw_date"], current["period"])
        all_history = [
            draw
            for draw in draws
            if (draw["draw_date"], int(draw["period"])) < current_key
        ]
        signal = signal_state(history)
        bets = []
        try:
            four = anchor_four(
                all_history, history, int(current["period"]), current["draw_date"]
            )
        except Exception:
            four = None
        if four is not None:
            bets.append(_settled_bet(four, current["zodiac_set"], signal["active"]))
        five = {"chain_size": 5, "zodiacs": five_zodiacs(history)}
        bets.append(_settled_bet(five, current["zodiac_set"], signal["active"]))
        results.append({"current": current, "signal": signal, "bets": bets})

    target_period = max((int(draw["period"]) for draw in draws), default=0) + 1
    current_tickets: list[dict[str, Any]] = []
    if periods:
        reference_date = periods[-1]["draw_date"]
        try:
            four = anchor_four(draws, periods, target_period, reference_date)
        except Exception:
            four = None
        if four is not None:
            current_tickets.append(_ticket_view(four, results))
        five = {"chain_size": 5, "zodiacs": five_zodiacs(periods)}
        current_tickets.append(_ticket_view(five, results))

    latest = periods[-1] if periods else None
    return {
        "target_period": target_period,
        "latest": (
            {
                "period": latest["period"],
                "draw_date": latest["draw_date"].isoformat(),
                "regular_numbers": latest["regular_numbers"],
                "special_number": latest["special_number"],
                "actual_zodiacs": _ordered(latest["zodiac_set"]),
            }
            if latest
            else None
        ),
        "stake": STAKE,
        "signal": signal_state(periods),
        "tickets": current_tickets,
        "recent_results": [
            _result_view(row) for row in reversed(results[-RECENT_RESULT_LIMIT:])
        ],
        "sample": {
            "draws": len(draws),
            "regular_draws": len(regular_by_period),
            "complete_periods": len(periods),
            "settled_periods": len(results),
            "anchor_min_history": ANCHOR_MIN_HISTORY,
            "five_min_history": MIN_HISTORY,
        },
        "disclaimer": (
            "仅为本池历史样本内回测；样本较小且经过多方案比较，不代表未来收益。"
            "连肖与现有特码 8 码票面、选号及金额规则完全独立。"
        ),
    }
