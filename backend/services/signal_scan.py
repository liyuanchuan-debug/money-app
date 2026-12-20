"""规律信号扫描 —— 只读、可复现、不参与选号。

把「结构性规律」枚举成候选号：每条信号在某期触发时给出 1–N 个候选号，
再用全量历史普查给出该信号的触发次数 / 命中率 / 相对随机的倍数 / z 值。

口径与回测脚本 ``.tmp-wave/signal_census.py`` 完全一致：
- 遗漏按**天数**计算，锚点是上一期开奖日；
- 热尾窗口 30 期；热肖 30 期 / 近 10 期；回马枪 = 近 30 前 3 减去近 10 前 3；
- 所有信号只使用**目标期开奖前**的数据，绝不使用当期末来信息。

本模块不产生投注建议：扫描结果只作人工参考，票面仍由 rule_engine 决定。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime

from services.mark_six import zodiac_of

ALL = list(range(1, 50))
HOT_TAIL_WINDOW = 30
COLD_MIN = 70
DEAD_LOW, DEAD_HIGH = 21, 69
ACTIVE_MAX = 20
# 综合分准入：样本不足或不确认正收益的信号只展示、不加权
SCORE_MIN_SAMPLE = 50
SCORE_MIN_LIFT = 1.1


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _omissions(rows: list[dict]) -> dict[int, dict[int, int]]:
    """第 i 期开奖前各号的遗漏天数（锚点 = 第 i-1 期开奖日），与回测脚本同口径。"""
    out: dict[int, dict[int, int]] = {}
    last_seen: dict[int, int] = {}
    if not rows:
        return out
    oldest = _as_date(rows[0]["draw_date"])
    for i in range(1, len(rows)):
        prev = rows[i - 1]
        last_seen[int(prev["special_number"])] = i - 1
        ref = _as_date(prev["draw_date"])
        row: dict[int, int] = {}
        for n in ALL:
            if n in last_seen:
                row[n] = (ref - _as_date(rows[last_seen[n]]["draw_date"])).days
            else:
                row[n] = (ref - oldest).days + 1
        out[i] = row
    return out


def _tail_heat(rows: list[dict], i: int, window: int = HOT_TAIL_WINDOW) -> dict[int, int]:
    counts: Counter = Counter()
    for row in rows[max(0, i - window):i]:
        counts[int(row["special_number"]) % 10] += 1
    return dict(counts)


def _peaks(seq: list[int]) -> list[int]:
    return [seq[k] for k in range(1, len(seq) - 1) if seq[k] > seq[k - 1] and seq[k] > seq[k + 1]]


def _troughs(seq: list[int]) -> list[int]:
    return [seq[k] for k in range(1, len(seq) - 1) if seq[k] < seq[k - 1] and seq[k] < seq[k + 1]]


def _gap(days: dict[int, int], n: int, default: int = 9999) -> int:
    return int(days.get(n, default))


def _cold_pool(days):
    return sorted((n for n in ALL if _gap(days, n, 0) >= COLD_MIN), key=lambda n: -_gap(days, n))


def _dead_pool(days):
    return [n for n in ALL if DEAD_LOW <= _gap(days, n, 0) <= DEAD_HIGH]


def _active_pool(days):
    return [n for n in ALL if 0 <= _gap(days, n, 0) <= ACTIVE_MAX]


# --------------------------------------------------------------------------- #
# 32 条信号：(key, 标签, 族, 函数)
# 函数签名 fn(ctx) -> list[int]；ctx 里的字段只来自目标期开奖前的数据。
# --------------------------------------------------------------------------- #
def _s_arith3(c):
    h = c["hist"]
    if len(h) >= 3 and h[-1] - h[-2] == h[-2] - h[-3]:
        return [h[-1] + (h[-1] - h[-2])]
    return []


def _s_peak_exact(c):
    p = c["peaks"]
    if len(p) >= 2 and 0 < abs(p[-1] - p[-2]) <= 3:
        return [p[-1] + (p[-1] - p[-2])]
    return []


def _s_peak_pm1(c):
    p = c["peaks"]
    if len(p) >= 2 and 0 < abs(p[-1] - p[-2]) <= 3:
        target = p[-1] + (p[-1] - p[-2])
        return [target - 1, target, target + 1]
    return []


def _s_trough_exact(c):
    p = c["troughs"]
    if len(p) >= 2 and 0 < abs(p[-1] - p[-2]) <= 3:
        return [p[-1] + (p[-1] - p[-2])]
    return []


def _s_mirror(c):
    h = c["hist"]
    return [50 - h[-1]] if h else []


def _s_diff2(c):
    h = c["hist"]
    if len(h) >= 3 and (h[-1] - h[-2]) == (h[-2] - h[-3]):
        return [h[-1] + (h[-1] - h[-2])]
    return []


def _s_diff4(c):
    h = c["hist"]
    if len(h) >= 4 and (h[-1] - h[-2]) == (h[-3] - h[-4]):
        return [h[-1] + (h[-1] - h[-2])]
    return []


def _s_repeat3(c):
    counts, prev = c["counts"], c["hist"][-1]
    n = counts.get(prev, 0)
    if n < 2:
        return []
    return [x for x in ALL if x != prev and counts.get(x, 0) == n]


def _s_repeat3_cold(c):
    counts, prev = c["counts"], c["hist"][-1]
    n = counts.get(prev, 0)
    if n < 2:
        return []
    return [x for x in ALL
            if x != prev and counts.get(x, 0) == n and _gap(c["days"], x, 0) >= COLD_MIN]


def _s_repeat4(c):
    counts, prev = c["counts"], c["hist"][-1]
    n = counts.get(prev, 0)
    if n < 3:
        return []
    return [x for x in ALL if x != prev and counts.get(x, 0) == n - 1]


def _s_last_repeat(c):
    return [c["hist"][-1]]


def _s_gap2_repeat(c):
    h = c["hist"]
    return [h[-2]] if len(h) >= 2 else []


def _s_gap3_repeat(c):
    h = c["hist"]
    return [h[-3]] if len(h) >= 3 else []


def _s_recent6_repeat(c):
    h = c["hist"]
    if len(h) < 6:
        return []
    window = h[-6:]
    return [x for x in set(window) if window.count(x) >= 2]


def _s_equal_gap(c):
    g = c["prev_gap"]
    if not g:
        return []
    return [x for x in ALL if x != c["hist"][-1] and _gap(c["days"], x) == g]


def _s_coldest(c):
    pool = _cold_pool(c["days"])
    return pool[:1]


def _s_cold_second(c):
    pool = _cold_pool(c["days"])
    return pool[1:2]


def _s_dead_shallow(c):
    pool = _dead_pool(c["days"])
    return [min(pool, key=lambda n: _gap(c["days"], n))] if pool else []


def _s_dead_deep(c):
    pool = _dead_pool(c["days"])
    return [max(pool, key=lambda n: _gap(c["days"], n))] if pool else []


def _s_active_coldest(c):
    pool = _active_pool(c["days"])
    return [max(pool, key=lambda n: _gap(c["days"], n))] if pool else []


def _s_same_tail(c):
    prev = c["hist"][-1]
    return [x for x in ALL if x % 10 == prev % 10 and x != prev]


def _s_tail_plus1(c):
    tail = (c["hist"][-1] + 1) % 10
    return [x for x in ALL if x % 10 == tail]


def _s_hot_tail3_deepest(c):
    pool = [x for x in ALL if x % 10 in c["hot3"]]
    return [max(pool, key=lambda n: _gap(c["days"], n))] if pool else []


def _s_same_zodiac_prev(c):
    z = c["zodiac"].get(c["hist"][-1])
    if not z:
        return []
    prev = c["hist"][-1]
    return [x for x in ALL if x != prev and c["zodiac"].get(x) == z]


def _deepest_of_codes(c, codes):
    out = []
    for code in codes:
        pool = [x for x in ALL if c["zodiac"].get(x) == code]
        if pool:
            out.append(max(pool, key=lambda n: _gap(c["days"], n)))
    return out


def _s_pullback_deepest(c):
    return _deepest_of_codes(c, c["pullback"])


def _s_hot30_deepest(c):
    return _deepest_of_codes(c, c["hot30"])


def _s_resonance_deepest(c):
    return _deepest_of_codes(c, c["resonance"])


def _s_neighbor1(c):
    prev = c["hist"][-1]
    return [prev - 1, prev + 1]


def _s_neighbor2(c):
    prev = c["hist"][-1]
    return [prev - 2, prev + 2]


def _s_zodiac_plus12(c):
    prev = c["hist"][-1]
    return [prev + 12] if prev + 12 <= 49 else [prev + 12 - 12]


def _s_zodiac_minus12(c):
    prev = c["hist"][-1]
    return [prev - 12] if prev - 12 >= 1 else [prev - 12 + 12]


def _s_zodiac_nearest(c):
    prev = c["hist"][-1]
    return [prev + 12 if prev + 12 <= 49 else prev - 12]


def _step(c):
    h = c["hist"]
    return h[-1] - h[-2] if len(h) >= 2 else 0


def _deepest_of(pool, days):
    return [max(pool, key=lambda n: _gap(days, n))] if pool else []


# ---------------- 第二批：连环号 / 号位 / 动量 ----------------
# 普查结论（284 期，2026-12 口径）：连环族触发 ≤23 次且 0 命中，
# 号位族整体为负，动量族三条有效。这里全部保留进面板，但由 report()
# 按 n≥50 且 lift>1.1 决定是否参与打分，避免小样本把综合分带偏。


def _s_chain_1(c):
    d = _step(c)
    return [c["hist"][-1] + d] if abs(d) == 1 else []


def _s_chain_2(c):
    d = _step(c)
    return [c["hist"][-1] + d] if abs(d) == 2 else []


def _s_chain_accel(c):
    h = c["hist"]
    if len(h) < 3:
        return []
    d1, d2 = h[-1] - h[-2], h[-2] - h[-3]
    if abs(d1) == abs(d2) or d1 * d2 <= 0:
        return []
    return [h[-1] + d1]


def _s_chain_extend(c):
    h = c["hist"]
    if len(h) < 4:
        return []
    steps = [h[-1] - h[-2], h[-2] - h[-3], h[-3] - h[-4]]
    if all(s > 0 for s in steps) or all(s < 0 for s in steps):
        return [h[-1] + steps[0]]
    return []


def _s_digit_swap(c):
    prev = c["hist"][-1]
    tens, unit = prev // 10, prev % 10
    if tens == 0:
        return []
    out = unit * 10 + tens
    return [out] if 1 <= out <= 49 and out != prev else []


def _s_same_tens_deepest(c):
    prev = c["hist"][-1]
    return _deepest_of([n for n in ALL if n // 10 == prev // 10 and n != prev], c["days"])


def _s_same_tens_shallow(c):
    prev = c["hist"][-1]
    pool = [n for n in ALL if n // 10 == prev // 10 and n != prev]
    return [min(pool, key=lambda n: _gap(c["days"], n))] if pool else []


def _s_tens_shift_up(c):
    prev = c["hist"][-1]
    return [prev + 10] if prev + 10 <= 49 else []


def _s_digit_sum_same(c):
    prev = c["hist"][-1]
    total = prev // 10 + prev % 10
    pool = [n for n in ALL if n // 10 + n % 10 == total and n != prev]
    return _deepest_of(pool, c["days"])


def _s_repeat_digit(c):
    prev = c["hist"][-1]
    return [min((11, 22, 33, 44), key=lambda n: abs(n - prev))]


def _s_momentum(c):
    d = _step(c)
    return [c["hist"][-1] + d] if d else []


def _s_momentum_rev(c):
    d = _step(c)
    return [c["hist"][-1] - d] if d else []


def _s_avg3_step(c):
    h = c["hist"]
    if len(h) < 4:
        return []
    steps = [h[-k] - h[-k - 1] for k in range(1, 4)]
    return [h[-1] + round(sum(steps) / 3)]


def _s_up3_pullback(c):
    h = c["hist"]
    if len(h) < 4:
        return []
    steps = [h[-1] - h[-2], h[-2] - h[-3], h[-3] - h[-4]]
    return [h[-1] - steps[0]] if all(s > 0 for s in steps) else []


def _s_down3_rebound(c):
    h = c["hist"]
    if len(h) < 4:
        return []
    steps = [h[-1] - h[-2], h[-2] - h[-3], h[-3] - h[-4]]
    return [h[-1] - steps[0]] if all(s < 0 for s in steps) else []


def _s_half_momentum(c):
    h = c["hist"]
    if len(h) < 3:
        return []
    if len({n <= 24 for n in h[-3:]}) != 1:
        return []
    low, high = (1, 24) if h[-1] <= 24 else (25, 49)
    return _deepest_of([n for n in ALL if low <= n <= high], c["days"])


def _s_half_switch(c):
    prev = c["hist"][-1]
    low, high = (25, 49) if prev <= 24 else (1, 24)
    return _deepest_of([n for n in ALL if low <= n <= high], c["days"])


def _s_half_switch_nodead(c):
    """上期开大号（>24）→ 只在 1–20 小号区取遗漏最深。

    普查 3.50×（7/98，z=3.57），是目前单条最强；上期开小号时反向不成立，
    直接不给候选（所以触发期数只有全样本的约 44%）。
    """
    if c["hist"][-1] <= 24:
        return []
    return _deepest_of([n for n in ALL if n <= 20], c["days"])


def _s_odd_even_deepest(c):
    prev = c["hist"][-1]
    return _deepest_of([n for n in ALL if n % 2 == prev % 2 and n != prev], c["days"])


SIGNALS: tuple[tuple[str, str, str, object], ...] = (
    ("arith3", "等差延续3期", "序列", _s_arith3),
    ("peak_exact", "高点阶梯精确", "序列", _s_peak_exact),
    ("peak_pm1", "高点阶梯±1", "序列", _s_peak_pm1),
    ("trough_exact", "低点阶梯精确", "序列", _s_trough_exact),
    ("mirror", "镜像折返50-x", "序列", _s_mirror),
    ("diff2", "双期差重复", "序列", _s_diff2),
    ("diff4", "四期对称差", "序列", _s_diff4),
    ("repeat3", "第三次重复", "频次", _s_repeat3),
    ("repeat3_cold", "第三次重复∧极寒", "频次", _s_repeat3_cold),
    ("repeat4", "第四次重复", "频次", _s_repeat4),
    ("last_repeat", "上期重复", "频次", _s_last_repeat),
    ("gap2_repeat", "隔期重复", "频次", _s_gap2_repeat),
    ("gap3_repeat", "三期重复", "频次", _s_gap3_repeat),
    ("recent6_repeat", "近6期重复号", "频次", _s_recent6_repeat),
    ("cold_second", "极寒次深", "遗漏", _s_cold_second),
    ("coldest", "极寒最深", "遗漏", _s_coldest),
    ("dead_shallow", "死区最浅", "遗漏", _s_dead_shallow),
    ("dead_deep", "死区最深", "遗漏", _s_dead_deep),
    ("active_coldest", "活跃最冷", "遗漏", _s_active_coldest),
    ("equal_gap", "遗漏等值", "遗漏", _s_equal_gap),
    ("same_tail", "同尾回补", "尾肖", _s_same_tail),
    ("tail_plus1", "尾+1", "尾肖", _s_tail_plus1),
    ("hot_tail3", "热尾3取最深", "尾肖", _s_hot_tail3_deepest),
    ("same_zodiac_prev", "同肖上期号", "尾肖", _s_same_zodiac_prev),
    ("pullback", "回马枪肖取最深", "尾肖", _s_pullback_deepest),
    ("hot30", "热肖30取最深", "尾肖", _s_hot30_deepest),
    ("resonance", "共振肖取最深", "尾肖", _s_resonance_deepest),
    ("neighbor1", "邻号±1", "邻域", _s_neighbor1),
    ("neighbor2", "邻号±2", "邻域", _s_neighbor2),
    ("zodiac_plus12", "同肖位移+12", "邻域", _s_zodiac_plus12),
    ("zodiac_minus12", "同肖位移-12", "邻域", _s_zodiac_minus12),
    ("zodiac_nearest", "同肖最近位移", "邻域", _s_zodiac_nearest),
    ("chain_1", "连环号±1接力", "连环", _s_chain_1),
    ("chain_2", "连环号±2接力", "连环", _s_chain_2),
    ("chain_accel", "连环加速", "连环", _s_chain_accel),
    ("chain_extend", "四步同向延续", "连环", _s_chain_extend),
    ("digit_swap", "换位号", "号位", _s_digit_swap),
    ("same_tens_shallow", "十位同段取最浅", "号位", _s_same_tens_shallow),
    ("same_tens_deepest", "十位同段取最深", "号位", _s_same_tens_deepest),
    ("tens_shift_up", "段位+10", "号位", _s_tens_shift_up),
    ("digit_sum_same", "和值同取最深", "号位", _s_digit_sum_same),
    ("repeat_digit", "重号最近", "号位", _s_repeat_digit),
    ("avg3_step", "三步均速延续", "动量", _s_avg3_step),
    ("momentum", "动量延续", "动量", _s_momentum),
    ("momentum_rev", "动量反转", "动量", _s_momentum_rev),
    ("up3_pullback", "连升三期回踩", "动量", _s_up3_pullback),
    ("down3_rebound", "连降三期反弹", "动量", _s_down3_rebound),
    ("half_switch", "半区切换取最深", "动量", _s_half_switch),
    ("half_switch_nodead", "大号后取1-20最深", "动量", _s_half_switch_nodead),
    ("odd_even_deepest", "同奇偶取最深", "动量", _s_odd_even_deepest),
)


def _context(rows, omits, i: int) -> dict:
    """第 i 期开奖前的上下文（绝不读取第 i 期的号码）。"""
    hist = [int(row["special_number"]) for row in rows[:i]]
    days = omits.get(i, {})
    d = _as_date(rows[i]["draw_date"]) if i < len(rows) else _as_date(rows[-1]["draw_date"])
    zodiac = {n: zodiac_of(n, d) for n in ALL}
    tail_heat = _tail_heat(rows, i)
    ranked = sorted(((int(v), t) for t, v in tail_heat.items()), reverse=True)
    hot3 = {t for _, t in ranked[:3]}
    recent30 = hist[-30:]
    recent10 = hist[-10:]
    c30 = Counter(zodiac[x] for x in recent30 if zodiac.get(x))
    c10 = Counter(zodiac[x] for x in recent10 if zodiac.get(x))
    hot30 = {k for k, _ in c30.most_common(3)}
    hot10 = {k for k, _ in c10.most_common(3)}
    pull_scores = sorted(((c30[k] - c10.get(k, 0)), k) for k in c30)
    pullback = {k for delta, k in reversed(pull_scores[-3:]) if delta > 0}
    prev_gap = omits.get(i - 1, {}).get(hist[-1]) if i >= 1 and hist else None
    return {
        "hist": hist,
        "days": days,
        "peaks": _peaks(hist),
        "troughs": _troughs(hist),
        "counts": Counter(hist),
        "hot3": hot3,
        "hot30": hot30,
        "pullback": pullback,
        "resonance": hot30 & hot10,
        "zodiac": zodiac,
        "prev_gap": prev_gap,
    }


def _scan_one(ctx: dict) -> list[tuple[str, list[int]]]:
    out = []
    for key, _label, _family, fn in SIGNALS:
        try:
            raw = fn(ctx)  # type: ignore[operator]
        except Exception:
            raw = []
        nums = sorted({int(x) for x in raw if 1 <= int(x) <= 49})
        out.append((key, nums))
    return out


_CACHE: dict[tuple, dict] = {}


def census(rows: list[dict], warmup: int = 60) -> dict:
    """全量普查：每条信号的触发次数 / 命中率 / 基准 / 倍数 / z。"""
    key = (len(rows), int(rows[-1]["period"]) if rows else 0)
    if key in _CACHE:
        return _CACHE[key]
    omits = _omissions(rows)
    acc = {k: {"n": 0, "hits": 0, "exp": 0.0} for k, _l, _f, _fn in SIGNALS}
    for i in range(warmup, len(rows)):
        actual = int(rows[i]["special_number"])
        ctx = _context(rows, omits, i)
        for key_name, nums in _scan_one(ctx):
            if not nums:
                continue
            row = acc[key_name]
            row["n"] += 1
            row["hits"] += int(actual in nums)
            row["exp"] += len(nums) / 49.0
    stats = {}
    for key_name, row in acc.items():
        if not row["n"]:
            continue
        rate = row["hits"] / row["n"]
        base = row["exp"] / row["n"]
        se = (base * (1 - base) / row["n"]) ** 0.5
        stats[key_name] = {
            "n": row["n"],
            "hits": row["hits"],
            "rate": round(rate, 4),
            "base": round(base, 4),
            "lift": round(rate / base, 2) if base else 0.0,
            "z": round((rate - base) / se, 2) if se else 0.0,
        }
    _CACHE[key] = stats
    return stats


def _target_context(rows: list[dict], omits: dict[int, dict[int, int]]) -> dict:
    """目标期（尚未开奖）的上下文：hist 含全部已开奖，遗漏锚点为最后一期开奖日。"""
    hist = [int(row["special_number"]) for row in rows]
    ref = _as_date(rows[-1]["draw_date"])
    last_seen: dict[int, int] = {}
    for idx, row in enumerate(rows):
        last_seen[int(row["special_number"])] = idx
    oldest = _as_date(rows[0]["draw_date"])
    days = {
        n: ((ref - _as_date(rows[last_seen[n]]["draw_date"])).days
            if n in last_seen else (ref - oldest).days + 1)
        for n in ALL
    }
    zodiac = {n: zodiac_of(n, ref) for n in ALL}
    tail_heat = _tail_heat(rows, len(rows))
    ranked = sorted(((int(v), t) for t, v in tail_heat.items()), reverse=True)
    hot3 = {t for _, t in ranked[:3]}
    recent30 = hist[-30:]
    recent10 = hist[-10:]
    c30 = Counter(zodiac[x] for x in recent30 if zodiac.get(x))
    c10 = Counter(zodiac[x] for x in recent10 if zodiac.get(x))
    hot30 = {k for k, _ in c30.most_common(3)}
    hot10 = {k for k, _ in c10.most_common(3)}
    pull_scores = sorted(((c30[k] - c10.get(k, 0)), k) for k in c30)
    pullback = {k for delta, k in reversed(pull_scores[-3:]) if delta > 0}
    return {
        "hist": hist,
        "days": days,
        "peaks": _peaks(hist),
        "troughs": _troughs(hist),
        "counts": Counter(hist),
        "hot3": hot3,
        "hot30": hot30,
        "pullback": pullback,
        "resonance": hot30 & hot10,
        "zodiac": zodiac,
        "prev_gap": omits.get(len(rows) - 1, {}).get(hist[-1]),
    }


def report(rows: list[dict], ticket: list[int] | None = None, warmup: int = 60) -> dict:
    """本期信号扫描 + 49 个号的信号浓度。"""
    if len(rows) < warmup + 1:
        return {"data_status": "INSUFFICIENT", "signals": [], "numbers": [], "top": []}
    omits = _omissions(rows)
    ctx = _target_context(rows, omits)
    stats = census(rows, warmup=warmup)
    ticket_set = {int(n) for n in (ticket or [])}
    signals = []
    weight_by_number: dict[int, float] = {n: 0.0 for n in ALL}
    labels_by_number: dict[int, list[str]] = {n: [] for n in ALL}
    for key, label, family, _fn in SIGNALS:
        nums = dict(_scan_one(ctx)).get(key, [])
        meta = stats.get(key)
        if not nums:
            continue
        tier = "neutral"
        if meta:
            tier = "positive" if meta["lift"] > 1.1 else ("negative" if meta["lift"] < 0.9 else "neutral")
        # 只有「样本 ≥50 且确认正收益」的信号才允许进综合分；
        # 连环族这类 n≤23 的形态信号一律只展示，避免小样本噪声污染排序。
        scored = bool(meta) and meta["n"] >= SCORE_MIN_SAMPLE and meta["lift"] > SCORE_MIN_LIFT
        signals.append({
            "key": key,
            "label": label,
            "family": family,
            "numbers": nums,
            "in_ticket": [n in ticket_set for n in nums],
            "tier": tier,
            "scored": scored,
            "stats": meta,
        })
        if scored:
            for n in nums:
                weight_by_number[n] += max(0.0, meta["lift"] - 1.0)
                labels_by_number[n].append(label)
        else:
            for n in nums:
                labels_by_number[n].append(label)

    numbers = [
        {
            "number": n,
            "gap": int(ctx["days"].get(n, 0)),
            "score": round(weight_by_number[n], 2),
            "signals": labels_by_number[n],
            "in_ticket": n in ticket_set,
        }
        for n in ALL
    ]

    def _rank(pool):
        return sorted((row for row in numbers if row["number"] in pool and row["score"] > 0),
                      key=lambda row: (-row["score"], -len(row["signals"]), row["number"]))

    dead = {n for n in ALL if DEAD_LOW <= int(ctx["days"].get(n, 0)) <= DEAD_HIGH}
    top = _rank(set(ALL))[:5]
    top_nodead = _rank(set(ALL) - dead)[:3]
    signals.sort(key=lambda item: (-(item["stats"]["lift"] if item["stats"] else 0), item["label"]))
    return {
        "data_status": "OK",
        "target_period": int(rows[-1]["period"]) + 1,
        "signals": signals,
        "numbers": numbers,
        "top": top,
        "top_nodead": top_nodead,
        "counts": {
            "total": len(SIGNALS),
            "triggered": len(signals),
            "scored": sum(1 for s in signals if s["scored"]),
            "positive": sum(1 for s in signals if s["tier"] == "positive"),
            "negative": sum(1 for s in signals if s["tier"] == "negative"),
        },
        "caveat": (
            f"{len(SIGNALS)} 条信号同时检验，5% 水平下预期本就有约 "
            f"{len(SIGNALS) * 0.05:.1f} 个假阳性，单条均不可当独立证据；"
            "综合分只在前 3 名有走步信息量（top8 已退化到随机），只作人工参考，不参与选号。"
        ),
    }
