"""DeepSeek API 集成 —— 用 AI 生成财富密码。

职责：
- 组装用户指定的输入数据（最新6肖、极寒号、近3期、完整号码池）
- 调用 DeepSeek Chat Completions API
- **铁面无私的规则校验**：AI 输出必须通过铁律检查，违规带原因重试（最多 3 次）
- 解析 JSON 响应，返回 picks 列表

设计原则：大模型负责逻辑推理，Python 负责规则校验。
AI 违反铁律（生肖≤2、注数 1-2-3、极寒/明牌/刚破冷禁区）时，
把违规原因回传给 AI 重新生成，连续 3 次仍违规则报错，绝不静默放行。

Key 从 DEEPSEEK_API_KEY 环境变量读取；缺失时返回明确错误，
不让引擎静默回退。
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import Counter
from typing import Any

from services.pnl import normalize_pattern_mode

logger = logging.getLogger(__name__)

DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
# 低温度：同一期数据下输出尽量稳定（DeepSeek API 无官方 seed 参数，无法完全确定性）
DEEPSEEK_TEMPERATURE = 0.1
# 铁律校验最多尝试次数（首次 + 4 次带违规原因的重试，未通过则持续退回重做）
MAX_ATTEMPTS = 5


def _get_api_key() -> str | None:
    return os.getenv("DEEPSEEK_API_KEY") or None


# 多阵型四象限硬配额：极寒 / 深水 / 浅温 / 极热
QUADRANT_QUOTAS: dict[str, tuple[int, int, int, int]] = {
    "8码模式": (2, 2, 2, 2),
    "12码模式": (4, 3, 3, 2),
    "16码模式": (5, 4, 4, 3),
}

# 回测阵型：码数 → 档位数量 / 金额 / 区间规则
PATTERN_CONFIG: dict[str, dict[str, Any]] = {
    "6码模式": {
        "pattern": "1-2-3",
        "tiers": {
            "primary": {"count": 1, "amount": 20, "key": "1档_主攻_20元"},
            "secondary": {"count": 2, "amount": 10, "key": "2档_中坚_10元"},
            "defense": {"count": 3, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": (
            "1档（20元×1）：极品极寒 >80 天优先；回头肖可 10-15 天浅温；"
            "无回头肖时取不到极寒可退极热 <10 天。\n"
            "2档（10元×2）：1 个 10-15 浅温 + 1 个 40-60 深水。\n"
            "3档（5元×3）：1 个最冷极寒兜底 + 2 个 36-50 中深水。"
        ),
    },
    "8码模式": {
        "pattern": "2-3-3",
        "tiers": {
            "primary": {"count": 2, "amount": 10, "key": "1档_主攻_10元"},
            "secondary": {"count": 3, "amount": 5, "key": "2档_中坚_5元"},
            "defense": {"count": 3, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": (
            "8 注必须严格按四象限配额 2/2/2/2 选号：\n"
            "极寒号（>80 天）2 个、深水号（40-60 天）2 个、"
            "浅温号（8-15 天）2 个、极热号（1-7 天）2 个。\n"
            "每个象限优先选非近3期 ABA 生肖，非 ABA 号码不足时才回补 ABA 生肖。"
        ),
    },
    "12码模式": {
        "pattern": "2-4-6",
        "tiers": {
            "primary": {"count": 2, "amount": 10, "key": "1档_主攻_10元"},
            "secondary": {"count": 4, "amount": 5, "key": "2档_中坚_5元"},
            "defense": {"count": 6, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": (
            "12 注必须严格按四象限配额 4/3/3/2 选号：\n"
            "极寒号（>80 天）4 个、深水号（40-60 天）3 个、"
            "浅温号（8-15 天）3 个、极热号（1-7 天）2 个。\n"
            "每个象限优先选非近3期 ABA 生肖，非 ABA 号码不足时才回补 ABA 生肖。"
        ),
    },
    "16码模式": {
        "pattern": "3-6-7",
        "tiers": {
            "primary": {"count": 3, "amount": 10, "key": "1档_主攻_10元"},
            "secondary": {"count": 6, "amount": 5, "key": "2档_中坚_5元"},
            "defense": {"count": 7, "amount": 5, "key": "3档_防守_5元"},
        },
        "pool_rule": (
            "16 注必须严格按四象限配额 5/4/4/3 选号：\n"
            "极寒号（>80 天）5 个、深水号（40-60 天）4 个、"
            "浅温号（8-15 天）4 个、极热号（1-7 天）3 个。\n"
            "每个象限优先选非近3期 ABA 生肖，非 ABA 号码不足时才回补 ABA 生肖。"
        ),
    },
}


def _pattern_band_ok(pattern_mode: str, days: int) -> bool:
    """多码阵型只允许四个指定象限，其他遗漏区间全部禁止。"""
    return pattern_mode in QUADRANT_QUOTAS and (
        days > 80 or 40 <= days <= 60 or 8 <= days <= 15 or 1 <= days <= 7
    )


def _pattern_priority_groups(
    pattern_mode: str,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    excluded_zodiacs: set[str] | None = None,
    aba_zodiacs: set[str] | None = None,
) -> list[list[int]]:
    """按四象限硬配额选号；每个象限均优先避开 ABA 生肖。"""
    quotas = QUADRANT_QUOTAS.get(pattern_mode)
    if quotas is None:
        return []
    quota_specs = [
        ([n for n in range(1, 50) if missing_days.get(n, 0) > 80], quotas[0], True),
        ([n for n in range(1, 50) if 40 <= missing_days.get(n, 0) <= 60], quotas[1], True),
        ([n for n in range(1, 50) if 8 <= missing_days.get(n, 0) <= 15], quotas[2], False),
        ([n for n in range(1, 50) if 1 <= missing_days.get(n, 0) <= 7], quotas[3], False),
    ]
    zodiac_counts: Counter[str] = Counter()
    quota_groups: list[list[int]] = []
    aba_set = aba_zodiacs or set()
    for candidates, quota, coldest_first in quota_specs:
        ordered = sorted(
            candidates,
            key=lambda n: (
                (zodiac_map or {}).get(n, "") in aba_set,
                -missing_days[n] if coldest_first else missing_days[n],
                n,
            ),
        )
        selected: list[int] = []
        for n in ordered:
            zodiac = (zodiac_map or {}).get(n, "")
            if zodiac in (excluded_zodiacs or set()):
                continue
            if zodiac and zodiac_counts[zodiac] >= 2:
                continue
            selected.append(n)
            if zodiac:
                zodiac_counts[zodiac] += 1
            if len(selected) == quota:
                break
        quota_groups.append(selected)
    return quota_groups


def _required_pattern_numbers(
    pattern_mode: str,
    missing_days: dict[int, int],
    zodiac_map: dict[int, str] | None = None,
    aba_zodiacs: set[str] | None = None,
) -> set[int]:
    """返回四象限配额与同肖上限共同确定的号码。"""
    return {
        n
        for group in _pattern_priority_groups(
            pattern_mode, missing_days, zodiac_map, aba_zodiacs=aba_zodiacs
        )
        for n in group
    }


def _validate_pattern_constraints(
    pattern_mode: str,
    primary: list[int],
    secondary: list[int],
    defense: list[int],
    missing_days: dict[int, int],
    zodiac_map: dict[int, str],
    aba_zodiacs: list[str] | None,
) -> None:
    """阵型最终硬闸：档位、死温区、四象限配额均不可降级。"""
    tiers = PATTERN_CONFIG[pattern_mode]["tiers"]
    actual = {
        "primary": primary,
        "secondary": secondary,
        "defense": defense,
    }
    for role, numbers in actual.items():
        expected = int(tiers[role]["count"])
        if len(numbers) != expected:
            raise ValueError(
                f"{pattern_mode} 档位数量不符：{role} 应为 {expected}，实际 {len(numbers)}"
            )
    all_numbers = [*primary, *secondary, *defense]
    if len(set(all_numbers)) != len(all_numbers):
        raise ValueError(f"{pattern_mode} 号码重复：{all_numbers}")
    death_zone = sorted(n for n in all_numbers if 20 <= missing_days.get(n, 999) <= 35)
    if death_zone:
        raise ValueError(f"20-35天死刑区过滤失败：{death_zone}")
    if pattern_mode == "6码模式":
        aba_set = set(aba_zodiacs or [])
        aba_violations = [
            n for n in primary if zodiac_map.get(n, "") in aba_set
        ]
        if aba_violations:
            raise ValueError(f"杀ABA规律失败：主攻号码 {aba_violations} 属于禁选生肖")
        return
    quotas = QUADRANT_QUOTAS[pattern_mode]
    quota_actual = [
        sum(missing_days.get(n, 0) > 80 for n in all_numbers),
        sum(40 <= missing_days.get(n, 0) <= 60 for n in all_numbers),
        sum(8 <= missing_days.get(n, 0) <= 15 for n in all_numbers),
        sum(1 <= missing_days.get(n, 0) <= 7 for n in all_numbers),
    ]
    if quota_actual != list(quotas):
        raise ValueError(
            f"{pattern_mode} 配额失败："
            f"极寒/深水/浅温/极热实际为 {'/'.join(map(str, quota_actual))}，"
            f"必须为 {'/'.join(map(str, quotas))}（>80 / 40-60 / 8-15 / 1-7 天）"
        )


def build_pattern_payload(pattern_mode: str, picks: list[dict[str, Any]]) -> dict[str, Any]:
    """把扁平台账 picks 转成前端可直接展示的阵型 JSON。"""
    pattern_mode = normalize_pattern_mode(pattern_mode)
    cfg = PATTERN_CONFIG[pattern_mode]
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
        "pattern_mode": pattern_mode,
        "pattern": cfg["pattern"],
        "tiers": tiers,
    }


def _build_system_prompt(pattern_mode: str = "6码模式") -> str:
    pattern_mode = normalize_pattern_mode(pattern_mode)
    cfg = PATTERN_CONFIG[pattern_mode]
    tiers = cfg["tiers"]
    p_cfg, s_cfg, d_cfg = tiers["primary"], tiers["secondary"], tiers["defense"]
    total_amount = sum(
        int(tiers[k]["count"]) * int(tiers[k]["amount"])
        for k in ("primary", "secondary", "defense")
    )

    def _item(n: int) -> str:
        return f'{{"number": {n}, "reason": "遗漏XX天，说明"}}'

    def _tier_json(key: str, count: int, start: int, as_list: bool) -> str:
        items = ", ".join(_item(start + i) for i in range(count))
        if not as_list and count == 1:
            return f'  "{key}": {items}'
        return f'  "{key}": [{items}]'

    output_template = "{\n" + ",\n".join(
        [
            '  "target_period": "第XXX期"',
            f'  "阵型模式": "{pattern_mode}"',
            '  "回头肖判定": "说明近3期序列，指出哪只生肖是回头肖；无则写「无A-B-A」"',
            _tier_json(p_cfg["key"], int(p_cfg["count"]), 6, as_list=int(p_cfg["count"]) > 1),
            _tier_json(s_cfg["key"], int(s_cfg["count"]), 20, as_list=True),
            _tier_json(d_cfg["key"], int(d_cfg["count"]), 30, as_list=True),
        ]
    ) + "\n}"

    if pattern_mode == "6码模式":
        aba_self_check = "近6期触发杀规律期时，1 档是否避开 ABA 生肖？"
        aba_rules = """0. 【ABA 规律熔断（防庄家杀规律）】：若【近6期】已出现 2 次及以上 A-B-A 形态，
   则强制判定为【杀规律期】：严禁把任何 A-B-A 形态中的生肖放进 1 档主攻！
1. 【识别回头肖】：观察【近3期开奖】的生肖序列（最新在前）。如果出现 A-B-A，非杀规律期时 1 档第一注必须抓生肖 A。
2. 【同肖双保险】：主攻锁定回头肖 A 后，必须在 2档或 3档补一个 A 生肖的深水号（遗漏 >40 天）。"""
    else:
        aba_self_check = "各象限是否优先避开近3期 ABA 生肖，且仅不足配额时回补？"
        aba_rules = """0. 【四象限 ABA 避让】：若【近3期】出现 A-B-A，每个象限都优先选择未涉及 ABA 的生肖；
   只有该象限非 ABA 号码不足硬配额时，才允许回补 ABA 生肖，不得因此减少或突破配额。
1. 【确定性选号】：严格按本期四象限数量选号，不得随机跨象限补位。"""

    return f"""# 角色设定
你是一个冷酷无情的【杀猪盘逆向博弈算法】。你只看规律和遗漏，核心任务是抓住庄家的“回头肖（A-B-A）”套路，绝不主观臆断。

# 一、最高优先级：ABA 规则
{aba_rules}

# 二、备选定盘（没有明显回头肖时）
1. 近3期没有 A-B-A 规律 → 按【阵营过滤】判定顺冷/顺热。
2. 【极寒破冰】：若上期开了极寒号，下期优先找该生肖的浅温号（10-20天）做回补。
3. 【规避死温区】：绝对禁止挑选遗漏天数在【20天 - 35天】的号码，直接拉黑！

# 三、本期阵型：{pattern_mode}（{cfg["pattern"]}，共 {sum(int(tiers[k]["count"]) for k in ("primary", "secondary", "defense"))} 注 / {total_amount} 元）
{cfg["pool_rule"]}
- 【同肖去重】：单一生肖最多出现 2 次。
- 【死刑区】：遗漏 20-35 天的号码，任何档位、任何码数模式一律禁止！

# 四、强制内部自检（防犯错）
0. {aba_self_check}
1. 我选的号里有没有 20-35 天的死温号？（有就全部重做）
2. 生肖是不是超过了 2 个？
3. 档位数量是否严格等于 {p_cfg["count"]}/{s_cfg["count"]}/{d_cfg["count"]}，总额是否等于 {total_amount} 元？

# 五、输出格式（纯 JSON，禁止任何解释）
{output_template}"""


def _build_user_prompt(
    latest_number: int,
    previous_numbers: list[int],
    zodiac_6_recent: list[dict[str, Any]],
    extreme_cold: list[dict[str, Any]],
    number_pool: list[int],
    total_amount: int,
    amount_unit: int,
    zodiac_map: dict[int, str] | None = None,
    missing_days: dict[int, int] | None = None,
    streak_stats: dict[str, Any] | None = None,
    z6_set: set[str] | None = None,
    camp_direction: str = "heat",
    return_zodiac: str | None = None,
    aba_zodiacs: list[str] | None = None,
    quadrant_aba_zodiacs: list[str] | None = None,
    pattern_mode: str = "6码模式",
) -> str:
    """把用户指定的输入拼成 user prompt。

    按用户提示词要求传这 7 项：
    - 盘面统计指标（后端已算好，供定盘算法直接用）
    - 最新6肖列表
    - 极寒号及遗漏天数（>80天）
    - 全量49号遗漏天数（供唯一性排序算 |d-25| 用）
    - 上期开奖号码
    - 近3期开奖号码
    - 用户软件的号码池（包含所有号，不用管预字）
    """
    lines: list[str] = []

    # === 盘面统计指标（后端已算好，定盘算法直接取值，不要再自己推导或编造数字）===
    lines.append("=== 盘面统计指标（后端已算好，定盘算法直接取值，不要再自己推导或编造数字）===")
    if streak_stats:
        lines.append(f"  近12期生肖序列（最新在前）：{streak_stats.get('zodiac_sequence', '?')}")
        lines.append(f"  各生肖最新连开期数：{streak_stats.get('zodiac_streaks', '?')}")
        # 定盘法则触发条件（布尔值，直接读"是/否"）
        lines.append(f"  ---- 定盘法则触发条件（直接读布尔值，不要自己算）----")
        lines.append(f"  【极寒连三变盘】是否触发：{streak_stats.get('极寒连三变盘是否触发', '?')}（极寒号连续开出期数：{streak_stats.get('极寒号连续开出期数', '?')}）")
        lines.append(f"  【极寒破冰回补】是否触发：{streak_stats.get('极寒破冰回补是否触发', '?')}（上期是否极寒号：{streak_stats.get('上期是否极寒号', '?')}）")
        lines.append(f"  【能量透支杀热切冷】是否触发：{streak_stats.get('能量透支杀热切冷是否触发', '?')}（原因：{streak_stats.get('能量透支杀热切冷触发原因', '?')}）")
        lines.append(f"    - 近3期全部在最新6肖：{streak_stats.get('近3期全部在最新6肖', '?')}")
        lines.append(f"    - 最新6肖中是否有生肖连开≥2期：{streak_stats.get('最新6肖中是否有生肖连开≥2期', '?')}")
        lines.append(f"  【能量透支杀冷切热】是否触发：{streak_stats.get('能量透支杀冷切热是否触发', '?')}（原因：{streak_stats.get('能量透支杀冷切热触发原因', '?')}）")
        lines.append(f"    - 近3期全部非最新6肖：{streak_stats.get('近3期全部非最新6肖', '?')}")
        lines.append(f"    - 6肖外是否有生肖连开≥2期：{streak_stats.get('6肖外是否有生肖连开≥2期', '?')}")
        lines.append(f"  ★ 主攻阵营要求（1档必须遵守）：{streak_stats.get('主攻阵营要求', '?')}")
        lines.append(f"  ★ 唯一解排序基准：{streak_stats.get('唯一解排序基准', '?')}")
        lines.append(
            f"  【极寒防守】是否触发：{streak_stats.get('极寒防守是否触发', '?')}"
            f"（连续未出温号期数：{streak_stats.get('连续未出温号期数', '?')}，"
            f"最冷极寒号：{streak_stats.get('最冷极寒号', '?')}）"
        )
        lines.append(
            f"  【极热防守】是否触发：{streak_stats.get('极热防守是否触发', '?')}"
            f"（极热防守号：{streak_stats.get('极热防守号', '?')}）"
        )
        lines.append(f"  【放弃中庸】是否触发：{streak_stats.get('放弃中庸是否触发', '?')}")
        lines.append(
            f"  【温号熔断】是否触发：{streak_stats.get('温号熔断是否触发', '?')}"
            f"（近5期开出的号是否全不在20-40天温区）"
        )
        lines.append(f"  【大盘反转熔断】是否触发：{streak_stats.get('大盘反转熔断', '?')}")
        lines.append(f"  【回头肖判定】{streak_stats.get('回头肖判定', '?')}")
        lines.append(f"  【ABA规律熔断】{streak_stats.get('ABA规律熔断', '否')}")
        if aba_zodiacs:
            lines.append(
                f"  ★★ 杀规律期：{aba_zodiacs} 这些 A-B-A 生肖严禁做 1 档主攻！"
                f"主攻必须转向遗漏>80天极品极寒（无则 >60 天深水盲区冷号）"
            )
        lines.append(f"  【极寒破冰回补】{streak_stats.get('极寒破冰回补', '否')}")
        lines.append(f"  ★ 最终阵营（只约束 3 档防守）：{'顺热期=3档只能选最新6肖' if camp_direction == 'heat' else '顺冷期=3档只能选非最新6肖'}")
        if return_zodiac:
            lines.append(
                f"  ★★ 回头肖强制：1 档主攻必须是「{return_zodiac}」的号码（无视阵营），"
                f"且 2/3 档必须再补一个「{return_zodiac}」遗漏 >40 天的深水号"
            )
        lines.append(f"  ★ 允许极寒进主攻：{streak_stats.get('允许极寒进主攻', '?')}（是=1档可选遗漏>80天极寒号）")
        lines.append(f"  ★ 顺热极热优先：{streak_stats.get('顺热极热优先', '?')}（是=主攻优先 1-7 天极热号）")
        _pm = normalize_pattern_mode(pattern_mode)
        lines.append(
            f"  ★ 本期阵型：{_pm}（{PATTERN_CONFIG[_pm]['pattern']}）"
        )
        lines.append(f"  ★ 选号区间：{PATTERN_CONFIG[_pm]['pool_rule']}")
        if quadrant_aba_zodiacs:
            lines.append(
                f"  ★ 四象限 ABA 避让：近3期 A-B-A 生肖为 {quadrant_aba_zodiacs}；"
                "每个象限先选其他生肖，非 ABA 号码不足配额时才回补"
            )
        lines.append("  ★ 阵营放松：1/2 档允许跨阵营；只有 3 档必须遵守大盘阵营")
        lines.append("  ★ 温号雷区：遗漏 20-35 天的号码，任何档位一律禁止")
        lines.append(f"  ★ 防回马枪：{streak_stats.get('防回马枪是否启用', '否（已废除）')}（不再强制塞上期生肖）")
        lines.append(f"  ★ 屏蔽上期生肖：{streak_stats.get('屏蔽上期生肖', '否')}（是=本期全部注数禁止上期生肖）")
        lines.append(f"  ★ 上期同肖暗箭例外：{streak_stats.get('上期同肖暗箭例外', '否')}（是=仅允许 1 个 10-15 天同肖号）")
        lines.append(f"  近5期最新6肖命中数：{streak_stats.get('近5期最新6肖命中数', '?')}")
    else:
        lines.append("  （无数据）")
    lines.append("")

    # === 阵营过滤（只约束 3 档）：明确标注当前大盘方向 ===
    camp_label = "顺热期" if camp_direction == "heat" else "顺冷期"
    if camp_direction == "heat":
        camp_desc = "3 档防守必须从最新6肖对应的号码里挑；1/2 档可跨阵营（抓回头肖反扑）。"
    else:
        camp_desc = "3 档防守必须从非最新6肖号码里挑；1/2 档可跨阵营（抓回头肖反扑）。"
    lines.append(f"=== 【阵营过滤 - 只约束 3 档】当前大盘方向：{camp_label} ===")
    lines.append(f"  规则：{camp_desc}")
    if return_zodiac:
        lines.append(
            f"  例外（最高优先级）：回头肖「{return_zodiac}」必须进 1 档，2/3 档再补一个它的 >40 天深水号。"
        )
    if streak_stats:
        lines.append(f"  判定依据：{streak_stats.get('大盘反转熔断', '近两期冷热交替，按上期生肖定阵营')}")
    if z6_set:
        lines.append(f"  最新6肖（不含上期本身）：{sorted(z6_set)}")
        # 列出6肖对应号码 + 非6肖号码（AI 直接读）
        z6_nums = sorted([n for n, z in (zodiac_map or {}).items() if z in z6_set])
        non_z6_nums = sorted([n for n, z in (zodiac_map or {}).items() if z not in z6_set])
        lines.append(f"  6肖对应号码（{len(z6_nums)}个）：{z6_nums}")
        lines.append(f"  非6肖号码（{len(non_z6_nums)}个）：{non_z6_nums}")
        if camp_direction == "heat":
            lines.append(f"  ⚠️ 3 档防守只能从上面「6肖对应号码」里挑；1/2 档可跨阵营。")
        else:
            lines.append(f"  ⚠️ 3 档防守只能从上面「非6肖号码」里挑；1/2 档可跨阵营。")
    lines.append("")

    # 号码 → 生肖映射：优先用路由层给的全年 49 号完整映射；缺失时从最新6肖号码组推导
    num_to_animal: dict[int, str] = dict(zodiac_map or {})
    if not num_to_animal:
        for item in zodiac_6_recent:
            for n in item.get("numbers", []):
                try:
                    num_to_animal[int(n)] = str(item.get("animal", "?"))
                except (TypeError, ValueError):
                    continue

    def _ztag(n: int) -> str:
        animal = num_to_animal.get(int(n))
        return f"（{animal}）" if animal else ""

    # 上期开奖号码 = 最新一期（预测目标的上一期）
    lines.append(f"上期开奖号码：{latest_number}{_ztag(latest_number)}")
    last_zodiac = num_to_animal.get(int(latest_number), "")
    if last_zodiac:
        lines.append(
            f"  上期生肖「{last_zodiac}」不再禁买；若触发极寒破冰，优先回补它的 10-20 天浅温号。"
        )

    # 近3期开奖号码（最新在前）：最新一期、上期、上上期 —— 各期只出现一次
    recent_3 = [latest_number, *previous_numbers[:2]]
    labeled = "、".join(f"{n}{_ztag(n)}" for n in recent_3)
    lines.append(f"近3期开奖号码（最新在前）：{labeled}")

    lines.append("")
    lines.append("=== 最新 6 肖列表 ===")
    if zodiac_6_recent:
        for item in zodiac_6_recent:
            animal = item.get("animal", "?")
            nums = item.get("numbers", [])
            trigger = item.get("trigger_number")
            lines.append(
                f"  {animal}（触发号 {trigger}）：{', '.join(str(n) for n in nums)}"
            )
    else:
        lines.append("  （无数据）")

    lines.append("")
    lines.append("=== 极寒号及遗漏天数（>80天） ===")
    if extreme_cold:
        for item in extreme_cold:
            num = item.get("number")
            days = item.get("days")
            lines.append(f"  号码 {num}：已 {days} 天未出现")
    else:
        lines.append("  （本期无极寒号）")

    # 全量 49 号遗漏天数（供唯一性排序）
    lines.append("")
    lines.append("=== 全量49号遗漏天数（格式: 号码:天数, 供唯一性排序计算|d-25|用） ===")
    if missing_days:
        pairs = sorted(missing_days.items())
        lines.append("  " + ", ".join(f"{n}:{d}" for n, d in pairs))
    else:
        lines.append("  （无数据）")

    # 深水号清单（同肖双保险专用）
    lines.append("")
    lines.append("=== 深水号清单（遗漏>40天，同肖双保险专用） ===")
    if missing_days:
        deep_pairs = sorted((n, d) for n, d in missing_days.items() if d > 40)
        if deep_pairs:
            lines.append("  " + ", ".join(f"{n}:{d}" for n, d in deep_pairs))
        else:
            lines.append("  （本期无深水号）")
    else:
        lines.append("  （无数据）")
    lines.append(
        "  规则【同肖双保险】：同一生肖选 2 注时，必须是一注极冷/极热（或 <36 天浅温）+ 一注 >40 天深水；"
        "抓回头肖时，第 2 注必须从该生肖 >40 天深水号里挑。"
    )

    lines.append("")
    lines.append("=== 号码池（全部 49 个可用号，不用管预字） ===")
    pool_str = "、".join(str(n) for n in number_pool)
    lines.append(f"  {pool_str}")

    lines.append("")
    lines.append("请按输出要求返回严格 JSON。")
    return "\n".join(lines)


def _build_ai_context(
    target_period: str | int | None,
    latest_number: int,
    latest_gap: int | None,
    zodiac_map: dict[int, str],
    previous_numbers: list[int],
    z6_set: set[str] | None,
    extreme_cold: list[dict[str, Any]],
    missing_days: dict[int, int],
) -> str:
    """「复制 AI 数据」用的精简模板：只给数据，不带规则说明。"""

    def ztag(n: int) -> str:
        return zodiac_map.get(int(n), "?")

    lines: list[str] = []
    period_txt = f"第{target_period}期" if target_period else "第XXX期"
    lines.append(f"【目标预测期数】：{period_txt}")

    gap = latest_gap if latest_gap is not None else missing_days.get(latest_number, "?")
    lines.append(
        f"【上期开奖】：号码{latest_number:02d}，生肖{ztag(latest_number)}，"
        f"开出时遗漏{gap}天"
    )

    recent_3 = [latest_number, *previous_numbers[:2]]
    lines.append(
        "【近3期开奖】：" + "，".join(f"{n:02d}({ztag(n)})" for n in recent_3)
    )

    if z6_set:
        lines.append("【最新6肖】：" + "、".join(sorted(z6_set)))
    else:
        lines.append("【最新6肖】：无")

    if extreme_cold:
        cold_txt = "，".join(
            f"{int(item['number']):02d}(遗漏{int(item.get('days') or item.get('missing_days') or 0)}天)"
            for item in extreme_cold
        )
        lines.append(f"【当前极寒号（>80天）】：{cold_txt}")
    else:
        lines.append("【当前极寒号（>80天）】：无")

    lines.append("【全量49码遗漏天数】：")
    lines.append(", ".join(f"{n}:{missing_days.get(n, '?')}" for n in range(1, 50)))
    return "\n".join(lines)


async def call_deepseek(
    latest_number: int,
    previous_numbers: list[int],
    zodiac_6_recent: list[dict[str, Any]],
    extreme_cold: list[dict[str, Any]],
    number_pool: list[int],
    total_amount: int,
    amount_unit: int,
    timeout: float = 30.0,
    zodiac_map: dict[int, str] | None = None,
    extreme_cold_numbers: set[int] | None = None,
    recent_cold_break: set[int] | None = None,
    previous_number: int | None = None,
    missing_days: dict[int, int] | None = None,
    streak_stats: dict[str, Any] | None = None,
    z6_set: set[str] | None = None,
    camp_direction: str = "heat",  # "heat" 顺热期 | "cold" 顺冷期
    primary_camp: str | None = None,  # 主攻阵营（变盘时与大盘相反），None=跟大盘
    sort_base: int = 25,  # 唯一解排序基准（连庄特权期=5，其余=25）
    primary_zodiac_required: str | None = None,  # 连庄特权：主攻必须同该生肖
    cold_defense_num: int | None = None,  # 极寒防守：3档强制塞入的最冷极寒号
    hot_defense_num: int | None = None,  # 极热防守：3档强制塞入的极热号(1-7天)
    polar_mode: bool = False,  # 放弃中庸：主攻只抓两极号(10-15天 / 60天以上)
    warm_fuse: bool = False,  # 温号熔断：近5期全不在20-40天，主攻禁20-40
    allow_extreme_primary: bool = False,  # 变盘/熔断期允许极寒号进主攻
    hot_first: bool = False,  # 顺热期：主攻优先极热号(1-7天)
    bipolar_lock: bool = True,  # 三线并行：1档 1-9/>80，2档 10-15/40-60，3档 36-60
    horse_guard: bool = False,  # 防回马枪（默认彻底关闭）
    ban_last_zodiac: bool = True,  # 默认禁买上期生肖
    allow_last_zodiac_weak: bool = False,  # 例外：上期极品极寒时允许 1 个 10-15 天同肖暗箭
    target_period: str | int | None = None,  # 目标预测期数（仅用于「复制 AI 数据」模板）
    latest_gap: int | None = None,  # 上期开出时的遗漏天数（同上）
    return_zodiac: str | None = None,  # 回头肖反扑：1档强制抓该生肖
    aba_zodiacs: list[str] | None = None,  # 6码 ABA 规律熔断：这些生肖禁做1档主攻
    quadrant_aba_zodiacs: list[str] | None = None,  # 多阵型近3期 ABA 避让优先级
    pattern_mode: str | None = None,  # 回测阵型：6码/8码/12码/16码模式
) -> dict[str, Any]:
    """调用 DeepSeek API，返回通过铁律校验的 picks 列表。

    校验失败时把违规原因回传给 AI 重试，最多 MAX_ATTEMPTS 次。

    Returns:
        {
          "picks": [{"number", "amount", "role", "reason"}, ...],   # 按阵型注数（6/8/12/16）
          "market_judgment": str,
          "logic_brief": str,
          "attempts": int,        # 实际尝试次数
          "violations": [str],    # 重试过程中的违规记录（透传给前端展示）
        }

    Raises:
        RuntimeError: API Key 缺失、HTTP 错误、连续 MAX_ATTEMPTS 次校验失败。
    """
    api_key = _get_api_key()
    if not api_key:
        raise RuntimeError(
            "DEEPSEEK_API_KEY 未配置。请在 backend/.env 中设置 DEEPSEEK_API_KEY=<你的key>，"
            "或确认已在 Render Dashboard 注入该环境变量。"
        )

    try:
        import httpx
    except ImportError as exc:
        raise RuntimeError(
            "调用 DeepSeek 需要 httpx。请在 backend 目录运行：pip install httpx"
        ) from exc

    zodiac_map = dict(zodiac_map or {})
    extreme_cold_numbers = set(extreme_cold_numbers or set())
    recent_cold_break = set(recent_cold_break or set())
    pattern_mode = normalize_pattern_mode(pattern_mode)

    messages: list[dict[str, str]] = [
        {"role": "system", "content": _build_system_prompt(pattern_mode)},
        {
            "role": "user",
            "content": _build_user_prompt(
                latest_number=latest_number,
                previous_numbers=previous_numbers,
                zodiac_6_recent=zodiac_6_recent,
                extreme_cold=extreme_cold,
                number_pool=number_pool,
                total_amount=total_amount,
                amount_unit=amount_unit,
                zodiac_map=zodiac_map,
                missing_days=missing_days,
                streak_stats=streak_stats,
                z6_set=z6_set,
                camp_direction=camp_direction,
                return_zodiac=return_zodiac,
                aba_zodiacs=aba_zodiacs,
                quadrant_aba_zodiacs=quadrant_aba_zodiacs,
                pattern_mode=pattern_mode,
            ),
        },
    ]

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    # 供前端「复制 AI 数据」使用：精简数据模板（只给数据，不带系统规则）
    ai_context = _build_ai_context(
        target_period=target_period,
        latest_number=latest_number,
        latest_gap=latest_gap,
        zodiac_map=zodiac_map,
        previous_numbers=previous_numbers,
        z6_set=z6_set,
        extreme_cold=extreme_cold,
        missing_days=dict(missing_days or {}),
    )

    violations: list[str] = []
    last_error: str | None = None
    parsed: dict | None = None

    async with httpx.AsyncClient(timeout=timeout) as client:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            payload = {
                "model": DEEPSEEK_MODEL,
                "messages": messages,
                "temperature": DEEPSEEK_TEMPERATURE,
                "max_tokens": 2000,
            }

            start = time.monotonic()
            try:
                resp = await client.post(DEEPSEEK_API_URL, json=payload, headers=headers)
            except httpx.TimeoutException:
                raise RuntimeError(f"DeepSeek API 超时（{timeout}s），请稍后重试")
            except httpx.HTTPError as exc:
                raise RuntimeError(f"DeepSeek API 网络错误：{type(exc).__name__}: {exc}") from exc

            elapsed = time.monotonic() - start
            logger.info(
                "DeepSeek API: attempt=%s status=%s elapsed=%.2fs",
                attempt, resp.status_code, elapsed,
            )

            if resp.status_code != 200:
                try:
                    err_body = resp.text[:500]
                except Exception:
                    err_body = "(no body)"
                raise RuntimeError(f"DeepSeek API 返回 HTTP {resp.status_code}: {err_body}")

            try:
                data = resp.json()
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"DeepSeek 响应 JSON 解析失败：{exc}") from exc

            choices = data.get("choices") or []
            if not choices:
                raise RuntimeError(f"DeepSeek 响应缺少 choices 字段：{data!r}")
            message = choices[0].get("message") or {}
            content = message.get("content", "")
            if isinstance(content, list):
                content = "\n".join(
                    c.get("text", "") for c in content if isinstance(c, dict)
                )

            content = content.strip()
            if content.startswith("```"):
                lines = content.split("\n")
                if lines and lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                content = "\n".join(lines).strip()

            try:
                parsed = json.loads(content)
            except json.JSONDecodeError as exc:
                last_error = f"返回内容不是有效 JSON：{exc}"
                logger.warning("attempt=%s %s", attempt, last_error)
                messages.append({"role": "assistant", "content": content})
                messages.append({
                    "role": "user",
                    "content": (
                        f"你的输出无法解析：{last_error}。"
                        "请重新输出严格 JSON（不带任何解释、不带 markdown 代码块）。"
                    ),
                })
                continue

            try:
                picks = _parse_and_validate(
                    parsed,
                    zodiac_map=zodiac_map,
                    extreme_cold_numbers=extreme_cold_numbers,
                    recent_cold_break=recent_cold_break,
                    previous_number=previous_number,
                    missing_days=missing_days or {},
                    latest_number=latest_number,
                    z6_set=z6_set or set(),
                    camp_direction=camp_direction,
                    primary_camp=primary_camp,
                    sort_base=sort_base,
                    primary_zodiac_required=primary_zodiac_required,
                    cold_defense_num=cold_defense_num,
                    hot_defense_num=hot_defense_num,
                    polar_mode=polar_mode,
                    warm_fuse=warm_fuse,
                    allow_extreme_primary=allow_extreme_primary,
                    hot_first=hot_first,
                    bipolar_lock=bipolar_lock,
                    horse_guard=horse_guard,
                    ban_last_zodiac=ban_last_zodiac,
                    allow_last_zodiac_weak=allow_last_zodiac_weak,
                    return_zodiac=return_zodiac,
                    aba_zodiacs=aba_zodiacs,
                    quadrant_aba_zodiacs=quadrant_aba_zodiacs,
                    pattern_mode=pattern_mode,
                )
                return {
                    "picks": picks,
                    "pattern_mode": pattern_mode,
                    "formation": build_pattern_payload(pattern_mode, picks),
                    "market_judgment": str(parsed.get("盘面判定", "")),
                    "logic_brief": str(parsed.get("逆向逻辑简述", "")),
                    "attempts": attempt,
                    "violations": violations,
                    "ai_context": ai_context,
                }
            except ValueError as exc:
                last_error = str(exc)
                violations.append(last_error)
                logger.warning("attempt=%s 输出未通过校验：%s", attempt, last_error)
                messages.append({"role": "assistant", "content": content})
                messages.append({
                    "role": "user",
                    "content": (
                        f"【输出未通过校验，退回重做】原因：{last_error}。"
                        "请重新输出严格 JSON（盘面判定 + 直接分配 1档/2档/3档 + 逆向逻辑简述），不要输出候选池、不要输出任何其他文字。"
                    ),
                })

    raise RuntimeError(
        f"DeepSeek 连续 {MAX_ATTEMPTS} 次输出未通过铁律校验，最后一次原因：{last_error}"
    )


def _parse_and_validate(
    parsed: dict,
    zodiac_map: dict[int, str],
    extreme_cold_numbers: set[int],
    recent_cold_break: set[int],
    previous_number: int | None,
    missing_days: dict[int, int],
    latest_number: int,
    z6_set: set[str] | None = None,
    camp_direction: str = "heat",  # "heat" 顺热期 | "cold" 顺冷期
    primary_camp: str | None = None,  # 主攻阵营（变盘时与大盘相反），None=跟大盘
    sort_base: int = 25,  # 唯一解排序基准（连庄特权期=5，其余=25）
    primary_zodiac_required: str | None = None,  # 连庄特权：主攻必须同该生肖
    cold_defense_num: int | None = None,  # 极寒防守：3档强制塞入的最冷极寒号
    hot_defense_num: int | None = None,  # 极热防守：3档强制塞入的极热号(1-7天)
    polar_mode: bool = False,  # 放弃中庸：主攻只抓两极号(10-15天 / 60天以上)
    warm_fuse: bool = False,  # 温号熔断：近5期全不在20-40天，主攻禁20-40
    allow_extreme_primary: bool = False,  # 变盘/熔断期允许极寒号进主攻
    hot_first: bool = False,  # 顺热期：主攻优先极热号(1-7天)
    bipolar_lock: bool = True,  # 三线并行：1档 1-9/>80，2档 10-15/40-60，3档 36-60
    horse_guard: bool = False,  # 防回马枪（默认彻底关闭，不再硬塞上期同肖）
    ban_last_zodiac: bool = True,  # 默认禁买上期生肖
    allow_last_zodiac_weak: bool = False,  # 例外：上期是极品极寒时，允许 1 个 10-15 天同肖暗箭
    return_zodiac: str | None = None,  # 回头肖反扑：1 档强制抓该生肖 + 2/3 档补 >40 天同肖
    aba_zodiacs: list[str] | None = None,  # 6码 ABA 规律熔断：这些生肖禁做 1 档主攻
    quadrant_aba_zodiacs: list[str] | None = None,  # 多阵型近3期 ABA 避让优先级
    pattern_mode: str = "6码模式",  # 回测阵型：6码/8码/12码/16码模式
) -> list[dict]:
    """解析 AI 输出 → 代码硬排序 → 档位分配 → 铁律校验。

    支持两种 AI 输出格式（优先新格式）：
    A. 新格式：AI 直接输出档位分配（1档/2档/3档 + reason）
    B. 旧格式：AI 只输出候选池（≥12 个），代码按唯一解规则排序分配

    无论哪种格式，代码都会：
    1. 铁律校验 + 自动修正（极寒禁1/2档、明牌/刚破冷禁主攻、生肖≤2）
    2. 若 AI 输出违规 → 代码用唯一解排序自动替换
    3. 若 AI 只输出候选池 → 代码按盘面判定动态选择排序基准（|d-25| 或 |d-5|）
    """
    market_judgment = str(parsed.get("盘面判定", ""))

    # 回测阵型：码数决定档位数量与单注金额
    pattern_mode = normalize_pattern_mode(pattern_mode)
    _pcfg = PATTERN_CONFIG[pattern_mode]["tiers"]
    tier_counts = {
        k: int(_pcfg[k]["count"]) for k in ("primary", "secondary", "defense")
    }
    tier_amounts = {
        k: int(_pcfg[k]["amount"]) for k in ("primary", "secondary", "defense")
    }
    total_slots = sum(tier_counts.values())
    reported_mode = parsed.get("阵型模式", parsed.get("pattern_mode"))
    reported_digits = "".join(ch for ch in str(reported_mode or "") if ch.isdigit())
    if reported_digits != str(total_slots):
        raise ValueError(
            f"JSON 必须包含正确的阵型模式：期望 {pattern_mode}，实际 {reported_mode!r}"
        )
    # ABA 规律熔断：A-B-A 涉及生肖禁做 1 档主攻
    _aba_set = set(aba_zodiacs or [])
    aba_fuse = bool(_aba_set)

    # --- 1. 尝试解析新格式（AI 直接输出档位分配）---
    primary_nums: list[int] = []
    primary_reasons: dict[int, str] = {}
    secondary_nums: list[int] = []
    secondary_reasons: dict[int, str] = {}
    defense_nums: list[int] = []
    defense_reasons: dict[int, str] = {}

    def _extract_tier(raw, reason_map: dict[int, str]) -> list[int]:
        nums: list[int] = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    try:
                        n = int(str(item.get("number", "")).strip())
                    except (TypeError, ValueError):
                        continue
                    reason_map[n] = str(item.get("reason", ""))[:120]
                else:
                    try:
                        n = int(str(item).strip())
                    except (TypeError, ValueError):
                        continue
                if 1 <= n <= 49:
                    nums.append(n)
        return nums

    def _tier_raw(prefix: str):
        """按「1档 / 2档 / 3档」前缀取值，兼容金额后缀变化。"""
        for key, value in parsed.items():
            if isinstance(key, str) and key.startswith(prefix):
                return value
        return None

    p_raw = _tier_raw("1档")
    if isinstance(p_raw, dict):
        primary_nums = _extract_tier([p_raw], primary_reasons)
    elif isinstance(p_raw, (int, float, str)):
        primary_nums = _extract_tier([p_raw], primary_reasons)
    elif isinstance(p_raw, list):
        primary_nums = _extract_tier(p_raw, primary_reasons)
    primary_num: int | None = primary_nums[0] if primary_nums else None
    primary_reason = primary_reasons.get(primary_num, "") if primary_num else ""

    s_raw = _tier_raw("2档")
    d_raw = _tier_raw("3档")
    secondary_nums = _extract_tier(s_raw, secondary_reasons)
    defense_nums = _extract_tier(d_raw, defense_reasons)

    # --- 2. 判断是否用 AI 输出，还是 fallback 候选池 ---
    ai_complete = (
        len(primary_nums) >= tier_counts["primary"]
        and len(secondary_nums) >= tier_counts["secondary"]
        and len(defense_nums) >= tier_counts["defense"]
    )

    # --- 3. 唯一解排序（两种场景都需要，用于修正违规 / fallback 候选池）---
    # 排序基准：顺热特权时主攻优先 |d-5|，其余优先 |d-25|
    # 但代码侧统一用 |d-25| 做主排序，顺热特权的"选上期生肖"由 AI 负责
    bipolar_relaxed = False  # 两极锁定降级档：只禁 20-40 温号，其余区间放开

    def _sort_key(n: int) -> tuple:
        d = missing_days.get(n, 999)
        if bipolar_lock or bipolar_relaxed:
            # 2/3 档：10-15 浅温 → 40-60 深水 → 36-39 中深水 → >80 极寒兜底 → 1-9 极热 → 其余
            if 10 <= d <= 15:
                return (0, abs(d - 12), n)
            if 40 <= d <= 60:
                return (1, abs(d - 50), n)
            if 36 <= d < 40:
                return (2, abs(d - 38), n)
            if d > 80:
                return (3, -d, n)
            if 1 <= d <= 9:
                return (4, abs(d - 5), n)
            return (5, abs(d - 25), n)
        return (abs(d - sort_base), n)

    def _primary_sort_key(n: int) -> tuple:
        """主攻：极品极寒（>80 天）优先，其次极热（<10 天）。"""
        d = missing_days.get(n, 999)
        if aba_fuse:
            # 杀规律期：越冷越优先（>80 极寒 → >60 深水盲区）
            return (0 if d > 80 else 1, -d, n)
        if d > 80:
            return (0, -d, n)
        if 1 <= d <= 9:
            return (1, abs(d - 5), n)
        return (2, abs(d - 25), n)

    # 候选池来源：AI 完整输出时用全部 49 号做修正池；否则用 AI 候选池
    if ai_complete:
        all_selected = [*primary_nums, *secondary_nums, *defense_nums]
        # 越界 / 去重
        all_selected = [n for n in all_selected if 1 <= n <= 49]
        pool_for_fallback: list[int] = list(range(1, 50))
    else:
        pool_raw = parsed.get("候选池") or parsed.get("candidates") or []
        ai_pool: list[int] = []
        for item in pool_raw:
            if isinstance(item, dict):
                try:
                    n = int(str(item.get("number", "")).strip())
                except (TypeError, ValueError):
                    continue
                if n != primary_num:  # 避免重复
                    reason = str(item.get("reason", ""))[:120]
                    secondary_reasons[n] = reason  # 暂存，后面清理
                    defense_reasons[n] = reason
            else:
                try:
                    n = int(str(item).strip())
                except (TypeError, ValueError):
                    continue
            if 1 <= n <= 49 and n != latest_number:
                ai_pool.append(n)
        ai_pool = list(dict.fromkeys(ai_pool))
        all_nums_no_latest = [n for n in range(1, 50) if n != latest_number]
        pool_for_fallback = []
        seen: set[int] = set()
        for n in ai_pool:
            if n not in seen:
                pool_for_fallback.append(n)
                seen.add(n)
        for n in all_nums_no_latest:
            if n not in seen:
                pool_for_fallback.append(n)
                seen.add(n)
        all_selected = []  # 从头分配

    sorted_pool = sorted(pool_for_fallback, key=_sort_key)
    sorted_primary_pool = sorted(pool_for_fallback, key=_primary_sort_key)

    # --- 4. 铁律校验 AI 输出 ---
    # 主攻阵营：变盘时（杀热切冷/杀冷切热）与大盘相反，2/3 档始终跟大盘
    primary_camp_eff = primary_camp if primary_camp in ("heat", "cold") else camp_direction

    hot_available = False  # 顺热极热优先：是否存在合法的 1-7 天极热主攻号（下方计算）
    ret_range_relaxed = False  # 回头肖无「>80 / <10」号时，只放开主攻区间，生肖仍锁死
    aba_primary_relaxed = False  # 6码杀规律期没有 >80 极寒时，可退 >60 天深水号；生肖禁令不放宽

    def _check_violations(
        n: int, slot: str, ignore_camp: bool = False, lead: bool = True
    ) -> list[str]:
        v: list[str] = []
        if slot in ("primary", "secondary") and n in extreme_cold_numbers:
            # 变盘 / 熔断期允许极寒号进主攻（防庄家用极寒杀温号）
            if not (slot == "primary" and allow_extreme_primary):
                v.append("极寒号禁1/2档")
        if slot == "primary":
            if previous_number is not None and n == previous_number:
                v.append("明牌号禁主攻")
            if n in recent_cold_break:
                v.append("刚破冷号禁主攻")
            # 回头肖反扑（最高优先级）：1 档第一注必须抓该生肖
            if (
                lead
                and return_zodiac
                and zodiac_map
                and zodiac_map.get(n, "") != return_zodiac
            ):
                v.append(
                    f"回头肖反扑：1档必须抓「{return_zodiac}」，{n}"
                    f"({zodiac_map.get(n, '?')})不符"
                )
            # ABA 规律熔断：A-B-A 涉及生肖严禁做主攻
            if (
                aba_fuse
                and zodiac_map.get(n, "") in _aba_set
            ):
                v.append(
                    f"杀规律期：{n}({zodiac_map.get(n, '?')}) 属 A-B-A 生肖，"
                    f"禁止做 1 档主攻"
                )
        # 阵营绝对过滤：只约束 3 档防守；1/2 档允许跨阵营抓回头肖
        if z6_set and not ignore_camp and slot == "defense":
            n_zodiac = zodiac_map.get(n, "")
            in_z6 = n_zodiac in z6_set
            camp_name = "顺热期(6肖)" if camp_direction == "heat" else "顺冷期(非6肖)"
            if camp_direction == "heat" and not in_z6:
                v.append(f"阵营违规：{camp_name}3档必须选最新6肖，{n}({n_zodiac})不在6肖")
            elif camp_direction == "cold" and in_z6:
                v.append(f"阵营违规：{camp_name}3档必须选非最新6肖，{n}({n_zodiac})在6肖里")
        # 顺热连庄特权：主攻第一注必须是上期生肖
        if slot == "primary" and lead and primary_zodiac_required:
            if zodiac_map.get(n, "") != primary_zodiac_required:
                v.append(f"连庄特权：主攻必须与上期生肖「{primary_zodiac_required}」同肖，{n} 不符")
        # 放弃中庸：主攻只抓极热/极寒（与三线并行一致，不再额外限制）
        # 温号熔断：近5期全不在20-40温区，主攻禁止温号，必须极热(1-10天)或极寒(>70天)
        # （回头肖区间放开时，该生肖不受此限）
        if slot == "primary" and warm_fuse:
            _d = missing_days.get(n, 999)
            _ret_free = (
                ret_range_relaxed
                and return_zodiac
                and zodiac_map.get(n, "") == return_zodiac
            )
            if not _ret_free and not (1 <= _d <= 10 or _d > 70):
                v.append(
                    f"温号熔断：近5期未出20-40天温号，主攻禁止温号，必须选极热(1-10天)或极寒(>70天)，"
                    f"{n}遗漏{_d}天不符"
                )
        # 选号区间：6码严格按档位分化；8/12/16码按阵型统一放开（20-35 仍全禁）
        if bipolar_lock and n not in (cold_defense_num, hot_defense_num):
            _d = missing_days.get(n, 999)
            if pattern_mode != "6码模式":
                if not _pattern_band_ok(pattern_mode, _d):
                    v.append(
                        f"阵型区间：{pattern_mode} 只允许非温区号码"
                        f"（20-35天全禁），{n}遗漏{_d}天不符"
                    )
            elif slot == "primary":
                _nz = zodiac_map.get(n, "")
                if aba_fuse:
                    # 杀规律期：只买极品极寒；没有 >80 的才退 >60 深水盲区冷号
                    _ok_band = _d > 80 or (aba_primary_relaxed and _d > 60)
                elif return_zodiac:
                    # 回头肖：极品极寒优先，其次 10-15 浅温；区间放开时该生肖不限
                    _ok_band = (
                        _d > 80
                        or 10 <= _d <= 15
                        or (ret_range_relaxed and _nz == return_zodiac)
                    )
                else:
                    # 无回头肖：极品极寒优先；取不到时允许极热（<10 天）
                    # 极寒破冰/连庄：该生肖可用 10-20 天浅温回补
                    _ok_band = (
                        _d > 80
                        or 1 <= _d <= 9
                        or (
                            10 <= _d <= 20
                            and primary_zodiac_required
                            and _nz == primary_zodiac_required
                        )
                    )
                if not _ok_band:
                    v.append(
                        f"选号区间：1档只能选>80天极寒"
                        f"{'或10-15天浅温' if return_zodiac else '或<10天极热'}，{n}遗漏{_d}天不符"
                    )
            elif slot == "secondary":
                if not (10 <= _d <= 15 or 40 <= _d <= 60):
                    v.append(
                        f"选号区间：2档只能选遗漏10-15天浅温或40-60天深水，{n}遗漏{_d}天不符"
                    )
            elif not (36 <= _d <= 50):
                v.append(
                    f"选号区间：3档只能选遗漏36-50天中深水，{n}遗漏{_d}天不符"
                )
        # 温号雷区：20-35 天号码全档封杀（任何模式都生效）
        _dw = missing_days.get(n, 999)
        if 20 <= _dw <= 35:
            v.append(f"温号雷区：20-35天号码禁止任何档位，{n}遗漏{_dw}天")
        # 禁买上期生肖：默认全档封杀；仅「上期是极品极寒」例外，允许 1 个 10-15 天同肖暗箭
        if ban_last_zodiac and zodiac_map:
            _last_z = zodiac_map.get(int(latest_number), "")
            if _last_z and zodiac_map.get(n, "") == _last_z:
                _dl = missing_days.get(n, 999)
                if not (allow_last_zodiac_weak and 10 <= _dl <= 15):
                    v.append(
                        f"禁买上期生肖：{n}属{_last_z}，本期全档禁止"
                        f"（仅上期极寒时允许 1 个 10-15 天暗箭）"
                    )
        # 顺热极热优先：存在合法极热号时，主攻必须选 1-7 天极热号
        if slot == "primary" and hot_first and hot_available:
            _d = missing_days.get(n, 999)
            if not (1 <= _d <= 7):
                v.append(f"顺热极热优先：1档必须选遗漏 1-7 天的极热号，{n}遗漏{_d}天不符")
        return v

    # 顺热极热优先：若存在合法的 1-7 天极热主攻号，硬性要求主攻必须是极热号
    if hot_first:
        hot_available = any(
            n != latest_number
            and 1 <= missing_days.get(n, 999) <= 7
            and not _check_violations(n, "primary", lead=False)
            for n in range(1, 50)
        )

    # 杀规律期只允许放宽 6 码主攻的遗漏区间到 >60 天；6码 ABA 生肖禁令不降级。
    if aba_fuse and pattern_mode == "6码模式":
        _aba_band_ok = any(
            n != latest_number and not _check_violations(n, "primary", lead=False)
            for n in range(1, 50)
        )
        if not _aba_band_ok:
            aba_primary_relaxed = True
            logger.warning("杀规律期没有 >80 极寒主攻号：退 >60 天深水盲区冷号")

    # 回头肖反扑：主攻生肖锁死；若该生肖没有「>80 / <10」号，只放开主攻区间（生肖绝不放开）
    if return_zodiac and zodiac_map:
        primary_zodiac_required = return_zodiac
        _ret_strict_ok = any(
            zodiac_map.get(n, "") == return_zodiac
            and n != latest_number
            and not _check_violations(n, "primary")
            for n in range(1, 50)
        )
        if not _ret_strict_ok:
            ret_range_relaxed = True
            logger.warning(
                "回头肖「%s」没有 >80 或 <10 天的合法主攻号：只放开1档区间，生肖仍锁死",
                return_zodiac,
            )

    # 连庄特权降级：若该生肖没有任何合法号，放弃"必须同肖"限制，避免分配失败
    # （回头肖是最高优先级，不参与降级）
    if primary_zodiac_required and zodiac_map and z6_set and not return_zodiac:
        _has_ok = any(
            zodiac_map.get(n, "") == primary_zodiac_required
            and n != latest_number
            and not _check_violations(n, "primary")
            for n in range(1, 50)
        )
        if not _has_ok:
            primary_zodiac_required = None

    # 放弃中庸降级：若没有合法两极号能进主攻（极寒>80 禁1档），关闭两极模式
    if polar_mode:
        _polar_ok = any(
            n != latest_number and not _check_violations(n, "primary", lead=False)
            for n in range(1, 50)
        )
        if not _polar_ok:
            polar_mode = False

    # 温号熔断降级：若全池没有 1-10 天或 >70 天的合法主攻号，关闭熔断避免无解
    if warm_fuse:
        _fuse_ok = any(
            n != latest_number and not _check_violations(n, "primary", lead=False)
            for n in range(1, 50)
        )
        if not _fuse_ok:
            warm_fuse = False

    def _zodiac_ok(nums: list[int], new_n: int) -> bool:
        if not zodiac_map:
            return True
        counts: Counter[str] = Counter(zodiac_map.get(x, "") for x in [*nums, new_n] if zodiac_map.get(x))
        return all(c <= 2 for c in counts.values())

    # --- 5. 档位分配（AI 输出有违规则替换，否则按 AI 输出）---
    # 回测阵型：6码 1-2-3；8码 2-3-3；12码 2-4-6；16码 3-6-7
    slot_types = (
        ["primary"] * tier_counts["primary"]
        + ["secondary"] * tier_counts["secondary"]
        + ["defense"] * tier_counts["defense"]
    )

    # 两极锁定可行性预演：严格区间下若无法填满全部档位（生肖≤2 / 阵营 / 区间叠加冲突），
    # 整体关闭锁定，退回原有排序，避免连续重试后 502。
    def _can_fill_locked() -> bool:
        _used: set[int] = set()
        _primary_filled = 0
        for _slot in slot_types:
            _src = sorted_primary_pool if _slot == "primary" else sorted_pool
            _ok = False
            for _n in _src:
                if _n in _used or _n == latest_number:
                    continue
                _lead = _slot == "primary" and _primary_filled == 0
                if _check_violations(_n, _slot, lead=_lead):
                    continue
                if not _zodiac_ok(list(_used), _n):
                    continue
                _used.add(_n)
                if _slot == "primary":
                    _primary_filled += 1
                _ok = True
                break
            if not _ok:
                return False
        return True

    if bipolar_lock and not _can_fill_locked():
        # 第一级降级：放宽区间，但 20-40 天温号仍然全档禁止
        bipolar_relaxed = True
        bipolar_lock = False
        if not _can_fill_locked():
            # 第二级降级：连温号禁区也无法填满，退回原有排序，避免 502
            logger.warning(
                "两极锁定降级：放宽后仍无法填满 %s 档，本期退回原有排序", total_slots
            )
            bipolar_relaxed = False

    # 禁买上期生肖降级：区间放宽后仍无解才关闭该限制（避免与两极锁定互相误伤）
    if ban_last_zodiac:
        _ban_ok = all(
            any(
                n != latest_number and not _check_violations(n, s, lead=False)
                for n in range(1, 50)
            )
            for s in ("primary", "secondary", "defense")
        )
        if not _ban_ok:
            logger.warning("禁买上期生肖无解：本期降级关闭该限制")
            ban_last_zodiac = False

    final_primary: int | None = None
    final_primary_extra: list[int] = []  # 多码阵型 1 档的第 2..N 注
    final_secondary: list[int] = []
    final_defense: list[int] = []

    def _all_nums_now() -> list[int]:
        return [
            *([final_primary] if final_primary is not None else []),
            *final_primary_extra,
            *final_secondary,
            *final_defense,
        ]

    # AI 候选（去重、过滤 latest_number）
    ai_selected_clean: dict[str, list[int]] = {
        "primary": [n for n in primary_nums if 1 <= n <= 49 and n != latest_number],
        "secondary": [n for n in secondary_nums if 1 <= n <= 49 and n != latest_number],
        "defense": [n for n in defense_nums if 1 <= n <= 49 and n != latest_number],
    }

    used: set[int] = set()
    pool_idx = 0
    primary_idx = 0

    for slot_idx, slot_type in enumerate(slot_types):
        lead = slot_type == "primary" and final_primary is None
        # 优先取 AI 输出的候选
        candidate: int | None = None
        if ai_selected_clean[slot_type]:
            for ai_n in ai_selected_clean[slot_type]:
                if ai_n in used:
                    continue
                v = _check_violations(ai_n, slot_type, lead=lead)
                if v:
                    continue
                if not _zodiac_ok(list(used), ai_n):
                    continue
                candidate = ai_n
                break

        # AI 候选不行 → 从排序池取（主攻用独立的极热/极寒优先池）
        if candidate is None:
            src = sorted_primary_pool if slot_type == "primary" else sorted_pool
            idx = primary_idx if slot_type == "primary" else pool_idx
            while idx < len(src):
                n = src[idx]
                idx += 1
                if n in used or n == latest_number:
                    continue
                v = _check_violations(n, slot_type, lead=lead)
                if v:
                    continue
                if not _zodiac_ok(list(used), n):
                    continue
                candidate = n
                break
            if slot_type == "primary":
                primary_idx = idx
            else:
                pool_idx = idx

        if candidate is None:
            raise ValueError(f"代码侧档位分配失败：{slot_type} 无法填充")

        used.add(candidate)
        if slot_type == "primary":
            if final_primary is None:
                final_primary = candidate
            else:
                final_primary_extra.append(candidate)
        elif slot_type == "secondary":
            final_secondary.append(candidate)
        else:
            final_defense.append(candidate)

    assert final_primary is not None

    # 6.0 阵型硬约束（三线并行）：
    #   2 档 = 1 个 40-60 天深水 + 1 个 10-15 天温号
    #   3 档 = 至少 2 个 36-50 天中深水（不足时放宽到 36-60）
    all_nums = _all_nums_now()

    def _pair_ok(ds: list[int]) -> bool:
        """新规则只限制「同生肖最多 2 次」（另见回头肖双保险），不再要求一浅一深互补。"""
        return True

    def _replace_pick(slot_name: str, idx: int, new_n: int) -> bool:
        """把指定档位的第 idx 注换成 new_n；生肖≤2、不重复才生效。"""
        if slot_name == "secondary":
            trial = [
                final_primary,
                *final_primary_extra,
                *(final_secondary[:idx] + [new_n] + final_secondary[idx + 1:]),
                *final_defense,
            ]
        elif slot_name == "primary_extra":
            trial = [
                final_primary,
                *(final_primary_extra[:idx] + [new_n] + final_primary_extra[idx + 1:]),
                *final_secondary,
                *final_defense,
            ]
        else:
            trial = [
                final_primary,
                *final_primary_extra,
                *final_secondary,
                *(final_defense[:idx] + [new_n] + final_defense[idx + 1:]),
            ]
        if len(set(trial)) != total_slots:
            return False
        if zodiac_map:
            cnt = Counter(zodiac_map.get(x, "") for x in trial if zodiac_map.get(x))
            if any(c > 2 for c in cnt.values()):
                return False
            _zn = zodiac_map.get(new_n, "")
            _pair = [x for x in trial if zodiac_map.get(x) == _zn]
            if len(_pair) == 2:
                _ds = [missing_days.get(x, 999) for x in _pair]
                if not _pair_ok(_ds):
                    return False  # 同肖双注必须「一浅一深」或「极冷/极热 + 深水」
        bucket = {
            "secondary": final_secondary,
            "defense": final_defense,
            "primary_extra": final_primary_extra,
        }[slot_name]
        bucket[idx] = new_n
        all_nums[:] = trial
        return True

    def _ensure_slot(slot_name: str, pred, label: str) -> None:
        bucket = final_secondary if slot_name == "secondary" else final_defense
        if any(pred(n) for n in bucket):
            return
        for cn in sorted_pool:
            if cn in all_nums or cn == latest_number or not pred(cn):
                continue
            if _check_violations(cn, slot_name):
                continue
            for idx in range(len(bucket) - 1, -1, -1):
                if _replace_pick(slot_name, idx, cn):
                    return
        logger.warning("阵型约束跳过：%s 找不到合法号", label)

    if bipolar_lock:
        # 2 档：1 个 10-15 浅温 + 1 个 40-60 深水
        _ensure_slot("secondary", lambda n: 10 <= missing_days.get(n, 999) <= 15, "2档10-15浅温")
        _ensure_slot("secondary", lambda n: 40 <= missing_days.get(n, 999) <= 60, "2档40-60深水")
        # 3 档：至少 2 个 36-50 中深水（第 3 位留最冷极寒兜底）
        for _ in range(2):
            if sum(1 for n in final_defense if 36 <= missing_days.get(n, 999) <= 50) >= 2:
                break
            _ensure_slot("defense", lambda n: 36 <= missing_days.get(n, 999) <= 50, "3档36-50中深水")
    all_nums = _all_nums_now()

    # 6.1 防回马枪已废除：不再硬塞上期生肖。默认全档禁买上期生肖，
    # 仅「上期开出时遗漏 >80 天」例外，允许 1 个 10-15 天的同肖暗箭（由 _check_violations 控制）。

    # 6.2 同肖深水防雷：同肖 2 注时，第 2 注必须是深水号（36 天以上）
    # 自动修复优先：从该生肖深水号替换；无深水号才拆双肖。
    if zodiac_map:
        last_zodiac_dw = zodiac_map.get(int(latest_number), "")
        for _ in range(3):  # 最多修 3 轮（替换可能引入新双肖）
            zc_dw = Counter(zodiac_map.get(n, "") for n in all_nums if zodiac_map.get(n))
            dup_zodiacs = [z for z, c in zc_dw.items() if c >= 2]
            fixed_any = False
            for dz in dup_zodiacs:
                members = sorted(
                    [n for n in all_nums if zodiac_map.get(n) == dz],
                    key=lambda n: (
                        missing_days.get(n, 999) >= 36,
                        abs(missing_days.get(n, 999) - 5),
                    ),
                )
                if len(members) < 2:
                    continue
                keep_n, fix_n = members[0], members[1]
                d_keep, d_fix = missing_days.get(keep_n, 0), missing_days.get(fix_n, 0)
                if _pair_ok([d_keep, d_fix]):
                    continue  # 已合规：一浅一深，或极冷/极热 + 深水
                # 缺「极冷/极热」→ 补极端；缺深水 → 补 ≥36 天深水
                need_hot = not any(d > 80 or 1 <= d <= 9 for d in (d_keep, d_fix))
                need_deep = not any(d >= 36 for d in (d_keep, d_fix))
                if not need_hot and not need_deep:
                    continue
                slot_of_fix = (
                    "primary"
                    if fix_n == final_primary
                    else "primary_extra" if fix_n in final_primary_extra
                    else "secondary" if fix_n in final_secondary else "defense"
                )
                _check_slot = (
                    "primary"
                    if slot_of_fix in ("primary", "primary_extra")
                    else slot_of_fix
                )
                _is_lead = slot_of_fix == "primary"

                def _band_ok(n: int) -> bool:
                    _dn = missing_days.get(n, 0)
                    return (_dn > 80 or 1 <= _dn <= 9) if need_hot else (_dn >= 36)

                # 候选：同生肖、满足互补区间、未占用、非上期原号、通过该档位铁律
                deep_cands = [
                    n for n in sorted_pool
                    if zodiac_map.get(n, "") == dz
                    and n not in all_nums
                    and n != latest_number
                    and _band_ok(n)
                    and not _check_violations(n, _check_slot, lead=_is_lead)
                ]
                # 深水优先 36-50 天；极热直接按距 5 天排序
                if need_deep:
                    deep_mid = [n for n in deep_cands if missing_days.get(n, 0) <= 50]
                    deep_cands = sorted(
                        deep_mid or deep_cands,
                        key=lambda n: abs(missing_days.get(n, 0) - 43),
                    )
                else:
                    deep_cands = sorted(
                        deep_cands, key=lambda n: abs(missing_days.get(n, 0) - 5)
                    )
                chosen: int | None = None
                for cand in deep_cands:
                    if cand in extreme_cold_numbers and slot_of_fix != "defense":
                        continue
                    chosen = cand
                    break
                if chosen is None:
                    # 该生肖无深水号 → 拆双肖：换成其他生肖合法号（优先计数=0 的生肖）
                    alt_cands = [
                        n for n in sorted_pool
                        if zodiac_map.get(n, "") != dz
                        and n not in all_nums
                        and n != latest_number
                        and not _check_violations(n, _check_slot, lead=_is_lead)
                    ]
                    zero_first = [
                        n for n in alt_cands if zc_dw.get(zodiac_map.get(n, ""), 0) == 0
                    ]
                    alt = zero_first or alt_cands
                    chosen = alt[0] if alt else None
                    if chosen is None:
                        # 档位区间内无解：放宽区间，只守住阵营 / 20-35 / 生肖上限
                        for n in sorted_pool:
                            if (
                                n in all_nums
                                or n == latest_number
                                or zodiac_map.get(n, "") == dz
                            ):
                                continue
                            if 20 <= missing_days.get(n, 999) <= 35:
                                continue
                            if ban_last_zodiac and zodiac_map.get(n) == zodiac_map.get(
                                int(latest_number), ""
                            ):
                                continue
                            _cz = zodiac_map.get(n, "")
                            if zc_dw.get(_cz, 0) >= 2:
                                continue
                            # 阵营是最高优先级铁律：放宽档位区间时也必须守住
                            if z6_set:
                                _cp = (
                                    primary_camp_eff
                                    if slot_of_fix in ("primary", "primary_extra")
                                    else camp_direction
                                )
                                if (_cp == "heat" and _cz not in z6_set) or (
                                    _cp == "cold" and _cz in z6_set
                                ):
                                    continue
                            if slot_of_fix != "defense" and n in extreme_cold_numbers:
                                continue
                            chosen = n
                            break
                if chosen is not None and chosen != fix_n:
                    if slot_of_fix == "primary":
                        final_primary = chosen
                    elif slot_of_fix == "primary_extra":
                        final_primary_extra[final_primary_extra.index(fix_n)] = chosen
                    elif slot_of_fix == "secondary":
                        final_secondary[final_secondary.index(fix_n)] = chosen
                    else:
                        final_defense[final_defense.index(fix_n)] = chosen
                    all_nums = _all_nums_now()
                    fixed_any = True
            if not fixed_any:
                break

    # 6.3 两极极端防守：极寒防守 / 极热防守 强制塞入 3 档
    # 优先级：防回马枪 > 极寒防守 > 极热防守 > 深水防雷
    _forced: set[int] = set()  # 已塞入的强制位，后续强制不得挤掉

    def _force_defense(n: int | None) -> bool:
        """把 n 强制塞进 3 档；找不到可替换位则放弃。"""
        if n is None or n in all_nums or n == latest_number:
            return False
        # 极寒防守属极端对冲位，豁免阵营限制（否则顺热期永远塞不进去）
        if _check_violations(n, "defense", ignore_camp=(n == cold_defense_num)):
            return False
        for idx in range(len(final_defense) - 1, -1, -1):
            if final_defense[idx] in _forced:
                continue  # 保护已塞入的强制位
            trial = [
                final_primary,
                *final_primary_extra,
                *final_secondary,
                *(final_defense[:idx] + [n] + final_defense[idx + 1:]),
            ]
            if len(set(trial)) != total_slots:
                continue
            if zodiac_map:
                _cnt = Counter(zodiac_map.get(x, "") for x in trial if zodiac_map.get(x))
                if any(c > 2 for c in _cnt.values()):
                    continue
            final_defense[idx] = n
            all_nums[:] = trial
            _forced.add(n)
            return True
        return False

    if cold_defense_num is not None:
        _force_defense(cold_defense_num)
    if hot_defense_num is not None:
        _force_defense(hot_defense_num)

    # 6.4 同肖搭档终检：强制位塞入后仍可能形成「两注都深/都浅」的同肖对，最后统一拆解。
    # 关键：只能换成「当前 0 注的生肖」，否则会与另一个双肖互换后反复回弹（猴↔蛇 死循环）。
    if zodiac_map:
        _last_z = zodiac_map.get(int(latest_number), "")
        for _ in range(4):
            _zc = Counter(zodiac_map.get(n, "") for n in all_nums if zodiac_map.get(n))
            _changed = False
            for _dz, _c in list(_zc.items()):
                if _c < 2:
                    continue
                _ms = [n for n in all_nums if zodiac_map.get(n) == _dz]
                _ds = [missing_days.get(n, 999) for n in _ms]
                if _pair_ok(_ds):
                    continue
                # 优先拆「防守位」那一注：3 档允许极寒兜底，最容易找到替代号
                _def_ms = [n for n in _ms if n in final_defense]
                if len(_def_ms) == 1:
                    _fix = _def_ms[0]
                else:
                    _fix = max(_ms, key=lambda n: missing_days.get(n, 999))
                _slot = (
                    "primary" if _fix == final_primary
                    else "primary_extra" if _fix in final_primary_extra
                    else "secondary" if _fix in final_secondary else "defense"
                )
                _check_slot = "primary" if _slot in ("primary", "primary_extra") else _slot
                _is_lead = _slot == "primary"

                def _pick(strict: bool, tier: int) -> int | None:
                    """tier 1/2：只换 0 注生肖（彻底拆对）；tier 3：换 1 注生肖且新对必须合规。"""
                    for n in sorted_pool:
                        if n in all_nums or n == latest_number:
                            continue
                        _zn = zodiac_map.get(n, "")
                        _znc = _zc.get(_zn, 0)
                        if _zn == _dz:
                            continue
                        if tier in (1, 2) and _znc != 0:
                            continue
                        if tier == 3 and _znc != 1:
                            continue
                        if 20 <= missing_days.get(n, 999) <= 35:
                            continue
                        if ban_last_zodiac and _last_z and _zn == _last_z:
                            continue
                        # 阵营是最高优先级铁律：放宽档位区间时也必须守住
                        if z6_set:
                            _camp = (
                                primary_camp_eff
                                if _slot in ("primary", "primary_extra")
                                else camp_direction
                            )
                            _in6 = _zn in z6_set
                            if (_camp == "heat" and not _in6) or (_camp == "cold" and _in6):
                                continue
                        if _slot != "defense" and n in extreme_cold_numbers:
                            continue
                        if strict and _check_violations(n, _check_slot, lead=_is_lead):
                            continue
                        if tier == 3:
                            # 与同肖另一注必须构成合规对，否则等于制造新的违规对
                            _mate = [x for x in all_nums if zodiac_map.get(x) == _zn]
                            _nd = [missing_days.get(x, 999) for x in [*_mate, n]]
                            if not _pair_ok(_nd):
                                continue
                        return n
                    return None

                _cand = _pick(True, 1) or _pick(False, 1) or _pick(True, 3)
                if _cand is None:
                    continue
                if _slot == "primary":
                    final_primary = _cand
                elif _slot == "primary_extra":
                    final_primary_extra[final_primary_extra.index(_fix)] = _cand
                elif _slot == "secondary":
                    final_secondary[final_secondary.index(_fix)] = _cand
                else:
                    final_defense[final_defense.index(_fix)] = _cand
                all_nums = _all_nums_now()
                _changed = True
            if not _changed:
                break

    # 6.5 回头肖双保险：1 档抓中回头肖后，2/3 档再补一个该生肖 >40 天深水号
    if return_zodiac and zodiac_map and zodiac_map.get(final_primary, "") == return_zodiac:
        _has_partner = any(
            zodiac_map.get(n) == return_zodiac and missing_days.get(n, 999) > 40
            for n in [*final_secondary, *final_defense]
        )
        if not _has_partner:
            for _cand in sorted_pool:
                if zodiac_map.get(_cand) != return_zodiac:
                    continue
                if _cand in all_nums or _cand == latest_number:
                    continue
                _dc = missing_days.get(_cand, 999)
                if not (_dc > 40 and (10 <= _dc <= 15 or 36 <= _dc <= 50)):
                    continue
                if _cand in extreme_cold_numbers:
                    continue  # 极寒只能做 1 档；2/3 档补双保险用 41-50 天
                _placed = False
                for _slot in ("defense", "secondary"):
                    _bucket = final_defense if _slot == "defense" else final_secondary
                    for _idx in range(len(_bucket) - 1, -1, -1):
                        if zodiac_map.get(_bucket[_idx]) == return_zodiac:
                            continue
                        if _check_violations(_cand, _slot):
                            continue
                        if _replace_pick(_slot, _idx, _cand):
                            _placed = True
                            break
                    if _placed:
                        break
                if _placed:
                    break
            all_nums = _all_nums_now()
            if not any(
                zodiac_map.get(n) == return_zodiac and missing_days.get(n, 999) > 40
                for n in [*final_secondary, *final_defense]
            ):
                logger.warning("回头肖「%s」双保险补位失败：2/3 档无合规深水号", return_zodiac)

    # 6.6 多码阵型统一补到四象限硬配额；各象限优先非 ABA 生肖。
    # 只替换非配额位、且不破坏生肖≤2。
    pattern_forced: set[int] = set()  # 优先纳入的号（豁免阵营终检）
    if pattern_mode in QUADRANT_QUOTAS:
        _quota_excluded_zodiacs = (
            {zodiac_map.get(int(latest_number), "")}
            if pattern_mode == "16码模式" and ban_last_zodiac and not allow_last_zodiac_weak
            else set()
        )
        _quota_groups = _pattern_priority_groups(
            pattern_mode,
            missing_days,
            zodiac_map,
            _quota_excluded_zodiacs,
            set(quadrant_aba_zodiacs or []),
        )
        _must = [
            n
            for group in _quota_groups
            for n in group
            if n != latest_number
        ]
        _must_priority = {
            n: priority
            for priority, group in enumerate(_quota_groups)
            for n in group
        }
        _protected = {n for n in all_nums if n in _must}

        def _include_forced(n: int) -> bool:
            nonlocal final_primary
            for _slot in ("defense", "secondary", "primary_extra"):
                _bucket = (
                    final_defense if _slot == "defense"
                    else final_secondary if _slot == "secondary"
                    else final_primary_extra
                )
                if not _bucket:
                    continue
                if _slot == "secondary" and n in extreme_cold_numbers:
                    continue  # 极寒不进 2 档
                _check_slot = "primary" if _slot == "primary_extra" else _slot
                if _check_violations(n, _check_slot, ignore_camp=True):
                    continue
                for _idx in range(len(_bucket) - 1, -1, -1):
                    _old = _bucket[_idx]
                    if _old in _protected:
                        continue
                    old_priority = _must_priority.get(_old)
                    if (
                        old_priority is not None
                        and old_priority <= _must_priority[n]
                    ):
                        continue
                    _trial = _all_nums_now()
                    _trial[_trial.index(_old)] = n
                    if len(set(_trial)) != total_slots:
                        continue
                    if zodiac_map:
                        _cnt = Counter(
                            zodiac_map.get(x, "") for x in _trial if zodiac_map.get(x)
                        )
                        if any(c > 2 for c in _cnt.values()):
                            continue
                    _bucket[_idx] = n
                    all_nums[:] = _trial
                    pattern_forced.add(n)
                    return True
            if (
                final_primary not in _protected
                and final_primary not in _must
                and not _check_violations(n, "primary", lead=True, ignore_camp=True)
            ):
                _trial = _all_nums_now()
                _trial[0] = n
                _cnt = Counter(
                    zodiac_map.get(x, "") for x in _trial if zodiac_map.get(x)
                )
                if len(set(_trial)) == total_slots and all(c <= 2 for c in _cnt.values()):
                    final_primary = n
                    all_nums[:] = _trial
                    pattern_forced.add(n)
                    return True
            return False

        for _n in _must:
            if _n in all_nums:
                continue
            if not _include_forced(_n):
                logger.warning(
                    "全包阵型：%s 无法纳入 %s（生肖≤2 或名额不足）",
                    pattern_mode, _n,
                )

    _validate_pattern_constraints(
        pattern_mode,
        [final_primary, *final_primary_extra],
        final_secondary,
        final_defense,
        missing_days,
        zodiac_map,
        aba_zodiacs,
    )
    if len(set(all_nums)) != total_slots:
        raise ValueError(f"号码重复/数量不符（应为 {total_slots} 注）：{all_nums}")
    if zodiac_map:
        counts = Counter(zodiac_map[n] for n in all_nums if zodiac_map.get(n))
        bad = {z: c for z, c in counts.items() if c > 2}
        if bad:
            raise ValueError(f"生肖超2：{bad}")
        # 同肖上限：单一生肖最多 2 注
        for _z, _cnt in counts.items():
            if _cnt < 2:
                continue
            _zd = [missing_days.get(n, 999) for n in all_nums if zodiac_map.get(n) == _z]
            if not _pair_ok(_zd):
                raise ValueError(f"同肖双注搭配违规：{_z}{_zd}")
        # 上期生肖硬校验：默认 0 注；例外（上期极寒）最多 1 注且必须 10-15 天
        _lz = zodiac_map.get(int(latest_number), "")
        if ban_last_zodiac and _lz:
            _lz_nums = [n for n in all_nums if zodiac_map.get(n) == _lz]
            if len(_lz_nums) > (1 if allow_last_zodiac_weak else 0):
                raise ValueError(f"禁买上期生肖「{_lz}」：出现了 {_lz_nums}")
            if allow_last_zodiac_weak and any(
                not (10 <= missing_days.get(n, 999) <= 15) for n in _lz_nums
            ):
                raise ValueError(f"上期同肖暗箭必须是 10-15 天：{_lz_nums}")
    if final_primary in extreme_cold_numbers and not allow_extreme_primary:
        raise ValueError(f"极寒号 {final_primary} 溜进主攻")
    if previous_number is not None and final_primary == previous_number:
        raise ValueError(f"明牌号 {previous_number} 溜进主攻")
    if final_primary in recent_cold_break:
        raise ValueError(f"刚破冷号 {final_primary} 溜进主攻")
    # 阵营最终校验：只约束 3 档防守（1/2 档允许跨阵营抓回头肖）
    # 强制防守位（极寒防守）豁免阵营 —— 它是极端对冲位，不受大盘方向约束
    if z6_set and zodiac_map:
        _defense_start = tier_counts["primary"] + tier_counts["secondary"]
        for idx, num in enumerate(all_nums):
            if idx < _defense_start:
                continue  # 1 档主攻 / 2 档中坚 跨阵营合法
            if num in _forced or num in pattern_forced:
                continue
            nz = zodiac_map.get(num, "")
            in_z6 = nz in z6_set
            camp_eff = camp_direction
            camp_name = "顺热期(6肖)" if camp_eff == "heat" else "顺冷期(非6肖)"
            if camp_eff == "heat" and not in_z6:
                raise ValueError(f"阵营违规：{camp_name} {num}({nz}) 不在最新6肖")
            if camp_eff == "cold" and in_z6:
                raise ValueError(f"阵营违规：{camp_name} {num}({nz}) 在最新6肖里")
    # 回头肖最终校验：1 档必须是该生肖
    if return_zodiac and zodiac_map.get(final_primary, "") != return_zodiac:
        raise ValueError(
            f"回头肖违规：主攻 {final_primary} 不是「{return_zodiac}」"
        )
    # 连庄特权最终校验：主攻必须与上期同肖
    if primary_zodiac_required and zodiac_map.get(final_primary, "") != primary_zodiac_required:
        raise ValueError(
            f"连庄特权违规：主攻 {final_primary} 与上期生肖「{primary_zodiac_required}」不同肖"
        )

    # 聚合 reason：AI 输出的 reason 优先，否则 fallback
    ai_reasons_agg: dict[int, str] = {}
    ai_reasons_agg.update(primary_reasons)
    if primary_num is not None and primary_reason:
        ai_reasons_agg.setdefault(primary_num, primary_reason)
    ai_reasons_agg.update(secondary_reasons)
    ai_reasons_agg.update(defense_reasons)

    picks = [
        *(
            {
                "number": n,
                "amount": tier_amounts["primary"],
                "role": "primary",
                "reason": ai_reasons_agg.get(
                    n, "代码唯一解排序（|d-25| 最小）" if n == final_primary else ""
                ),
            }
            for n in [final_primary, *final_primary_extra]
        ),
        *({"number": n, "amount": tier_amounts["secondary"], "role": "secondary",
           "reason": ai_reasons_agg.get(n, "")}
          for n in final_secondary),
        *({"number": n, "amount": tier_amounts["defense"], "role": "defense",
           "reason": ai_reasons_agg.get(n, "")}
          for n in final_defense),
    ]
    return picks
