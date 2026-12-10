"""8 种庄家手法硬检测 + 加注倍数映射（v3 精简版，仅保留真正有信息量的）。

v3 删掉 P1/P8（v1 都 98% 频率=没检测），只保留样本量合理的：

v3 手法表（反事实 274 期校准）：
  P3 上期极寒号  → 93期  命中31.5% ROI+84.8%  → 5×  🔥 核心信号
  P10 大小偏向  → 113期 命中27.8% ROI+63.2%  → 1.5×
  P5 远跳震荡   → 165期 命中19.6% ROI+15.3%  → 1.5×
  P6 尾数锁定   →  51期 命中15.7% ROI -7.8%  → 1×
  P4 同肖追杀   →  32期 命中15.6% ROI -8.2%  → 0.5×
  P7 大小反转   →  29期 命中25.0% ROI+46.9%  → 1×
  P2 极寒连杀   →  22期 命中20.0% ROI +5.0%  → 1×
  P9 连号收割   →  25期 命中12.0% ROI-29.5%  → 拦截🚫

加注策略：
  mult ≥ 1.5 → 加注（P3/P10/P5）
  mult = 1   → 标准注
  mult = 0.5 → 最低注
  mult = 0   → 拦截强制空仓（P9）
  normal     → mult = 0 建议空仓

所有检测仅依赖历史开奖数据，无随机数、无网络、无时间。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Pattern:
    code: str
    name: str
    description: str
    multiplier: float
    hit_rate: float
    roi: float


_PATTERN_META: dict[str, Pattern] = {
    "P3": Pattern("P3", "上期极寒号", "上期开遗漏>80天极寒号，下期活跃号易中",
                   5.0, 31.5, 84.8),
    "P10": Pattern("P10", "大小偏向", "近5期大号≥4或小号≥4，庄家偏一边出",
                    1.5, 27.8, 63.2),
    "P5": Pattern("P5", "远跳震荡", "近3期号码差≥20，庄家打散连号预期",
                   1.5, 19.6, 15.3),
    "P6": Pattern("P6", "尾数锁定", "近5期≤3个不同尾数，庄家控尾数",
                   1.0, 15.7, -7.8),
    "P7": Pattern("P7", "大小反转", "连3大切小（或反之），反直觉但本期准",
                   1.0, 25.0, 46.9),
    "P2": Pattern("P2", "极寒连杀", "连续≥3期开极寒号>80天",
                   1.0, 20.0, 5.0),
    "P4": Pattern("P4", "同肖追杀", "近2期号码差≤3，庄家在追同肖",
                   0.5, 15.6, -8.2),
    "P9": Pattern("P9", "连号收割", "近3期出现相邻号差≤1，ROI -29.5%",
                   0.0, 12.0, -29.5),
}

NORMAL_MULTIPLIER = 0.0


def detect_patterns(
    *,
    current_period: int,
    omit_map: dict[int, int],
    previous_numbers: list[int],
    draw_dates: list[date] | None = None,
    prev_number_omit: int | None = None,
    # 「上期之后」各期开前 omit（最新在前，用于检测连开极寒）
    prev_opening_omits: list[int] | None = None,
) -> list[Pattern]:
    """v3 精简版：8 种手法。

    Args:
        prev_number_omit: 上期号在开出**之前**的遗漏天数（给 P3 用）。
                          omit_map[l0] 在当前期 = 0（刚被开过），所以必须额外传入。
        prev_opening_omits: 「上期之后」各期开前 omit 天数（最新在前），
                          检测时会自动在最前面补上上期的 prev_number_omit。
    """
    hits: list[Pattern] = []
    n = len(previous_numbers)
    if n < 3:
        return hits

    l0 = previous_numbers[0]
    l1 = previous_numbers[1]
    l2 = previous_numbers[2]
    l3 = previous_numbers[3] if n >= 4 else None
    l4 = previous_numbers[4] if n >= 5 else None

    # --- P2 极寒连杀：连续 ≥3 期开前 omit ≥80 的极寒号 ---
    # 序列 = [上期开前 omit] + previous_numbers 各期开前 omit，最新在前
    _omits = (
        ([prev_number_omit] if prev_number_omit is not None else [])
        + list(prev_opening_omits or [])
    )
    cold_streak = 0
    for _o in _omits[:5]:
        if _o is not None and _o >= 80:
            cold_streak += 1
        else:
            break

    if cold_streak >= 3:
        hits.append(_PATTERN_META["P2"])

    # --- P3 上期极寒号：上期号开前 omit > 80 ---
    # 274 期回测：连开极寒期命中率不降反升（polar 8 码 37.5% vs 22.6%，
    # aggro 8 码 75.0% vs 25.8%），故连开时仍保持 5×，不降档。
    if prev_number_omit is not None and prev_number_omit > 80:
        hits.append(_PATTERN_META["P3"])

    # --- P4 同肖追杀：近 2 期号码差 ≤3 ---
    if abs(l0 - l1) <= 3:
        hits.append(_PATTERN_META["P4"])

    # --- P5 远跳震荡：近 3 期有任何一对差 ≥20 ---
    diffs = [abs(l0 - l1), abs(l1 - l2)]
    if max(diffs) >= 20:
        hits.append(_PATTERN_META["P5"])

    # --- P6 尾数锁定：近 5 期 ≤3 个不同尾数 ---
    if l4 is not None:
        tails = {x % 10 for x in previous_numbers[:5]}
        if len(tails) <= 3:
            hits.append(_PATTERN_META["P6"])

    # --- P7 大小反转：连 3 大切小（或反之）---
    if l3 is not None:
        prev3_big = [x > 25 for x in previous_numbers[1:4]]
        cur_big = l0 > 25
        if len(set(prev3_big)) == 1 and prev3_big[0] != cur_big:
            hits.append(_PATTERN_META["P7"])

    # --- P9 连号收割：近 3 期出现相邻号 ---
    if abs(l0 - l1) <= 1 or abs(l1 - l2) <= 1:
        hits.append(_PATTERN_META["P9"])

    # --- P10 大小偏向：近 5 期大号 ≥4 或小号 ≥4 ---
    if l4 is not None:
        last5 = previous_numbers[:5]
        big_cnt = sum(x > 25 for x in last5)
        if big_cnt >= 4 or big_cnt <= 1:
            hits.append(_PATTERN_META["P10"])

    # 周日效应：周日追加 P10
    if draw_dates and len(draw_dates) >= 1:
        last_date = draw_dates[-1]
        if isinstance(last_date, date) and last_date.weekday() == 6:
            if _PATTERN_META["P10"] not in hits:
                hits.append(_PATTERN_META["P10"])

    hits.sort(key=lambda p: -p.multiplier)
    return hits


def get_combined_multiplier(patterns: list[Pattern]) -> float:
    if not patterns:
        return NORMAL_MULTIPLIER
    return max(p.multiplier for p in patterns)


def should_block(patterns: list[Pattern]) -> bool:
    """v3 拦截条件（三档决策）：
      1) 无任何手法 → normal，建议空仓
      2) 只有弱信号（mult < 1.5）+ 拦截信号（mult = 0）→ 强制拦截
      3) 有强信号（mult ≥ 1.5，比如 P3/P10/P5）+ 拦截信号 → 不拦截（强信号盖过弱信号）
    """
    if not patterns:
        return True
    has_strong = any(p.multiplier >= 1.5 for p in patterns)
    has_blocker = any(p.multiplier == 0 for p in patterns)
    if has_blocker and not has_strong:
        return True  # 有坏信号但没强信号盖 → 拦截
    # 有强信号（P3/P10/P5）盖过坏信号（P9）→ 放行
    return False


def block_reason(patterns: list[Pattern]) -> str:
    """拦截原因（返回中文，前端直接展示）。"""
    if not patterns:
        return "当前 normal 无手法信号，历史 ROI -3%，建议空仓或最低注"
    blocker_names = [p.name for p in patterns if p.multiplier == 0]
    return f"检测到：{'+'.join(blocker_names)}（历史命中率 12-15%，ROI -30%），无强信号盖过，强制拦截"


def status_summary(patterns: list[Pattern]) -> tuple[str, str, str]:
    """返回 (action, badge, color) —— 前端直接用来显示。"""
    if not patterns:
        return "空仓", "🚫 NORMAL", "red"
    
    mult = get_combined_multiplier(patterns)
    has_strong = any(p.multiplier >= 1.5 for p in patterns)
    has_blocker = any(p.multiplier == 0 for p in patterns)
    
    if has_blocker and not has_strong:
        return "空仓（强制拦截）", "🛑 BLOCK", "red"
    if mult >= 4.5:
        return "5× 极加注", "🔥 MAX BULL", "emerald"
    if mult >= 1.5:
        return "1.5-2× 轻加注", "⭐ LIGHT BULL", "amber"
    if mult >= 0.8:
        return "1× 标准注", "● STANDARD", "neutral"
    if mult > 0:
        return "0.5× 最低注", "⚠️ MIN BET", "bloom"
    return "空仓", "🚫 STOP", "red"
