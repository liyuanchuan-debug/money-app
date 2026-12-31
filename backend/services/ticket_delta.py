"""本期变化层：这期和上期比，什么刚出现、什么刚消失。

只回答「变了什么」，不做任何预测：

- **档位**：5× / 1.5× / 空仓 是否切换（与 rule_engine 同口径）；
- **票面**：本期 8 码相对上期新进哪些、移出哪些；
- **信号**：50 条规律里本期新触发 / 上期有本期没有的（按条数，不算效力）；
- **连开**：三段连开链是延续还是刚切换，以及起于哪一期。

口径与页面其他卡片完全同源；只读展示，不参与选号、不改金额。
"""

from __future__ import annotations

from datetime import date
from typing import Any, Mapping, Sequence

from services import rule_engine as RE
from services import signal_scan as SS
from services import single_pick
from services.mark_six import zodiac_label, zodiac_of

BAND_LABELS = {"active": "活跃", "dead": "死区", "cold": "极寒"}
STAKE_LABELS = {"5x": "5×全打", "1.5x": "1.5×半注", "skip": "空仓"}


def _stake(specials: Sequence[int], dates: Sequence[date], days: Mapping[int, int]) -> str:
    """复刻 rule_engine 的档位判定（5× / 1.5× / 空仓）。"""
    n = len(specials)
    ref = dates[-1]
    prev_open = 9999
    for index in range(n - 2, -1, -1):
        if specials[index] == specials[-1]:
            prev_open = (ref - dates[index]).days
            break
    prev_omits = []
    for back in range(1, min(n, 6)):
        index = n - 1 - back
        omit = 9999
        for older in range(index - 1, -1, -1):
            if specials[older] == specials[index]:
                omit = (dates[index] - dates[older]).days
                break
        prev_omits.append(omit)
    newest_first = list(reversed(specials))
    tail_heat: dict[int, int] = {}
    for number in newest_first[:30]:
        tail_heat[number % 10] = tail_heat.get(number % 10, 0) + 1
    zodiac_map = {number: zodiac_label(zodiac_of(number, ref)) for number in SS.ALL}
    result = RE.generate_recommendation(
        latest_number=specials[-1],
        missing_days=dict(days),
        zodiac_map=zodiac_map,
        previous_numbers=newest_first[1:11],
        recent_specials=newest_first[1:31],
        pattern_mode="8码模式",
        target_period=0,
        tail_heat=tail_heat,
        strategy="aggro",
        prev_number_opening_omit=prev_open,
        prev_opening_omits=prev_omits,
    )
    multiplier = float(result.get("multiplier") or 0)
    if bool(result.get("blocked")) or multiplier == 0:
        return "skip"
    if multiplier >= 4.5:
        return "5x"
    if multiplier >= 1.4:
        return "1.5x"
    return "skip"


def _bands(rows: Sequence[Mapping[str, Any]], omits) -> list[dict[str, Any]]:
    """逐期开奖号落入哪一段（按它被开出时的遗漏）。"""
    out = []
    for i in range(1, len(rows)):
        gap = int(omits[i].get(int(rows[i]["special_number"]), 0))
        if gap <= SS.ACTIVE_MAX:
            band = "active"
        elif gap <= SS.DEAD_HIGH:
            band = "dead"
        else:
            band = "cold"
        out.append({"period": int(rows[i]["period"]), "band": band, "gap": gap})
    return out


def _signal_map(ctx) -> dict[str, list[int]]:
    return {key: nums for key, nums in SS._scan_one(ctx) if nums}


def report(
    rows: Sequence[Mapping[str, Any]], settings: Mapping[str, Any]
) -> dict[str, Any]:
    if len(rows) < 3:
        return {"status": "INSUFFICIENT"}

    omits = SS._omissions(rows)
    target_days = SS._target_context(list(rows), omits)["days"]
    specials = [int(row["special_number"]) for row in rows]
    dates = [date.fromisoformat(str(row["draw_date"])[:10]) for row in rows]

    # 档位
    stake_now = _stake(specials, dates, target_days)
    stake_prev = _stake(specials[:-1], dates[:-1], omits[len(rows) - 1])

    # 票面
    ticket_now = [int(n) for n in single_pick.production_ticket(list(rows), settings)]
    ticket_prev = [int(n) for n in single_pick.production_ticket(list(rows[:-1]), settings)]
    added = [n for n in ticket_now if n not in ticket_prev]
    removed = [n for n in ticket_prev if n not in ticket_now]

    # 信号：本期 vs 上一期（只用触发集合，不算效力）
    map_now = _signal_map(SS._target_context(list(rows), omits))
    map_prev = _signal_map(SS._context(list(rows), omits, len(rows) - 1))
    labels = {key: label for key, label, _family, _fn in SS.SIGNALS}
    fresh = [labels[key] for key in map_now if key not in map_prev]
    gone = [labels[key] for key in map_prev if key not in map_now]

    # 连开链
    bands = _bands(rows, omits)
    now_band = bands[-1]["band"]
    streak = 0
    for item in reversed(bands):
        if item["band"] != now_band:
            break
        streak += 1

    return {
        "status": "OK",
        "target_period": int(rows[-1]["period"]) + 1,
        "stake": {
            "now": stake_now,
            "prev": stake_prev,
            "label_now": STAKE_LABELS[stake_now],
            "label_prev": STAKE_LABELS[stake_prev],
            "changed": stake_now != stake_prev,
        },
        "ticket": {
            "added": added,
            "removed": removed,
            "kept": len([n for n in ticket_now if n in ticket_prev]),
            "size": len(ticket_now),
        },
        "signals": {
            "now": len(map_now),
            "prev": len(map_prev),
            "fresh": fresh,
            "gone": gone,
        },
        "band": {
            "now": now_band,
            "label": BAND_LABELS[now_band],
            "streak": streak,
            "switched": streak == 1,
            "run_start": bands[-streak]["period"] if streak else None,
            "gap": bands[-1]["gap"],
        },
        "note": (
            "变化层只看「和上期比变了什么」：档位切换、票面换号、信号新增/消失、连开链延续或切换。"
            "只读展示，不参与选号、不改金额。"
        ),
    }


__all__ = ["report"]
