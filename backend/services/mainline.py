"""财富密码：多策略阵型选号引擎。

选号只依赖完整遗漏数据与上期号码；不使用随机数、网络或当前时间。
三种策略在 strategies.py 定义（polar / aggro / baseline），各自有独立的
区间边界、配额和禁区配置。

向后兼容：strategy=None 时走 baseline 策略，与旧版行为完全一致。
"""

from __future__ import annotations

from typing import Any

from services.strategies import Strategy, StrategyName, get_strategy, BASELINE


class QuantLotterySelector:
    """按 strategy 定义的区间与配额生成固定覆盖面的特码阵型。

    默认 strategy=baseline（兼容旧测试与历史调用）；
    生产入口（rule_engine）显式传入 strategy=aggro。
    """

    # 向后兼容：暴露 baseline 的配额给 rule_engine.py / 旧测试直接引用
    MODE_QUOTAS = BASELINE.quotas
    SUPPORTED_MODES = frozenset(BASELINE.quotas.keys())

    def __init__(
        self,
        omission_data: dict[int, int],
        last_win_num: int | None = None,
        tail_heat: dict[int, int] | None = None,
        strategy: Strategy | StrategyName | None = None,
        trend_cap: int | None = None,
        tail_avoid: int | None = None,
        avoid_numbers: set[int] | None = None,
    ) -> None:
        try:
            self.omission_data = {
                number: int(omission_data[number]) for number in range(1, 50)
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("omission_data 必须包含 1–49 的完整遗漏天数") from exc
        if any(days < 0 for days in self.omission_data.values()):
            raise ValueError("遗漏天数不能为负数")
        if last_win_num is not None:
            try:
                last_win_num = int(last_win_num)
            except (TypeError, ValueError) as exc:
                raise ValueError("last_win_num 必须在 1–49 之间") from exc
            if not 1 <= last_win_num <= 49:
                raise ValueError("last_win_num 必须在 1–49 之间") from exc
        self.last_win_num = last_win_num
        self.tail_heat = {
            int(tail): int(count) for tail, count in (tail_heat or {}).items()
        }
        self.strategy: Strategy = (
            strategy if isinstance(strategy, Strategy) else get_strategy(strategy)
        )
        # 连升三期趋势软约束：> trend_cap 的号码在池内排到末尾（不剔除）
        self.trend_cap = int(trend_cap) if trend_cap is not None else None
        # 同尾降权（回测用）：与上期同尾的号排到末尾
        self.tail_avoid = int(tail_avoid) if tail_avoid is not None else None
        # 避热肖（回测用）：近 10 期最热生肖的号码排到末尾
        self.avoid_numbers = set(avoid_numbers) if avoid_numbers else set()
        # QuantLotterySelector 构造器兼容层：
        # 测试和旧代码不显式传 strategy 时走 baseline；
        # rule_engine 入口显式传 strategy=aggro 或通过参数透传。
        if strategy is None:
            self.strategy = BASELINE

    # ------------------------------------------------------------------ #
    # 排序辅助（strategy-aware）
    # ------------------------------------------------------------------ #

    def _in_range(self, number: int, lo: int, hi: int) -> bool:
        days = self.omission_data[number]
        return lo <= days <= hi

    def _trend_penalty(self, number: int) -> int:
        """软约束降权（0 正常，1 降权）。"""
        if self.trend_cap is not None and number > self.trend_cap:
            return 1
        if self.tail_avoid is not None and number % 10 == self.tail_avoid:
            return 1
        if number in self.avoid_numbers:
            return 1
        return 0

    def _active_order(self, number: int) -> tuple[int, int]:
        """活跃池内排序：aggro 以「漏 8–13」为最高优先级。"""
        days = self.omission_data[number]
        active = self.strategy.active_range
        if self.strategy.name == "polar":
            # polar 策略：0-5（极热新出）优先于 6-10（活跃老号）
            if days <= 5:
                priority = 0
            else:
                priority = 1
        elif self.strategy.name == "aggro":
            # aggro：5-7（原起爆点下缘）> 8-13 > 14-15 > 0-4 > 16-20
            # 折中口径：8-13 只顶掉 0-4 / 16-20，不改 5-7 的最高位置。
            # 175 期走步（真实金额、赔率 47）ROI：本排序 +153.6%，原排序
            # （5-15 > 0-4 > 16-20）+143.5%，8-13 直接置顶 +129.2%。
            if 5 <= days <= 7:
                priority = 0
            elif 8 <= days <= 13:
                priority = 1
            elif 14 <= days <= 15:
                priority = 2
            elif days <= 4:
                priority = 3
            else:
                priority = 4
        else:
            # baseline：5-15 起爆点 > 0-4 > 16-25
            if 5 <= days <= 15:
                priority = 0
            elif days <= 4:
                priority = 1
            else:
                priority = 2
        return priority, number

    def _cold_order(self, number: int) -> tuple[int, int, int]:
        """极寒池内排序：越极寒越优先；次极寒池也用这个排序。"""
        days = self.omission_data[number]
        # 从未出现的号（omit=9999）最前
        return (-days, number, number)

    def _extreme_order(self, number: int) -> tuple[int, int, int, int]:
        """极寒池专用排序（baseline 兼容）：热尾 > 同肖/同尾 > 极寒。"""
        last = self.last_win_num
        matched = bool(
            last is not None
            and (
                abs(number - last) % 12 == 0
                or number % 10 == last % 10
            )
        )
        return (
            -self.tail_heat.get(number % 10, 0),
            0 if matched else 1,
            -self.omission_data[number],
            number,
        )

    # ------------------------------------------------------------------ #
    # 硬校验（使用 strategy 的禁区）
    # ------------------------------------------------------------------ #

    def _assert_no_banned(self, final_codes: list[int]) -> None:
        lo, hi = self.strategy.banned_range
        banned_in_result = [
            n for n in final_codes if lo <= self.omission_data[n] <= hi
        ]
        if banned_in_result:
            codes = "、".join(f"{n:02d}" for n in banned_in_result)
            raise ValueError(
                f"{self.strategy.display_name}策略最终阵型包含禁区号"
                f"（{lo}–{hi}天）：{codes}"
            )

    # 向后兼容：旧代码/测试引用 _assert_no_dead_water
    def _assert_no_dead_water(self, final_codes: list[int], **_: Any) -> None:
        return self._assert_no_banned(final_codes)

    # ------------------------------------------------------------------ #
    # 主生成方法
    # ------------------------------------------------------------------ #

    def generate(self, mode: int = 8) -> dict[str, Any]:
        """生成指定 mode；合法候选不足时抛出 ValueError，不降低配额。"""
        quotas = self.strategy.quotas
        if mode not in quotas:
            raise ValueError(
                f"{self.strategy.display_name}策略仅支持 {sorted(quotas.keys())} 码"
            )
        active_quota, warm_quota, extreme_quota = quotas[mode]
        days = self.omission_data
        strat = self.strategy

        # 1) 构建禁区号集合
        banned_lo, banned_hi = strat.banned_range
        banned_set = {
            n for n in range(1, 50) if banned_lo <= days[n] <= banned_hi
        }
        candidate_numbers = [n for n in range(1, 50) if n not in banned_set]

        # 2) 活跃池
        a_lo, a_hi = strat.active_range
        active_candidates = sorted(
            (n for n in candidate_numbers if self._in_range(n, a_lo, a_hi)),
            key=lambda n: (self._trend_penalty(n), self._active_order(n)),
        )
        if len(active_candidates) < active_quota:
            raise ValueError(
                f"{mode}码 {strat.display_name}活跃号不足："
                f"需{active_quota}个，仅{len(active_candidates)}个"
            )
        active_pool = active_candidates[:active_quota]

        # 3) 极寒池
        e_lo, e_hi = strat.extreme_range
        if strat.name == "baseline" and strat.extreme_match_priority:
            extreme_candidates = sorted(
                (n for n in candidate_numbers if self._in_range(n, e_lo, e_hi)),
                key=lambda n: (self._trend_penalty(n), self._extreme_order(n)),
            )
        else:
            extreme_candidates = sorted(
                (n for n in candidate_numbers if self._in_range(n, e_lo, e_hi)),
                key=lambda n: (self._trend_penalty(n), self._cold_order(n)),
            )
        extreme_pool = extreme_candidates[:extreme_quota]

        # 4) 次极寒/温号池（polar/aggro 里这个池也是极寒区；baseline 里是真温号）
        w_lo, w_hi = strat.warm_range
        used = {*active_pool, *extreme_pool}
        warm_candidates = sorted(
            (
                n for n in candidate_numbers
                if self._in_range(n, w_lo, w_hi) and n not in used
            ),
            key=lambda n: (self._trend_penalty(n), n),
        )
        warm_pool = warm_candidates[:warm_quota]
        used.update(warm_pool)

        # 5) 补位：配额用尽但总 size 不足时，用剩余候选按优先级补
        pools = {"active": active_pool, "warm": warm_pool, "extreme": extreme_pool}
        pool_priority = (active_candidates, warm_candidates, extreme_candidates)
        for candidates, pool in zip(pool_priority, (active_pool, warm_pool, extreme_pool)):
            if sum(len(p) for p in pools.values()) >= mode:
                break
            for number in candidates:
                if sum(len(p) for p in pools.values()) >= mode:
                    break
                if number not in used and number not in pool:
                    pool.append(number)
                    used.add(number)

        active_pool.sort()
        warm_pool.sort()
        extreme_pool.sort()
        final_codes = sorted([*active_pool, *warm_pool, *extreme_pool])

        self._assert_no_banned(final_codes)
        if len(final_codes) != mode or len(set(final_codes)) != mode:
            raise ValueError(f"{mode}码 {strat.display_name}合法号码不足{mode}个")

        return {
            "final_codes": final_codes,
            "active_pool": active_pool,
            "warm_pool": warm_pool,
            "extreme_pool": extreme_pool,
            "banned_codes": sorted(banned_set),
            "strategy": strat.name,
            "strategy_display": strat.display_name,
        }
