"""财富密码规则引擎：统一调用 QuantLotterySelector 生成双极轮动阵型。

8 / 12 / 16 / 24 码均为每注 5 元平推；不访问网络、不使用随机数或当前时间。
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from services.mainline import QuantLotterySelector
from services.pnl import normalize_pattern_mode

MODE_NAMES = {
    8: "狙击模式",
    12: "散弹防守模式",
    16: "大网覆盖模式",
    24: "复式对冲模式",
}

HEAVY_MODE_QUOTAS = {8: 2, 12: 3, 16: 4, 24: 6}

# 支持 6 码历史快照 + 8/12/16/24 当前阵型
_SUPPORTED_MODES = (6, 8, 12, 16, 24)

PATTERN_CONFIG: dict[str, dict[str, Any]] = {
    f"{mode}码模式": {
        "pattern": f"{mode}码平推",
        "tiers": {
            "primary": {"count": 0, "amount": 5, "key": "平推_5元"},
            "secondary": {"count": 0, "amount": 5, "key": "平推_5元"},
            "defense": {"count": mode, "amount": 5, "key": "平推_5元"},
        },
        "pool_rule": (
            f"{MODE_NAMES.get(mode, f'{mode}码')}："
            f"活跃区间+次极寒区间+极寒区间；策略驱动禁区绝对禁选"
        ),
    }
    for mode in _SUPPORTED_MODES
}


class RuleEngineError(ValueError):
    """双极轮动硬规则下无法生成完整阵型。"""


def _mode_number(pattern_mode: str | None) -> int:
    normalized = normalize_pattern_mode(pattern_mode)
    mode = int(normalized.removesuffix("码模式"))
    if mode not in _SUPPORTED_MODES:
        raise RuleEngineError("财富密码仅支持6、8、12、16、24码模式")
    return mode


def build_pattern_payload(
    pattern_mode: str, picks: list[dict[str, Any]]
) -> dict[str, Any]:
    """把扁平 picks 转成前端平推阵型 JSON。"""
    mode = _mode_number(pattern_mode)
    normalized = f"{mode}码模式"
    cfg = PATTERN_CONFIG[normalized]
    tiers: dict[str, Any] = {}
    for label, role in (("1档", "primary"), ("2档", "secondary"), ("3档", "defense")):
        tier = cfg["tiers"][role]
        numbers = [int(p["number"]) for p in picks if p.get("role") == role]
        tiers[label] = {
            "amount": int(tier["amount"]),
            "count": len(numbers),
            "numbers": numbers,
        }
    return {
        "pattern_mode": normalized,
        "pattern": cfg["pattern"],
        "tiers": tiers,
    }


def _validate_pattern_constraints(
    pattern_mode: str,
    primary: list[int],
    secondary: list[int],
    defense: list[int],
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    aba_zodiacs: list[str] | None = None,
    strategy: str | None = None,
    **_: Any,
) -> None:
    """终检完整注数、全局去重与禁区禁选（strategy 驱动）。"""
    import os as _os
    from services.strategies import get_strategy, BASELINE, AGGRO

    if _os.environ.get("RULE_ENGINE_FORCE_BASELINE"):
        strat = BASELINE
    elif strategy is None:
        strat = AGGRO
    else:
        strat = get_strategy(strategy)
    banned_lo, banned_hi = strat.banned_range
    mode = _mode_number(pattern_mode)
    tiers = PATTERN_CONFIG[f"{mode}码模式"]["tiers"]
    actual = {"primary": primary, "secondary": secondary, "defense": defense}
    for role, numbers in actual.items():
        expected = int(tiers[role]["count"])
        if len(numbers) != expected:
            raise RuleEngineError(
                f"{mode}码模式档位数量不符：{role}应为{expected}，实际{len(numbers)}"
            )
    all_numbers = [*primary, *secondary, *defense]
    if len(set(all_numbers)) != len(all_numbers):
        raise RuleEngineError(f"{mode}码模式号码重复：{all_numbers}")
    banned_in_result = [
        n for n in all_numbers if banned_lo <= missing_days.get(n, 999) <= banned_hi
    ]
    if banned_in_result:
        raise RuleEngineError(
            f"{mode}码模式绝对禁选{banned_lo}-{banned_hi}天死水号（{strat.display_name}策略）：{banned_in_result}"
        )


def _make_reason(
    number: int,
    selection: dict[str, list[int]],
    missing_days: dict[int, int],
    latest_number: int,
    tail_heat: dict[int, int] | None = None,
) -> str:
    days = missing_days[number]
    if number in selection["active_pool"]:
        parts = [f"遗漏{days}天（活跃号）"]
        if 5 <= days <= 15:
            parts.append("回补黄金区")
        else:
            parts.append("活跃回补")
    elif number in selection["warm_pool"]:
        parts = [f"遗漏{days}天（极寒号）"]
        if days >= 100:
            parts.append("深极寒爆冷")
        else:
            parts.append("极寒回补")
        if abs(number - latest_number) % 12 == 0 and number != latest_number:
            parts.append(f"与上期{latest_number:02d}同肖")
        elif number != latest_number and number % 10 == latest_number % 10:
            parts.append(f"与上期{latest_number:02d}同尾")
        if tail_heat is not None:
            parts.append(f"{number % 10}尾近30期{tail_heat.get(number % 10, 0)}次")
    else:
        parts = [f"遗漏{days}天", "选号池内最高优先级"]
    return " · ".join(parts)


def _select_heavy_picks(
    *,
    selection: dict[str, list[int]],
    missing_days: dict[int, int],
    latest_number: int,
    previous_numbers: list[int] | None,
    zodiac_map: dict[int, str],
    limit: int = 4,
) -> list[dict[str, Any]]:
    """从当期平推票中按数据统计的命中率打分重选重炮。
    
    统计依据（最近 200 期 274 期回测）：
      🥇 P3核心（≥80天+上期也是极寒） → 3.9%命中率 +1.7% vs大盘 → +¥10
      🥈 极寒接力（已停用，见下）     → 21 注 0 命中，取消加注
      🥉 深极寒（≥100天）            → 3.8%命中率 +1.6% vs大盘 → +¥10
      4  绝杀主攻（5-15天+同肖≥2次） → 3.6%命中率 +1.4% vs大盘 → +¥5
      5  极寒基础（≥80天）           → 3.1%命中率 +0.9% vs大盘 → +¥5
      
    打分为每个候选号累加所有满足条件的权重分，取 top-N。
    """
    final_codes = selection["final_codes"]
    used: set[int] = set()
    heavy: list[dict[str, Any]] = []
    
    recent = [latest_number, *list(previous_numbers or [])[:5]]
    zodiac_counts = Counter(
        zodiac_map.get(n, "") for n in recent if zodiac_map.get(n)
    )
    
    # 上期的极寒状态（P3 核心条件）
    prev_omit = missing_days.get(latest_number, 0)
    prev_is_extreme = prev_omit >= 80
    
    # 给每个候选号打分（命中率权重）
    def score(num: int) -> tuple[float, str, int, str]:
        """返回 (总分, 标签, 加注额, 原因)"""
        d = missing_days.get(num, 0)
        z = zodiac_map.get(num, "")
        
        # 所有满足条件的分
        conditions_hit = []
        
        # 🥇 P3 核心（最高分）
        if d >= 80 and prev_is_extreme:
            conditions_hit.append((10.0, "P3极寒回补", 10, f"上期{latest_number}是极寒(omit≥80)，本期{num}遗漏{d}天也是极寒→3.9%命中"))
        
        # 🥈 极寒接力：已停用（267 期回测 21 注 0 命中、样本内外都是 0/21，
        # 取消加注后 ROI 由 +143.5% 升到 +154.4%，号仍留在票面按基础注打）
        
        # 🥉 深极寒
        if d >= 100:
            conditions_hit.append((8.0, "深极寒压底", 10, f"遗漏{d}天深极寒→3.8%命中"))
        
        # 4 绝杀主攻
        if 5 <= d <= 15 and zodiac_counts.get(z, 0) >= 2:
            conditions_hit.append((7.0, "绝杀主攻", 5, f"活跃{d}天+近6期{z}出现{zodiac_counts.get(z,0)}次→3.6%命中"))
        
        # 5 极寒基础
        if d >= 80:
            conditions_hit.append((5.0, "极寒保底", 5, f"遗漏{d}天极寒号→3.1%命中"))
        
        if not conditions_hit:
            return (0, "", 0, "")
        
        # 取最高分的条件作为标签（可能同时满足多个）
        conditions_hit.sort(key=lambda x: -x[0])
        best = conditions_hit[0]
        
        # 总分 = 所有满足条件的权重和（叠加效应）+ 遗漏天数微调
        total_score = sum(c[0] for c in conditions_hit) + min(d / 500, 0.5)
        
        return (total_score, best[1], best[2], best[3])
    
    # 所有候选打分排序
    candidates = []
    for num in final_codes:
        total, label, add_amount, reason = score(num)
        if total > 0:
            candidates.append((total, num, label, add_amount, reason))
    
    candidates.sort(key=lambda x: -x[0])  # 分高到低
    
    # 取前 limit 个
    for _, number, label, add_amount, reason in candidates[:limit]:
        heavy.append({
            "number": number,
            "label": label,
            "zodiac": zodiac_map.get(number, ""),
            "base_amount": 5,
            "add_amount": add_amount,
            "amount": 5 + add_amount,
            "reason": reason,
        })
    
    return heavy


def _build_heavy_copy_text(
    pattern_mode: str,
    picks: list[dict[str, Any]],
    heavy_picks: list[dict[str, Any]],
) -> str:
    """生成基础平推与额外加注分开列示的完整实战单。

    号码用短横连接、金额直接跟在号码后（不加冒号），按基础注金额分组。
    """
    groups: list[tuple[int, list[int]]] = []
    group_index: dict[int, int] = {}
    for p in picks:
        amount = int(p["base_amount"])
        num = int(p["number"])
        if amount in group_index:
            groups[group_index[amount]][1].append(num)
        else:
            group_index[amount] = len(groups)
            groups.append((amount, [num]))
    lines = [
        f"{'-'.join(f'{n:02d}' for n in sorted(numbers))}各{amount}元；"
        for amount, numbers in groups
    ]
    heavy_total = sum(int(p["add_amount"]) for p in heavy_picks)
    total = sum(int(p["amount"]) for p in picks)
    if heavy_picks:
        lines.extend(
            f"{int(p['number']):02d}（{p['label']}）再加{int(p['add_amount'])}元，"
            f"单压{int(p['amount'])}元；"
            for p in heavy_picks
        )
    else:
        lines.append("本期无合格重炮，不加注；")
    lines.append(f"加注小计{heavy_total}元；总投注{total}元。")
    return "\n".join(lines)


def _build_ai_context(
    *,
    target_period: str | int | None,
    latest_number: int,
    latest_gap: int | None,
    previous_numbers: list[int] | None,
    zodiac_map: dict[int, str],
    missing_days: dict[int, int],
    pattern_mode: str,
    selection: dict[str, list[int]],
    picks: list[dict[str, Any]],
    heavy_picks: list[dict[str, Any]],
) -> str:
    """生成供复盘或手动交给 AI 的本期真实数据与本地阵型。"""
    def ztag(number: int) -> str:
        return zodiac_map.get(int(number), "?")

    recent = [latest_number, *list(previous_numbers or [])[:2]]
    pick_text = "，".join(
        f"{int(pick['number']):02d}({ztag(int(pick['number']))})/{pick['amount']}元"
        for pick in picks
    )
    return "\n".join([
        f"【目标预测期数】：第{target_period or 'XXX'}期",
        f"【回测阵型】：{pattern_mode}（{MODE_NAMES[_mode_number(pattern_mode)]}）",
        (
            f"【上期开奖】：号码{latest_number:02d}，生肖{ztag(latest_number)}，"
            f"开出时遗漏{latest_gap if latest_gap is not None else '?'}天"
        ),
        "【近3期开奖】：" + "，".join(f"{n:02d}({ztag(n)})" for n in recent),
        "【活跃起爆池】：" + "，".join(f"{n:02d}" for n in selection["active_pool"]),
        "【温号中继池】：" + (
            "，".join(f"{n:02d}" for n in selection["warm_pool"]) or "无"
        ),
        "【极寒防守池】：" + "，".join(f"{n:02d}" for n in selection["extreme_pool"]),
        "【40-79天死水禁选】：" + (
            "，".join(f"{n:02d}" for n in selection["banned_codes"]) or "无"
        ),
        "【全量49码遗漏天数】：",
        ", ".join(f"{n}:{missing_days.get(n, '?')}" for n in range(1, 50)),
        f"【{pattern_mode.replace('模式', '')}最终金额】：{pick_text}",
        "【重炮加注】：" + (
            "，".join(
                f"{int(p['number']):02d}({p['label']})额外+{int(p['add_amount'])}元"
                for p in heavy_picks
            ) or "无"
        ),
    ])


SAME_ZODIAC_FLOOR = 5


def _apply_same_zodiac_weight(
    picks: list[dict[str, Any]], zodiac_map: dict[int, str] | None
) -> list[dict[str, Any]]:
    """同肖加权：唯一肖号压到 5 元下限，差额按原金额权重分给重肖号。

    只改金额分布，号码、注数、总投入、重炮归属都不变：
      - ``role == "after_add"`` 的追加位文案已写死追加额，不参与重排；
      - 全票没有重肖时不动作（钱无处可放，等于原票）。
    """
    if not zodiac_map or not picks:
        return picks
    zodiac = {id(p): str(zodiac_map.get(int(p["number"]), "")) for p in picks}
    eligible = [
        p for p in picks
        if str(p.get("role") or "") != "after_add" and zodiac[id(p)]
    ]
    counts = Counter(zodiac[id(p)] for p in eligible)
    heavy = [p for p in eligible if counts[zodiac[id(p)]] >= 2]
    if not heavy:
        return picks
    original = {id(p): int(p["amount"]) for p in eligible}

    pool = 0
    for p in eligible:
        if counts[zodiac[id(p)]] != 1:
            continue
        amount = int(p["amount"])
        keep = max(SAME_ZODIAC_FLOOR, int(p["base_amount"]))
        if amount <= keep:
            continue
        pool += amount - keep
        p["amount"] = keep
        p["add_amount"] = max(0, keep - int(p["base_amount"]))
    if not pool:
        return picks

    weight_sum = sum(original[id(p)] for p in heavy) or 1
    deltas: list[int] = []
    for p in heavy:
        delta = int(round(pool * original[id(p)] / weight_sum))
        p["amount"] = int(p["amount"]) + delta
        p["add_amount"] = int(p["add_amount"]) + delta
        deltas.append(delta)
    drift = pool - sum(deltas)
    if drift:
        top = max(heavy, key=lambda p: (int(p["amount"]), -int(p["number"])))
        top["amount"] = int(top["amount"]) + drift
        top["add_amount"] = int(top["add_amount"]) + drift
    return picks


# ========== 动态冷区（只降额、不改选号） ==========
# 近 30 期里最冷的 13 连号窗，命中率 ≤ 0.6×（13/49）才触发。
# 干净口径走步（190–364 期，175 期，无跳过）：冷区号最终金额打 3 折且不抬高，
# 投入 11435 → 10589、净利 17564 → 18410、ROI 153.6% → 173.9%，命中不变（48）。
# 选号层降权实测把净利打到 +9484，故本规则只在金额上生效。
COLD_BAND_SIZE = 13
COLD_BAND_WINDOW = 30
COLD_BAND_RATIO = 0.6


def _cold_band(recent: list[int]) -> tuple[int, int] | None:
    """近 30 期最冷的 13 连号窗（闭区间）；历史不足或未达阈值返回 None。"""
    hist = recent[:COLD_BAND_WINDOW]
    if len(hist) < COLD_BAND_WINDOW:
        return None
    best, best_hits = None, 10 ** 9
    for lo in range(1, 49 - COLD_BAND_SIZE + 2):
        hits = sum(1 for x in hist if lo <= x <= lo + COLD_BAND_SIZE - 1)
        if hits < best_hits:
            best, best_hits = lo, hits
    if best is None or best_hits / len(hist) > (COLD_BAND_SIZE / 49) * COLD_BAND_RATIO:
        return None
    return best, best + COLD_BAND_SIZE - 1


PRECISION_BANNED_WEIGHT = -1e9


def _precision_weights(
    days: dict[int, int],
    zodiac_map: dict[int, str],
    latest_number: int,
    recent_specials: list[int],
    tail_heat: dict[int, int],
) -> tuple[dict[int, float], dict[int, str]]:
    """票面仓位重排用的结构分：分越高，越该拿大额。

    只影响**金额分配**，不改选号、不改注数、不改总额。
    正向碎片：生肖回补带（该肖最浅遗漏 20–25）/ 热尾 / 近 3 期重复；
    反向碎片：≥150 天、上期原号、≤1 天、上期开 25–36 时整段拉黑；
    软降权：近 10 期最热肖 ×0.5、上期同尾 ×0.7、连三升时高于上期 ×0.5。

    已下线（实测经不起检验）：极寒配、死区配、活跃配。

    返回 (weights, reasons)：reasons 记录该号**得分最高的那个加分项**，
    仅用于把重炮标签写成真实理由（不改任何分值）。
    """
    numbers = range(1, 50)
    zodiac = {n: zodiac_map.get(n) for n in numbers}
    zod_days: dict[str, int] = {}
    for n in numbers:
        label = zodiac.get(n)
        if not label:
            continue
        gap = int(days.get(n, 0))
        zod_days[label] = gap if label not in zod_days else min(zod_days[label], gap)

    recent3 = [int(latest_number)] + [int(x) for x in list(recent_specials)[:2]]
    recent10 = [int(latest_number)] + [int(x) for x in list(recent_specials)[:9]]
    z10: dict[str, int] = {}
    for n in recent10:
        label = zodiac.get(n)
        if label:
            z10[label] = z10.get(label, 0) + 1
    hot_tails = {t for t, _ in sorted(tail_heat.items(), key=lambda kv: -kv[1])[:3]}
    hot_zodiac = max(z10, key=lambda z: z10[z]) if z10 and max(z10.values()) > 0 else None
    seq = [int(latest_number)] + [int(x) for x in list(recent_specials)[:3]]
    up3 = len(seq) >= 4 and seq[0] > seq[1] > seq[2] > seq[3]

    banned: set[int] = set()
    for n in numbers:
        gap = int(days.get(n, 0))
        if gap >= 150 or gap <= 1 or n == int(latest_number):
            banned.add(n)
    if 25 <= int(latest_number) <= 36:
        banned |= set(range(25, 37))

    weights: dict[int, float] = {}
    reasons: dict[int, str] = {}
    for n in numbers:
        if n in banned:
            weights[n] = PRECISION_BANNED_WEIGHT
            continue
        label = zodiac.get(n)
        gap = int(days.get(n, 0))
        seen10 = z10.get(label, 0)
        score = 0.0
        best_reason = ""
        best_points = 0.0

        def _note(points: float, reason: str) -> None:
            """记录该号得分最高的加分项，只用于标签命名。"""
            nonlocal best_reason, best_points
            if points > best_points:
                best_reason, best_points = reason, points

        if label and 20 <= zod_days.get(label, 9999) <= 25:
            score += 1.5
            _note(1.5, "回补带加注")
        if n % 10 in hot_tails:
            score += 1.0
            _note(1.0, "热尾加注")
        if n in recent3:
            score += 0.5
            _note(0.5, "近3期加注")
        if hot_zodiac and label == hot_zodiac:
            score *= 0.5
        if n % 10 == int(latest_number) % 10:
            score *= 0.7
        if up3 and n > int(latest_number):
            score *= 0.5
        weights[n] = score
        reasons[n] = best_reason
    return weights, reasons


def _reorder_amounts_by_precision(
    picks: list[dict[str, Any]],
    weights: dict[int, float],
    reasons: dict[int, str] | None = None,
) -> None:
    """把票面金额槽位按结构分重新分配：分高的号拿大额，注数与总额不变。"""
    if len(picks) < 2:
        return
    slots = sorted((int(p["amount"]) for p in picks), reverse=True)
    # 稳定排序：同分保持引擎原有顺序，保证结果可复现
    order = sorted(
        range(len(picks)),
        key=lambda index: -weights.get(int(picks[index]["number"]), PRECISION_BANNED_WEIGHT),
    )
    for amount, index in zip(slots, order):
        pick = picks[index]
        # base_amount 只由该号自身的遗漏天数档位决定，不跨号搬运；
        # 总额搬家后，差额进 add_amount，保证 base + add == amount 自洽。
        base = min(int(pick.get("base_amount") or 0), int(amount))
        pick["amount"] = int(amount)
        pick["base_amount"] = base
        pick["add_amount"] = int(amount) - base
        # 重炮标签直接写该号真正拿分的加分项（reasons），
        # 不再按遗漏天数额外推断，避免「漏 4 天却标极寒」这类错配。
        pick["heavy_label"] = (
            (reasons or {}).get(int(pick["number"]), "") if pick["add_amount"] > 0 else ""
        )


def generate_recommendation(
    *,
    latest_number: int,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    pattern_mode: str | None = None,
    previous_numbers: list[int] | None = None,
    # 冷区检测用的更长历史（新→旧，至少 30 期）；缺省时退回 previous_numbers
    recent_specials: list[int] | None = None,
    target_period: str | int | None = None,
    latest_gap: int | None = None,
    tail_heat: dict[int, int] | None = None,
    strategy: str | None = None,
    # ===== 上一期的 omit_map（用于计算 P3 开前 omit） =====
    previous_missing_days: dict[int, int] | None = None,
    # 上期号的开前 omit（给 P3 用，比 previous_missing_days 更直接）
    prev_number_opening_omit: int | None = None,
    # 上期之后各期开前 omit（最新在前，给 P2 极寒连杀用）
    prev_opening_omits: list[int] | None = None,
    # 12 码模式的补码候选（调用方按滚动学习模型打分给出，已按分数降序）；
    # 只在 mode == 12 生效：先按 8 码选号，再按此顺序补齐到 12 码
    boost_numbers: list[int] | None = None,
    # 连升三期趋势软约束开关（回测对比用，默认开启）
    trend_filter: bool = True,
    # 同尾降权开关（默认开启）
    tail_filter: bool = True,
    # 避热肖开关（默认开启）
    hot_zodiac_filter: bool = True,
    **_: Any,
) -> dict[str, Any]:
    """同步生成完整推荐；相同遗漏与上期号码必定得到相同结果。

    strategy: polar / aggro / baseline。
      显式传参时走指定策略；None 时生产默认 aggro；
      设 RULE_ENGINE_FORCE_BASELINE=1 时强制 baseline（测试用）。
    """
    import os as _os
    from services.strategies import get_strategy, AGGRO, BASELINE
    from services.pattern_detector import (
        detect_patterns, get_combined_multiplier, should_block,
        block_reason as _block_reason, status_summary as _status_summary,
    )

    if _os.environ.get("RULE_ENGINE_FORCE_BASELINE"):
        strat = BASELINE
    elif strategy is None:
        strat = AGGRO
    else:
        strat = get_strategy(strategy)
    mode = _mode_number(pattern_mode)
    normalized = f"{mode}码模式"
    latest_number = int(latest_number)
    days = {int(n): int(d) for n, d in missing_days.items()}

    # ========== 手法检测（所有其他逻辑之前先跑） ==========
    # P3 需要上期号的开前 omit：优先用 prev_number_opening_omit，其次从 previous_missing_days 算
    prev_omit_at_open: int | None = prev_number_opening_omit
    if prev_omit_at_open is None and previous_missing_days is not None:
        prev_omit_at_open = int(previous_missing_days.get(int(latest_number), 9999))
    
    pids = detect_patterns(
        current_period=0,
        omit_map=days,
        previous_numbers=list(previous_numbers or [latest_number]),
        draw_dates=None,
        prev_number_omit=prev_omit_at_open,
        prev_opening_omits=prev_opening_omits,
    )
    multiplier = get_combined_multiplier(pids)
    blocked = should_block(pids)  # 独立判断，不再依赖 multiplier == 0
    block_reason = _block_reason(pids) if blocked else ""
    action, badge, badge_color = _status_summary(pids)
    # ========== 实盘执行建议（245 期过滤回测的落地规则） ==========
    # 5× 期全打；1.5× 且仅 P10 单独触发时打；其余建议空仓等 5× 期。
    _codes = {p.code for p in pids}
    if blocked or multiplier == 0:
        bet_advice, bet_advice_label = "skip", "建议跳过"
        bet_advice_reason = "庄家手法判定空仓，本期不下注"
    elif multiplier >= 4.5:
        bet_advice, bet_advice_label = "bet", "建议执行"
        bet_advice_reason = "5× 强信号（P3 极寒回补），历史命中 32.8%，按系统金额执行"
    elif multiplier >= 1.4 and _codes == {"P10"}:
        bet_advice, bet_advice_label = "bet", "建议半注"
        bet_advice_reason = (
            "仅大小偏向单独触发：1.5× 档实测命中 16.7%，统计上无法区分略亏与略赚，改为半注参与"
        )
    elif multiplier >= 1.4:
        bet_advice, bet_advice_label = "bet", "建议半注"
        bet_advice_reason = (
            f"1.5× 期含 {'+'.join(sorted(_codes))}：实测命中 16.1%、盈亏平衡 17.0%，"
            "差距在噪声内，改为半注参与（保留出手频率、单期暴露减半）"
        )
    else:
        bet_advice, bet_advice_label = "skip", "建议跳过"
        bet_advice_reason = "非强信号期，历史收益接近打平，建议空仓"

    # ========== 连升三期趋势软约束 ==========
    # 274 期统计：连升三期后次日 < 最新值 92.3%（随机期望 73.3%，+19pp）。
    # 只做降权（大于最新值的号排到各自池子末尾），不硬剔除，避免掏空极寒池。
    # 注意：previous_numbers 不含最新一期（首位是上一期），所以要连 latest_number
    # 一起判断，否则窗口整体晚一期（例如 01→13→46 已在 18 兑现，却又押到下一期）。
    trend_flag = False
    trend_cap: int | None = None
    trend_note = ""
    _pn = list(previous_numbers or [])
    if trend_filter and len(_pn) >= 2 and latest_number > _pn[0] > _pn[1]:
        trend_flag = True
        trend_cap = int(latest_number)
        trend_note = (
            f"连升三期（{_pn[1]:02d}→{_pn[0]:02d}→{latest_number:02d}）后次日回落概率 92.3%，"
            f"大于 {trend_cap} 的号码已降权，建议手动确认后再下单"
        )

    # ========== 同尾降权（回测用）：同尾连开 6.9%，低于随机 10% ==========
    tail_avoid = int(latest_number) % 10 if tail_filter else None

    # ========== 避热肖（回测用）：仅「近10期出现 ≥3 次且唯一最热」才降权 ==========
    # 237 期回测：最热肖整体命中 7.17%（期望 8.49%，lift 0.84，z −0.73，不显著）；
    # 拆开看只有出现 ≥3 次时才是 1.47%（68 期，lift 0.17，z −2.11）；
    # 出现 ≤2 次时反而是 9.64%（166 期，lift 1.14），高于随机，不该降权。
    # 并列最热（多个肖次数相同）不降权 —— 没有真正的「最热」。
    HOT_ZODIAC_MIN_COUNT = 3
    avoid_numbers: set[int] | None = None
    hot_zodiac_label = ""
    hot_zodiac_numbers: list[int] = []
    _hot_zodiac_count = 0
    if hot_zodiac_filter and zodiac_map:
        recent10 = ([int(latest_number)] + _pn)[:10]
        counts: dict[str, int] = {}
        for x in recent10:
            label = zodiac_map.get(int(x))
            if label:
                counts[label] = counts.get(label, 0) + 1
        if counts:
            top_count = max(counts.values())
            leaders = [label for label, count in counts.items() if count == top_count]
            if top_count >= HOT_ZODIAC_MIN_COUNT and len(leaders) == 1:
                hot_zodiac_label = leaders[0]
                _hot_zodiac_count = top_count
                hot_zodiac_numbers = sorted(
                    int(num) for num, label in zodiac_map.items() if label == hot_zodiac_label
                )
                avoid_numbers = set(hot_zodiac_numbers)

    # ========== 动态冷区：近 30 期最冷的 13 连号窗（不触发时为 None） ==========
    cold_span = _cold_band(
        ([int(latest_number)] + list(recent_specials or _pn))[:COLD_BAND_WINDOW]
    )

    selector = QuantLotterySelector(
        days, latest_number, tail_heat=tail_heat, strategy=strat,
        trend_cap=trend_cap,
        tail_avoid=tail_avoid,
        avoid_numbers=avoid_numbers,
    )
    try:
        selection = selector.generate(mode)
    except ValueError as exc:
        raise RuleEngineError(f"{normalized}在当前硬规则下无合法解：{exc}") from exc

    # ========== 1.5× 档专用选号：趋势 + 热尾 3（S3 回测方案） ==========
    # 221 期回测：1.5× 档原口径 150 期 22 中、净 +130；改用本口径 31 中、净 +3059。
    # 5× 档**不参与**（热尾过滤会剔掉极寒重炮，5× 会从 19 中掉到 11 中）。
    # 任何一步校验不通过都回退原票，保证 1.5× 期永远有合法票面。
    if mode == 8 and not blocked and multiplier and 1.4 <= multiplier < 4.5:
        try:
            from services.half_stake import select_trend_hot_tail
            hot_selection = select_trend_hot_tail(
                days, latest_number, list(previous_numbers or []), tail_heat,
                selector, selection,
            )
            if hot_selection is not None:
                _validate_pattern_constraints(
                    normalized, [], [], hot_selection["final_codes"],
                    days, zodiac_map, strategy=strat.name,
                )
                selection = hot_selection
        except Exception:
            pass

    # ========== 12 码模式：引擎 8 码 + 模型补 4 码 ==========
    # 216 期走步回测：原生 12 码 30.09%、补码版 29.17%（噪声内相同，属换一组号码，
    # 不承诺提高命中率）。补码候选由调用方按「只用过去数据」的模型打分给出；
    # 这里只做去重与禁区过滤，铁律照旧：21–69 天死水号不因补码而破例。
    boosted_numbers: list[int] = []
    if mode == 12 and boost_numbers:
        # 先跑一遍完整 8 码流程（含后处理），拿到与页面完全一致的 8 码票面，再补 4 码；
        # 这样 12 码的前 8 个号一定等于 8 码票面，不会出现"两套引擎"的错位。
        base_numbers: list[int] = []
        try:
            base = generate_recommendation(
                latest_number=latest_number,
                missing_days=missing_days,
                zodiac_map=zodiac_map,
                pattern_mode="8码模式",
                previous_numbers=previous_numbers,
                recent_specials=recent_specials,
                target_period=target_period,
                latest_gap=latest_gap,
                tail_heat=tail_heat,
                strategy=strategy,
                previous_missing_days=previous_missing_days,
                prev_number_opening_omit=prev_number_opening_omit,
                prev_opening_omits=prev_opening_omits,
                trend_filter=trend_filter,
                tail_filter=tail_filter,
                hot_zodiac_filter=hot_zodiac_filter,
            )
            base_numbers = [
                int(p["number"]) for p in base["picks"] if p.get("role") != "after_add"
            ][:8]
        except (RuleEngineError, ValueError):
            base_numbers = []
        picked = list(dict.fromkeys(base_numbers or [int(n) for n in selection["final_codes"]]))
        banned_lo, banned_hi = strat.banned_range
        picked_set = set(picked)
        for candidate in boost_numbers:
            number = int(candidate)
            if number in picked_set or not (1 <= number <= 49):
                continue
            if banned_lo <= days.get(number, 9999) <= banned_hi:
                continue
            picked_set.add(number)
            boosted_numbers.append(number)
            if len(picked_set) >= 12:
                break
        if len(picked_set) == 12:
            selection = dict(selection)
            selection["final_codes"] = picked + boosted_numbers
        else:
            # 补不满（禁区过滤掉太多候选）时回退原生 12 码，保证永远有合法票面
            boosted_numbers = []

    # quota 展示用当前 strategy 的
    active_quota, warm_quota, extreme_quota = strat.quotas[mode]
    actual_quota = (
        f"活跃{len(selection['active_pool'])}+温号/次极寒{len(selection['warm_pool'])}"
        f"+极寒{len(selection['extreme_pool'])}"
    )

    _validate_pattern_constraints(
        normalized,
        [],
        [],
        selection["final_codes"],
        days,
        zodiac_map,
        strategy=strat.name,
    )
    # 重炮 picks：按手法动态数量
    base_limit = HEAVY_MODE_QUOTAS[mode]
    # P3 回补期：重炮翻倍（活跃号命中率 52.6%）
    heavy_limit = base_limit * 2 if any(p.code == "P3" for p in pids) else base_limit
    # normal 期：重炮减半（低命中期不需要重注）
    if not pids:
        heavy_limit = max(1, base_limit // 2)
    
    heavy_picks = _select_heavy_picks(
        selection=selection,
        missing_days=days,
        latest_number=latest_number,
        previous_numbers=previous_numbers,
        zodiac_map=dict(zodiac_map or {}),
        limit=heavy_limit,
    )
    heavy_by_number = {int(p["number"]): p for p in heavy_picks}

    def _base_stake(number: int) -> int:
        """基础注分档（元）：极寒 6、起爆点 5、其余 3。

        - 极寒：遗漏 ≥60 天，资金押反转
        - 起爆点：活跃 5–15 天（引擎活跃池最高优先级）
        - 其余：活跃 0–4 / 16–20 天，最低档 3 元
        """
        days_omit = days.get(number, 0)
        if days_omit >= 60:
            return 6
        if 5 <= days_omit <= 15:
            return 5
        return 3

    picks = []
    boosted_set = set(boosted_numbers)
    for number in selection["final_codes"]:
        heavy = heavy_by_number.get(number)
        if number in boosted_set:
            reason = "模型补码：滚动学习打分（只用开奖前可见数据）靠前，补齐第 9–12 码"
        else:
            reason = _make_reason(number, selection, days, latest_number, tail_heat)
        if heavy:
            reason = f"{reason}·{heavy['label']}：{heavy['reason']}"
        base_stake = _base_stake(number)
        add_stake = int(heavy["add_amount"]) if heavy else 0
        picks.append({
            "number": number,
            "base_amount": base_stake,
            "add_amount": add_stake,
            "amount": base_stake + add_stake,
            "heavy_label": str(heavy["label"]) if heavy else "",
            "role": "defense",
            "reason": reason,
        })

    # 连升三期软约束：对降权后仍入选的高位号打标，提示用户手动确认
    if trend_flag and trend_cap is not None:
        for p in picks:
            if p["number"] > trend_cap:
                p["trend_warn"] = True
                p["reason"] = (
                    f"{p['reason']}·⚠ 高于上期 {trend_cap}，趋势降权项，请手动确认"
                )

    # 避热肖：降权后仍入选的热肖号打标，提示手动确认
    if hot_zodiac_numbers:
        for p in picks:
            if p["number"] in avoid_numbers:
                p["hot_zodiac_warn"] = True
                p["reason"] = (
                    f"{p['reason']}·⚠ 属于近10期最热生肖{hot_zodiac_label}，已降权，请手动确认"
                )

    # ========== multiplier 真正应用到投注额 ==========
    # blocked=True 或 multiplier=0 → 空仓（金额全清零，但号码保留展示供参考）
    if blocked or multiplier == 0:
        for p in picks:
            p["base_amount"] = 0
            p["add_amount"] = 0
            p["amount"] = 0
    elif multiplier > 1:
        # 只放大"重炮加注部分"，基础注按 3/5/6 分档原样保留
        for p in picks:
            base = p["base_amount"]
            p["amount"] = int(base + p["add_amount"] * multiplier)
            if p["add_amount"] > 0:
                p["add_amount"] = p["amount"] - base

    # ========== 方案 A：1.5× 档按半注执行 ==========
    # 1.5× 档实测命中 16.1%，8 码盈亏平衡 17.0%，只差 0.9pp（统计上无法区分）。
    # 完全空仓会让出手频率掉到约 39% 且长期空窗；改为半注参与：
    # 基础注降一档（6→5、5→3、3→3，最低 3 元），重炮加注减半。
    if not blocked and multiplier and 1.4 <= multiplier < 4.5:
        for p in picks:
            base = p["base_amount"]
            p["base_amount"] = 5 if base >= 6 else 3
            p["add_amount"] = max(0, int(round(p["add_amount"] * 0.5)))
            p["amount"] = p["base_amount"] + p["add_amount"]

    # ========== 1.5× / 5× 追加位：票内最冷号 +6 元；重炮+12 加 3–6 元 ==========
    # 回测口径（190–357 期，票面与重炮都不动、只追加）：
    #   1.5× 期 110 期：最冷号+6 净 +1314、重炮+12 净 +1128，叠加净 +2442，ROI 82.7%→107.5%
    #   5× 期 38 期：最冷号+6 净 +900、重炮+12 净 +543，叠加净 +1443，命中 34.2%→42.1%，ROI 215%→226%
    # 追加号不在票内时以「追加位」新增（role=after_add，base_amount=0），不改编 8 码结构。
    if (
        not blocked
        and multiplier
        and multiplier >= 1.4
        and normalized == "8码模式"
        and picks
    ):
        _stake_tag = "5× 期" if multiplier >= 4.5 else "1.5× 期"
        _heavy_pick = max(picks, key=lambda p: (int(p["amount"]), -int(p["number"])))
        _cold_pick = max(
            picks, key=lambda p: (int(days.get(int(p["number"]), 0)), -int(p["number"]))
        )
        _cold_pick["add_amount"] = int(_cold_pick["add_amount"]) + 6
        _cold_pick["amount"] = int(_cold_pick["amount"]) + 6
        _cold_pick["after_add"] = f"{_stake_tag}·票内最冷号追加 6 元"
        _p12 = int(_heavy_pick["number"]) + 12
        if _p12 <= 49:
            _p12_days = int(days.get(_p12, 0))
            _p12_delta = 6 if 21 <= _p12_days <= 69 else 3
            _p12_pick = next((p for p in picks if int(p["number"]) == _p12), None)
            if _p12_pick is not None:
                _p12_pick["add_amount"] = int(_p12_pick["add_amount"]) + _p12_delta
                _p12_pick["amount"] = int(_p12_pick["amount"]) + _p12_delta
                _p12_pick["after_add"] = (
                    f"{_stake_tag}·重炮{int(_heavy_pick['number']):02d}+12 追加 {_p12_delta} 元"
                )
            else:
                picks.append(
                    {
                        "number": _p12,
                        "base_amount": 0,
                        "add_amount": _p12_delta,
                        "amount": _p12_delta,
                        "heavy_label": "",
                        "role": "after_add",
                        "after_add": (
                            f"{_stake_tag}·重炮{int(_heavy_pick['number']):02d}+12 追加 {_p12_delta} 元"
                        ),
                        "reason": (
                            f"重炮{int(_heavy_pick['number']):02d} 同肖上移 +12 的追加位："
                            f"{_stake_tag}专项；当前遗漏 {_p12_days} 天"
                        ),
                    }
                )

    # ========== 同肖加权：唯一肖号压到 5 元下限，差额按原金额权重分给重肖号 ==========
    # 回测口径（190–358 期，共 189 期；号码、注数、总投入都不变，只重排票内金额）：
    #   净利 21678 → 29104（+34.3%），ROI 177.6% → 238.4%；
    #   最大回撤 838 → 838、最长连黑 11 → 11（风险指标完全不变，亏损期投入未动）。
    #   189 期中 102 期实际重排，87 期没有「>5 元的唯一肖号」可压，票面不动。
    # 口径要点：同肖多号是正资产（去重换号 −6pp、降注 −39%），所以只把权重从唯一肖挪向重肖。
    picks = _apply_same_zodiac_weight(picks, zodiac_map)

    # ========== 动态冷区降额：最终金额打 3 折，且不抬高（3 元仍是 3 元） ==========
    if cold_span:
        lo, hi = cold_span
        for p in picks:
            old = int(p["amount"])
            if old <= 0 or not (lo <= int(p["number"]) <= hi):
                continue
            new = min(old, max(5, int(round(old * 0.3 / 5)) * 5))
            if new >= old:
                continue
            p["base_amount"] = min(int(p["base_amount"]), new)
            p["add_amount"] = new - int(p["base_amount"])
            p["amount"] = new
            p["cold_band_warn"] = True
            p["reason"] = (
                f"{p['reason']}·⚠ 落在近 30 期最冷 {lo}–{hi} 区，金额打 3 折"
            )

    # ===== 仓位重排：金额槽位按结构分重新分配（不改选号 / 注数 / 总额） =====
    if not blocked and picks and any(int(p["amount"]) > 0 for p in picks):
        _precision_scores, _precision_reasons = _precision_weights(
            days,
            dict(zodiac_map or {}),
            int(latest_number),
            list(recent_specials or previous_numbers or []),
            dict(tail_heat or {}),
        )
        _reorder_amounts_by_precision(picks, _precision_scores, _precision_reasons)

    # heavy_picks 金额与 picks 对齐（分档后基础注不再固定 5 元）
    _pick_by_number = {int(p["number"]): p for p in picks}
    for hp in heavy_picks:
        src = _pick_by_number.get(int(hp["number"]))
        if src is not None:
            hp["amount"] = src["amount"]
            hp["add_amount"] = src["add_amount"]

    # 三中三（平码 6 个里命中 ≥3 即中）：只买票面金额最高的前 3 号，1 注 5 元、赔率 600。
    # 独立观察项：不参与选号、金额、倍数与执行建议；234 期回测 2 次命中、ROI +412.8%。
    _t3 = sorted(picks, key=lambda p: -int(p.get("amount") or 0))[:3]
    three3 = {
        "numbers": [int(p["number"]) for p in _t3],
        "unit": 5,
        "odds": 600,
        "cost": 5,
        "label": "三中三",
        "note": "平码里中 3 个即中；每期 5 元单注，买票面金额最高的前 3 号",
    }

    return {
        "picks": picks,
        "three3": three3,
        "heavy_picks": heavy_picks,
        "heavy_copy_text": _build_heavy_copy_text(normalized, picks, heavy_picks),
        "pattern_mode": normalized,
        "formation": build_pattern_payload(normalized, picks),
        "strategy": strat.name,
        "strategy_display": strat.display_name,
        # ========== 庄家手法 + 加注建议（前端展示用） ==========
        "detected_patterns": [
            {"code": p.code, "name": p.name, "description": p.description,
             "multiplier": p.multiplier, "hit_rate": p.hit_rate, "roi": p.roi}
            for p in pids
        ],
        "multiplier": multiplier,       # 建议加注倍数
        # 三档决策（比 multiplier_display 更精确，考虑 P3 强信号盖过 P9 弱信号）
        "action": action,               # "5× 极加注" / "空仓（强制拦截）" / ...
        "badge": badge,                 # "🔥 MAX BULL" / "🛑 BLOCK" / ...
        "badge_color": badge_color,     # "emerald" / "red" / ...
        "blocked": blocked,              # 是否应该拦截
        "block_reason": block_reason if blocked else "",
        # 实盘执行建议（5× 全打 / 仅 P10 的 1.5× 可打 / 其余空仓）
        "bet_advice": bet_advice,          # "bet" / "skip"
        "bet_advice_label": bet_advice_label,
        "bet_advice_reason": bet_advice_reason,
        # 连升三期趋势软约束（> cap 的号已降权，前端需提示手动确认）
        "trend_flag": trend_flag,
        "trend_cap": trend_cap,
        "trend_note": trend_note,
        # 避热肖（仅近10期出现 ≥3 次且唯一最热时才降权）
        "hot_zodiac_label": hot_zodiac_label,
        "hot_zodiac_numbers": hot_zodiac_numbers,
        "hot_zodiac_note": (
            f"近10期最热生肖 {hot_zodiac_label} 已开出 {_hot_zodiac_count} 次，"
            f"该条件下期开出仅 1.5%（随机 8.5%，237 期实测），"
            f"已降权：{'、'.join(f'{n:02d}' for n in hot_zodiac_numbers)}"
            if hot_zodiac_label else ""
        ),
        # 同尾降权（与上期同尾的号排到末尾）
        "tail_avoid": tail_avoid,
        # 动态冷区（近 30 期最冷 13 连号窗；落在区内的号金额打 3 折，不改选号）
        "cold_band": list(cold_span) if cold_span else [],
        "market_judgment": (
            f"本地规则·{strat.display_name}·{actual_quota}·"
            f"手法{'+'.join(p.name for p in pids) if pids else '无'}·"
            f"建议加注{multiplier:g}×，"
            f"{strat.description}"
        ),
        "logic_brief": (
            f"{MODE_NAMES[mode]}·{strat.display_name}{active_quota}+{warm_quota}+{extreme_quota}"
            f"·活跃区间{strat.active_range[0]}–{strat.active_range[1]}天"
            f"·极寒区间≥{strat.warm_range[0]}天"
            f"·禁区{strat.banned_range[0]}–{strat.banned_range[1]}天绝对禁选"
        ),
        "attempts": 0,
        "violations": [],
        **selection,
        "ai_context": _build_ai_context(
            target_period=target_period,
            latest_number=latest_number,
            latest_gap=latest_gap,
            previous_numbers=previous_numbers,
            zodiac_map=dict(zodiac_map or {}),
            missing_days=days,
            pattern_mode=normalized,
            selection=selection,
            picks=picks,
            heavy_picks=heavy_picks,
        ),
    }
