"""连肖票面与无未来函数的回放结算。

连肖只使用每期 6 个平码 + 特码共 7 个号码的生肖集合，与特码 8 码票面完全独立。
4 连肖采用重炮落组条件组合，未触发时以 decay5 补足；5 连肖采用热度与转移融合排名。
近 10 期至少两期出现单期三同肖时，双票共同跳过；否则再执行各自独立门禁。
命中口径：票内同一生肖重复只算一个，实开覆盖去重后的生肖集合即命中。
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
FIVE_HEAT_THRESHOLD = 23
TRIPLE_DENSITY_WINDOW = 10
TRIPLE_DENSITY_LIMIT = 2
RECENT_RESULT_LIMIT = 16
FOUR_FIXED = ("虎", "马", "猴", "鸡")

DrawKey = tuple[tuple[int, str, int], ...]
RegularKey = tuple[tuple[int, tuple[int, ...]], ...]


def _as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _zodiac(number: int, draw_date: date) -> str | None:
    return zodiac_label(zodiac_of(int(number), draw_date))


def _ordered(values: set[str]) -> list[str]:
    return [zodiac for zodiac in ZODIAC_ORDER if zodiac in values]


def _ordered_counts(counts: Mapping[str, int]) -> list[dict[str, Any]]:
    return [
        {"zodiac": zodiac, "count": counts.get(zodiac, 0)}
        for zodiac in ZODIAC_ORDER
        if counts.get(zodiac, 0)
    ]


def five_heat_ranking(history: Sequence[Mapping[str, Any]]) -> list[str]:
    """原热度排名：近 8 期集合热度 + 2 × 近 5 期特码生肖热度。"""
    set_heat = Counter(
        zodiac for row in history[-8:] for zodiac in row["zodiac_set"]
    )
    special_heat = Counter(row["special_zodiac"] for row in history[-5:])
    return sorted(
        ZODIAC_ORDER,
        key=lambda zodiac: (
            -(set_heat[zodiac] + 2 * special_heat[zodiac]),
            ZODIAC_ORDER.index(zodiac),
        ),
    )


def five_transition_ranking(history: Sequence[Mapping[str, Any]]) -> list[str]:
    """上期出现/未出现后，下期进入集合的条件频率；长期先验 α=20，条件收缩 α=10。"""
    count = len(history)
    mean = sum(len(row["zodiac_set"]) for row in history) / (12 * count)
    totals = Counter(zodiac for row in history for zodiac in row["zodiac_set"])
    prior = {
        zodiac: (totals[zodiac] + 20 * mean) / (count + 20)
        for zodiac in ZODIAC_ORDER
    }
    latest = history[-1]["zodiac_set"]
    scores = {}
    for zodiac in ZODIAC_ORDER:
        wanted = zodiac in latest
        samples = hits = 0
        for index in range(count - 1):
            if (zodiac in history[index]["zodiac_set"]) == wanted:
                samples += 1
                hits += int(zodiac in history[index + 1]["zodiac_set"])
        scores[zodiac] = (hits + 10 * prior[zodiac]) / (samples + 10)
    return sorted(
        ZODIAC_ORDER,
        key=lambda zodiac: (-scores[zodiac], ZODIAC_ORDER.index(zodiac)),
    )


def five_zodiacs(history: Sequence[Mapping[str, Any]]) -> list[str]:
    """融合 B：原热度排名位置 + 2 × 生肖转移排名位置，取前 5。"""
    heat = five_heat_ranking(history)
    transition = five_transition_ranking(history)
    heat_position = {zodiac: index for index, zodiac in enumerate(heat)}
    transition_position = {zodiac: index for index, zodiac in enumerate(transition)}
    ranked = sorted(
        ZODIAC_ORDER,
        key=lambda zodiac: (
            heat_position[zodiac] + 2 * transition_position[zodiac],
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


def conditional_four(
    all_history: Sequence[Mapping[str, Any]],
    history: Sequence[Mapping[str, Any]],
    target_period: int,
    reference_date: date,
) -> dict[str, Any] | None:
    """条件组合 B：重炮落入虎/马/猴/鸡时用固定组，否则沿用原锚定票。"""
    base = anchor_four(all_history, history, target_period, reference_date)
    if base is None:
        return None
    triggered = base["anchor_zodiac"] in FOUR_FIXED
    return {
        **base,
        "zodiacs": list(FOUR_FIXED) if triggered else base["zodiacs"],
        "condition_triggered": triggered,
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
        reason = f"近 10 期平均生肖集合 {average:.1f}，达到旧参考线 {SIGNAL_THRESHOLD:.1f}；不控制出手"
    elif available:
        reason = f"近 10 期平均生肖集合 {average:.1f}，低于旧参考线 {SIGNAL_THRESHOLD:.1f}；不控制出手"
    else:
        reason = "完整生肖集合不足 10 期，仅展示已有辅助数据"
    return {
        "active": active,
        "label": "辅助偏高" if active else "辅助偏低",
        "average_zodiac_count": average,
        "threshold": SIGNAL_THRESHOLD,
        "recent_set_sizes": [len(row["zodiac_set"]) for row in recent],
        "recent_special_zodiacs": special_zodiacs,
        "special3_distinct": special3_distinct,
        "auxiliary_label": "近 3 期特码生肖全不同" if special3_distinct else "近 3 期特码生肖有重复，辅助信号偏弱",
        "reason": reason,
    }


def triple_density_state(history: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """近 10 期至少两期出现单期三同肖时，双票共同停手。"""
    recent = history[-TRIPLE_DENSITY_WINDOW:]
    events = []
    complete_periods = 0
    for row in recent:
        regular = [int(number) for number in row.get("regular_numbers") or []]
        if len(regular) != 6 or row.get("special_number") is None:
            continue
        complete_periods += 1
        draw_date = _as_date(row["draw_date"])
        counts = Counter(
            zodiac
            for number in [*regular, int(row["special_number"])]
            if (zodiac := _zodiac(number, draw_date)) is not None
        )
        triples = [zodiac for zodiac in ZODIAC_ORDER if counts[zodiac] >= 3]
        if triples:
            events.append({"period": int(row["period"]), "zodiacs": triples})
    blocked = len(events) >= TRIPLE_DENSITY_LIMIT
    return {
        "window": TRIPLE_DENSITY_WINDOW,
        "threshold": TRIPLE_DENSITY_LIMIT,
        "count": len(events),
        "blocked": blocked,
        "sample_periods": complete_periods,
        "events": events,
        "label": "总闸触发 · 双票跳过" if blocked else "密度正常",
        "reason": (
            f"近 {TRIPLE_DENSITY_WINDOW} 期已有 {len(events)} 期三同肖，"
            f"达到 {TRIPLE_DENSITY_LIMIT} 期总闸"
            if blocked
            else f"近 {TRIPLE_DENSITY_WINDOW} 期三同肖 {len(events)} 期，低于 {TRIPLE_DENSITY_LIMIT} 期总闸"
        ),
    }


def ticket_signal(
    chain_size: int,
    zodiacs: Sequence[str],
    history: Sequence[Mapping[str, Any]],
    density: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """三同肖密度总闸优先；未触发时再执行两票各自独立门禁。"""
    density = density or triple_density_state(history)
    if density["blocked"]:
        detail = "、".join(
            f"{event['period']}期{'/'.join(event['zodiacs'])}"
            for event in density["events"]
        )
        return {
            "kind": "triple_density",
            "active": False,
            "label": "总闸跳过",
            "value": density["count"],
            "threshold": density["threshold"],
            "unit": "期",
            "rule": "近 10 期三同肖期数 < 2 才允许出手",
            "reason": f"{density['reason']}（{detail}），本期双票跳过",
        }
    if chain_size == 4:
        blocked = []
        for zodiac in zodiacs:
            streak = 0
            for row in reversed(history):
                if zodiac not in row["zodiac_set"]:
                    break
                streak += 1
            if streak >= 3:
                blocked.append(zodiac)
        active = not blocked
        reason = (
            "票内无连续 3 期进入集合的生肖，门禁通过"
            if active
            else f"{'、'.join(blocked)}已连续至少 3 期进入集合，本期跳过"
        )
        return {
            "kind": "no_streak3",
            "active": active,
            "label": "本期出手" if active else "本期跳过",
            "value": len(blocked),
            "threshold": 0,
            "unit": "个",
            "rule": "票内三连开生肖数 = 0",
            "reason": reason,
        }
    if chain_size == 5:
        heat = Counter(
            zodiac for row in history[-8:] for zodiac in row["zodiac_set"]
        )
        value = sum(heat[zodiac] for zodiac in zodiacs)
        active = value >= FIVE_HEAT_THRESHOLD
        reason = (
            f"近 8 期票内生肖集合热度合计 {value}，达到 {FIVE_HEAT_THRESHOLD}，门禁通过"
            if active
            else f"近 8 期票内生肖集合热度合计 {value}，低于 {FIVE_HEAT_THRESHOLD}，本期跳过"
        )
        return {
            "kind": "heat8_total",
            "active": active,
            "label": "本期出手" if active else "本期跳过",
            "value": value,
            "threshold": FIVE_HEAT_THRESHOLD,
            "unit": "次",
            "rule": "近 8 期组合集合热度合计 ≥ 23",
            "reason": reason,
        }
    raise ValueError(f"不支持的连肖数：{chain_size}")


def _period(
    draw: Mapping[str, Any], regular_numbers: Sequence[int]
) -> dict[str, Any]:
    draw_date = _as_date(draw["draw_date"])
    special = int(draw["special_number"])
    numbers = [int(number) for number in regular_numbers]
    zodiac_counts = Counter(
        zodiac
        for number in [*numbers, special]
        if (zodiac := _zodiac(number, draw_date)) is not None
    )
    special_zodiac = _zodiac(special, draw_date)
    return {
        "period": int(draw["period"]),
        "draw_date": draw_date,
        "regular_numbers": numbers,
        "special_number": special,
        "zodiac_set": set(zodiac_counts),
        "zodiac_counts": zodiac_counts,
        "special_zodiac": special_zodiac,
    }


def _settled_bet(
    ticket: Mapping[str, Any], actual: set[str], active: bool
) -> dict[str, Any]:
    zodiacs = list(ticket["zodiacs"])
    chain_size = int(ticket["chain_size"])
    # 连肖口径：同一生肖重复只算一个，实开覆盖去重后的生肖集合即命中。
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
        bet = next(
            (item for item in row["bets"] if item["chain_size"] == chain_size), None
        )
        if bet is None:
            continue
        if signal_only and not bet["signal_active"]:
            continue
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
    ticket: Mapping[str, Any],
    results: Sequence[Mapping[str, Any]],
    signal: Mapping[str, Any],
) -> dict[str, Any]:
    chain_size = int(ticket["chain_size"])
    zodiacs = list(ticket["zodiacs"])
    odds = odds_for(chain_size, zodiacs)
    contains_horse = "马" in zodiacs
    strategy = (
        "重炮落入虎/马/猴/鸡则固定组合，否则重炮 + decay5"
        if chain_size == 4
        else "原热度排名 + 2 × 生肖转移排名（α=10）"
    )
    chain_label = "四连" if chain_size == 4 else "五连"
    return {
        "chain_size": chain_size,
        "title": f"{chain_size} 连肖",
        "strategy": strategy,
        "zodiacs": zodiacs,
        "anchor_number": ticket.get("anchor_number"),
        "anchor_zodiac": ticket.get("anchor_zodiac"),
        "condition_triggered": ticket.get("condition_triggered"),
        "signal": dict(signal),
        "contains_horse": contains_horse,
        "odds": odds,
        "stake": STAKE,
        "potential_payout": STAKE * odds,
        "potential_profit": STAKE * odds - STAKE,
        "copy_text": f"{'-'.join(zodiacs)}：{chain_label}，{STAKE}元",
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
        "actual_zodiac_counts": _ordered_counts(current["zodiac_counts"]),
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
        bets = []
        density = triple_density_state(history)
        try:
            four = conditional_four(
                all_history, history, int(current["period"]), current["draw_date"]
            )
        except Exception:
            four = None
        if four is not None:
            signal = ticket_signal(4, four["zodiacs"], history, density)
            bets.append(_settled_bet(four, current["zodiac_set"], signal["active"]))
        five = {"chain_size": 5, "zodiacs": five_zodiacs(history)}
        signal = ticket_signal(5, five["zodiacs"], history, density)
        bets.append(_settled_bet(five, current["zodiac_set"], signal["active"]))
        results.append({"current": current, "bets": bets})

    target_period = max((int(draw["period"]) for draw in draws), default=0) + 1
    current_tickets: list[dict[str, Any]] = []
    current_density = triple_density_state(periods)
    if periods:
        reference_date = periods[-1]["draw_date"]
        density = current_density
        try:
            four = conditional_four(draws, periods, target_period, reference_date)
        except Exception:
            four = None
        if four is not None:
            signal = ticket_signal(4, four["zodiacs"], periods, density)
            current_tickets.append(_ticket_view(four, results, signal))
        five = {"chain_size": 5, "zodiacs": five_zodiacs(periods)}
        signal = ticket_signal(5, five["zodiacs"], periods, density)
        current_tickets.append(_ticket_view(five, results, signal))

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
                "actual_zodiac_counts": _ordered_counts(latest["zodiac_counts"]),
            }
            if latest
            else None
        ),
        "stake": STAKE,
        "signal": signal_state(periods),
        "triple_density": current_density,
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
            "近 10 期三同肖至少 2 期时双票共同跳过；未触发时再按各自门禁独立出手与结算。"
            "4连重炮落入虎/马/猴/鸡时用固定组，否则锚定加 decay5 补足；命中按生肖集合判定，重复生肖只算一个。"
            "旧集合均值仅作辅助参考。连肖与现有特码 8 码票面、选号及金额规则完全独立。"
        ),
    }
