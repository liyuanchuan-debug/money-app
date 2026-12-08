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

PATTERN_CONFIG: dict[str, dict[str, Any]] = {
    f"{mode}码模式": {
        "pattern": f"{mode}码平推",
        "tiers": {
            "primary": {"count": 0, "amount": 5, "key": "平推_5元"},
            "secondary": {"count": 0, "amount": 5, "key": "平推_5元"},
            "defense": {"count": mode, "amount": 5, "key": "平推_5元"},
        },
        "pool_rule": (
            f"{MODE_NAMES[mode]}：活跃{quotas[0]}+温号{quotas[1]}+极寒{quotas[2]}；"
            "极寒不足用温号补位；40-79天死水绝对禁选"
        ),
    }
    for mode, quotas in QuantLotterySelector.MODE_QUOTAS.items()
}


class RuleEngineError(ValueError):
    """双极轮动硬规则下无法生成完整阵型。"""


def _mode_number(pattern_mode: str | None) -> int:
    normalized = normalize_pattern_mode(pattern_mode)
    mode = int(normalized.removesuffix("码模式"))
    if mode not in QuantLotterySelector.MODE_QUOTAS:
        raise RuleEngineError("财富密码仅支持8、12、16、24码模式")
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
    **_: Any,
) -> None:
    """终检完整注数、全局去重与死水禁选，不再附加生肖或热尾限制。"""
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
    dead_water = [n for n in all_numbers if 40 <= missing_days.get(n, 999) <= 79]
    if dead_water:
        raise RuleEngineError(f"{mode}码模式绝对禁选40-79天死水号：{dead_water}")


def _make_reason(
    number: int,
    selection: dict[str, list[int]],
    missing_days: dict[int, int],
    latest_number: int,
) -> str:
    days = missing_days[number]
    if number in selection["active_pool"]:
        parts = [f"遗漏{days}天", "活跃起爆区"]
        if 5 <= days <= 15:
            parts.append("黄金起爆点")
    elif number in selection["warm_pool"]:
        parts = [f"遗漏{days}天", "温号中继区"]
    else:
        parts = [f"遗漏{days}天", "极寒核爆防守"]
        if abs(number - latest_number) % 12 == 0:
            parts.append("上期同肖优先")
        elif number % 10 == latest_number % 10:
            parts.append("上期同尾优先")
    return "·".join(parts)


def _select_heavy_picks(
    *,
    selection: dict[str, list[int]],
    missing_days: dict[int, int],
    latest_number: int,
    previous_numbers: list[int] | None,
    zodiac_map: dict[int, str],
    limit: int = 4,
) -> list[dict[str, Any]]:
    """从当期平推票中按题材筛选重炮；缺槽留空，不为凑数放宽规则。"""
    final_codes = selection["final_codes"]
    used: set[int] = set()
    heavy: list[dict[str, Any]] = []

    def append(number: int, label: str, add_amount: int, reason: str) -> None:
        used.add(number)
        heavy.append({
            "number": number,
            "label": label,
            "zodiac": zodiac_map.get(number, ""),
            "base_amount": 5,
            "add_amount": add_amount,
            "amount": 5 + add_amount,
            "reason": reason,
        })

    recent = [latest_number, *list(previous_numbers or [])[:5]]
    zodiac_counts = Counter(
        zodiac_map.get(n, "") for n in recent if zodiac_map.get(n)
    )
    mainline = [
        n for n in final_codes
        if 5 <= missing_days[n] <= 15
        and zodiac_counts.get(zodiac_map.get(n, ""), 0) >= 2
    ]
    mainline.sort(
        key=lambda n: (
            -zodiac_counts[zodiac_map[n]],
            abs(missing_days[n] - 10),
            missing_days[n],
            n,
        )
    )
    if mainline:
        number = mainline[0]
        zodiac = zodiac_map[number]
        append(
            number,
            "绝杀主攻",
            10,
            f"近6期{zodiac}出现{zodiac_counts[zodiac]}次·遗漏{missing_days[number]}天主线洗盘起爆点",
        )
    if len(heavy) >= limit:
        return heavy

    extreme = [
        n for n in final_codes
        if n not in used
        and missing_days[n] >= 80
        and (
            abs(n - latest_number) % 12 == 0
            or n % 10 == latest_number % 10
        )
    ]
    extreme.sort(
        key=lambda n: (
            0 if abs(n - latest_number) % 12 == 0 else 1,
            -missing_days[n],
            n,
        )
    )
    if extreme:
        number = extreme[0]
        link = "同肖" if abs(number - latest_number) % 12 == 0 else "同尾"
        append(
            number,
            "极寒接力",
            10,
            f"与上期{latest_number:02d}{link}·遗漏{missing_days[number]}天极寒接力防守",
        )
    if len(heavy) >= limit:
        return heavy

    same_tail = [
        n for n in final_codes
        if n not in used
        and 26 <= missing_days[n] <= 39
        and n % 10 == latest_number % 10
    ]
    same_tail.sort(key=lambda n: (abs(missing_days[n] - 37), n))
    if same_tail:
        number = same_tail[0]
        append(
            number,
            "同尾奇兵",
            5,
            f"与上期{latest_number:02d}同尾·遗漏{missing_days[number]}天温号黄金区",
        )
    if len(heavy) >= limit:
        return heavy

    cold = [n for n in final_codes if missing_days[n] >= 80]
    if cold:
        number = max(cold, key=lambda n: (missing_days[n], -n))
        if number not in used:
            append(
                number,
                "明牌妖王",
                5,
                f"平推票内最大遗漏{missing_days[number]}天·小额极寒防爆",
            )

    # 24码等较大阵型允许同类合格题材顺延；仍不拿普通号码凑满配额。
    extras = [
        (mainline, "绝杀主攻", 10, "主线洗盘起爆点"),
        (extreme, "极寒接力", 10, "极寒同肖同尾接力"),
        (same_tail, "同尾奇兵", 5, "温号同尾联动"),
    ]
    for candidates, label, add_amount, reason in extras:
        for number in candidates:
            if len(heavy) >= limit:
                return heavy
            if number not in used:
                append(
                    number,
                    label,
                    add_amount,
                    f"遗漏{missing_days[number]}天·{reason}",
                )
    return heavy


def _build_heavy_copy_text(
    pattern_mode: str,
    picks: list[dict[str, Any]],
    heavy_picks: list[dict[str, Any]],
) -> str:
    """生成基础平推与额外加注分开列示的完整实战单。"""
    mode = _mode_number(pattern_mode)
    base_numbers = "、".join(f"{int(p['number']):02d}" for p in picks)
    base_total = mode * 5
    heavy_total = sum(int(p["add_amount"]) for p in heavy_picks)
    lines = [
        f"基础平推（{mode}码）：",
        f"{base_numbers}：各5元；",
        "重炮加注：",
    ]
    if heavy_picks:
        lines.extend(
            f"{int(p['number']):02d}（{p['label']}）：再加{int(p['add_amount'])}元，"
            f"单压{int(p['amount'])}元；"
            for p in heavy_picks
        )
    else:
        lines.append("本期无合格重炮，不加注；")
    lines.append(f"加注小计：{heavy_total}元；总投注：{base_total + heavy_total}元。")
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


def generate_recommendation(
    *,
    latest_number: int,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    pattern_mode: str | None = None,
    previous_numbers: list[int] | None = None,
    target_period: str | int | None = None,
    latest_gap: int | None = None,
    tail_heat: dict[int, int] | None = None,
    **_: Any,
) -> dict[str, Any]:
    """同步生成完整推荐；相同遗漏与上期号码必定得到相同结果。"""
    mode = _mode_number(pattern_mode)
    normalized = f"{mode}码模式"
    latest_number = int(latest_number)
    days = {int(n): int(d) for n, d in missing_days.items()}
    try:
        selection = QuantLotterySelector(
            days, latest_number, tail_heat=tail_heat
        ).generate(mode)
    except ValueError as exc:
        raise RuleEngineError(f"{normalized}在当前硬规则下无合法解：{exc}") from exc

    _validate_pattern_constraints(
        normalized,
        [],
        [],
        selection["final_codes"],
        days,
        zodiac_map,
    )
    heavy_picks = _select_heavy_picks(
        selection=selection,
        missing_days=days,
        latest_number=latest_number,
        previous_numbers=previous_numbers,
        zodiac_map=dict(zodiac_map or {}),
        limit=HEAVY_MODE_QUOTAS[mode],
    )
    heavy_by_number = {int(p["number"]): p for p in heavy_picks}
    picks = []
    for number in selection["final_codes"]:
        heavy = heavy_by_number.get(number)
        reason = _make_reason(number, selection, days, latest_number)
        if heavy:
            reason = f"{reason}·{heavy['label']}：{heavy['reason']}"
        picks.append({
            "number": number,
            "base_amount": 5,
            "add_amount": int(heavy["add_amount"]) if heavy else 0,
            "amount": int(heavy["amount"]) if heavy else 5,
            "heavy_label": str(heavy["label"]) if heavy else "",
            "role": "defense",
            "reason": reason,
        })
    active_quota, warm_quota, extreme_quota = QuantLotterySelector.MODE_QUOTAS[mode]
    actual_quota = (
        f"活跃{len(selection['active_pool'])}+温号{len(selection['warm_pool'])}"
        f"+极寒{len(selection['extreme_pool'])}"
    )
    return {
        "picks": picks,
        "heavy_picks": heavy_picks,
        "heavy_copy_text": _build_heavy_copy_text(normalized, picks, heavy_picks),
        "pattern_mode": normalized,
        "formation": build_pattern_payload(normalized, picks),
        "market_judgment": (
            f"本地规则·双极轮动过滤期·{actual_quota}，"
            "0-25天活跃区优先·5-15天黄金起爆点优先·极寒热尾/同肖同尾优先·40-79天死水绝对禁选"
        ),
        "logic_brief": (
            f"{MODE_NAMES[mode]}·双极轮动{active_quota}+{warm_quota}+{extreme_quota}"
            "·极寒不足温号补位·确定性去重与升序"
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
