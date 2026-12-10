"""三种选号策略的区间、配额、资金分配定义。

三种策略共享 QuantLotterySelector 引擎，只是区间边界和配额不同。
反事实回测基于 274 期特码（2026-03-10 ~ 2026-12-09），赔率 47。

策略：
  polar     两极轮动 —— 中间 11-69 天绝对清零，仅留极热 ≤10 + 极寒 ≥70
  aggro     激进活跃 —— 活跃 0-20 天占优，极寒保底，21-69 天清零
  baseline  当前引擎 —— 活跃 0-25 + 温号 26-39 + 极寒 ≥80，40-79 禁选（保留作对照）

反事实 ROI 排名：
  polar 6码  +25.9%    polar 8码  +23.8%    aggro 8码  +23.8%
  aggro 12码 +11.9%    baseline 12码 +11.9%  baseline 6码 +20.3%
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

StrategyName = Literal["polar", "aggro", "baseline"]


@dataclass(frozen=True)
class Strategy:
    """一套选号策略的完整定义。"""

    name: str                           # 简短标识：polar / aggro / baseline
    display_name: str                   # 显示名
    description: str                    # 中文描述

    # 活跃池遗漏区间 (low, high) —— 包含两端
    active_range: tuple[int, int]
    # 温号池遗漏区间 —— 在 polar/aggro 里这个池用来放"次极寒"，不复用温号名
    warm_range: tuple[int, int]
    # 极寒池遗漏区间 —— 从未出现号（omit=9999）自动归入此池
    extreme_range: tuple[int, int]
    # 禁区 —— 绝对不允许选的区间
    banned_range: tuple[int, int]

    # 每个阵型的配额：(活跃, 温/次极寒, 极寒)
    quotas: dict[int, tuple[int, int, int]]
    # 所有策略统一支持 6/8/12/16/24 码
    QUOTA_KEYS = (6, 8, 12, 16, 24)

    # 每个阵型的资金分配
    stake: dict[int, dict[str, int]]

    # 排序优先级：极寒池是否优先"同肖/同尾"匹配
    extreme_match_priority: bool = True


# ===================================================================== #
# 三种策略实例（单一数据源）
# ===================================================================== #

POLAR = Strategy(
    name="polar",
    display_name="两极轮动",
    description="中间 11–69 天绝对清零，只留极热 ≤10 天 + 极寒 ≥70 天。反事实 ROI +23.8%（8码）。",
    active_range=(0, 10),
    warm_range=(70, 9999),
    extreme_range=(9999, 9999),
    banned_range=(11, 69),
    quotas={
        6:  (3, 3, 0),
        8:  (4, 4, 0),
        12: (6, 6, 0),
        16: (8, 8, 0),
        24: (12, 12, 0),
    },
    stake={
        6:  {"total": 30,  "per_pick": 5},
        8:  {"total": 40,  "per_pick": 5},
        12: {"total": 60,  "per_pick": 5},
        16: {"total": 80,  "per_pick": 5},
        24: {"total": 120, "per_pick": 5},
    },
)


AGGRO = Strategy(
    name="aggro",
    display_name="激进活跃",
    description="活跃号占优（0–20 天），极寒保底，21–69 天清零。反事实命中率 29.2%（12码）。",
    active_range=(0, 20),
    warm_range=(70, 9999),
    extreme_range=(9999, 9999),
    banned_range=(21, 69),
    quotas={
        6:  (4, 2, 0),
        8:  (5, 3, 0),
        12: (8, 4, 0),
        16: (11, 5, 0),
        24: (16, 8, 0),
    },
    stake={
        6:  {"total": 30,  "per_pick": 5},
        8:  {"total": 40,  "per_pick": 5},
        12: {"total": 60,  "per_pick": 5},
        16: {"total": 80,  "per_pick": 5},
        24: {"total": 120, "per_pick": 5},
    },
)


BASELINE = Strategy(
    name="baseline",
    display_name="当前引擎",
    description="保留现有区间：活跃 0–25 + 温号 26–39 + 极寒 ≥80，40–79 禁选。作为对照。",
    active_range=(0, 25),
    warm_range=(26, 39),
    extreme_range=(80, 9999),
    banned_range=(40, 79),
    quotas={
        6:  (3, 2, 1),
        8:  (6, 0, 2),
        12: (6, 4, 2),
        16: (8, 6, 2),
        24: (12, 10, 2),
    },
    stake={
        6:  {"total": 30,  "per_pick": 5},
        8:  {"total": 40,  "per_pick": 5},
        12: {"total": 60,  "per_pick": 5},
        16: {"total": 80,  "per_pick": 5},
        24: {"total": 120, "per_pick": 5},
    },
    extreme_match_priority=True,  # baseline 保持原热尾+同肖/同尾优先
)


ALL_STRATEGIES: dict[str, Strategy] = {
    "polar": POLAR,
    "aggro": AGGRO,
    "baseline": BASELINE,
}


DEFAULT_STRATEGY: Strategy = AGGRO


def get_strategy(name: str | None) -> Strategy:
    """按名字取策略，None 或未知名返回默认 aggro。"""
    if not name:
        return DEFAULT_STRATEGY
    return ALL_STRATEGIES.get(name, DEFAULT_STRATEGY)


def list_strategies() -> list[Strategy]:
    return list(ALL_STRATEGIES.values())
