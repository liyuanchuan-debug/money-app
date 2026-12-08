"""财富密码：双极轮动过滤阵型（8 / 12 / 16 / 24 码）。

选号只依赖完整遗漏数据与上期号码；不使用随机数、网络或当前时间。
"""

from __future__ import annotations


class QuantLotterySelector:
    """按活跃、温号、极寒三类池生成固定覆盖面的特码阵型。"""

    # mode: (活跃区数量, 温号区基础配额, 极寒区数量)
    MODE_QUOTAS = {
        8: (6, 0, 2),
        12: (6, 4, 2),
        16: (8, 6, 2),
        24: (12, 10, 2),
    }

    def __init__(
        self,
        omission_data: dict[int, int],
        last_win_num: int | None = None,
        tail_heat: dict[int, int] | None = None,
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
                raise ValueError("last_win_num 必须在 1–49 之间")
        self.last_win_num = last_win_num
        self.tail_heat = {
            int(tail): int(count) for tail, count in (tail_heat or {}).items()
        }

    def _active_order(self, number: int) -> tuple[int, int]:
        days = self.omission_data[number]
        if 5 <= days <= 15:
            priority = 0  # 黄金起爆点
        elif 0 <= days <= 4:
            priority = 1
        else:
            priority = 2  # 16–25 天
        return priority, number

    def _extreme_order(self, number: int) -> tuple[int, int, int, int]:
        last = self.last_win_num
        matched = bool(
            last is not None
            and (
                abs(number - last) % 12 == 0  # 同肖
                or number % 10 == last % 10  # 同尾
            )
        )
        return (
            -self.tail_heat.get(number % 10, 0),  # 近30期热尾优先
            0 if matched else 1,
            -self.omission_data[number],
            number,
        )

    @staticmethod
    def _assert_no_dead_water(final_codes: list[int], days: dict[int, int]) -> None:
        dead_water = [n for n in final_codes if 40 <= days[n] <= 79]
        if dead_water:
            codes = "、".join(f"{n:02d}" for n in dead_water)
            raise ValueError(f"最终阵型包含40–79天绝对死水号：{codes}")

    def generate(self, mode: int = 8) -> dict[str, list[int]]:
        """生成指定模式；合法候选不足时抛出 ValueError，不降低配额。"""
        if mode not in self.MODE_QUOTAS:
            raise ValueError("mode 仅支持 8、12、16、24")
        active_quota, warm_quota, extreme_quota = self.MODE_QUOTAS[mode]
        days = self.omission_data

        # 最高优先级：先从全量池彻底剔除死水号，再建立任何候选与排序。
        banned_codes = [n for n in range(1, 50) if 40 <= days[n] <= 79]
        banned_set = set(banned_codes)
        candidate_numbers = [n for n in range(1, 50) if n not in banned_set]
        active_candidates = sorted(
            (n for n in candidate_numbers if 0 <= days[n] <= 25),
            key=self._active_order,
        )
        if len(active_candidates) < active_quota:
            raise ValueError(
                f"{mode}码模式活跃号不足：需{active_quota}个，仅{len(active_candidates)}个"
            )
        active_pool = active_candidates[:active_quota]

        extreme_candidates = sorted(
            (n for n in candidate_numbers if days[n] >= 80),
            key=self._extreme_order,
        )
        extreme_pool = extreme_candidates[:extreme_quota]

        # 极寒不足只允许用温号补位；温号同时不能重复承担基础配额。
        warm_needed = warm_quota + extreme_quota - len(extreme_pool)
        used = {*active_pool, *extreme_pool}
        warm_candidates = [
            n for n in candidate_numbers if 26 <= days[n] <= 39 and n not in used
        ]
        warm_pool = warm_candidates[:warm_needed]

        # 样例等大覆盖模式可能出现温号不足：先完成各池配额，再用剩余非死水号
        # 按活跃 → 温号 → 极寒补位，绝不靠死水号或重复号凑数。
        pools = {
            "active": active_pool,
            "warm": warm_pool,
            "extreme": extreme_pool,
        }
        for candidates, pool in (
            (active_candidates, active_pool),
            (warm_candidates, warm_pool),
            (extreme_candidates, extreme_pool),
        ):
            for number in candidates:
                if sum(map(len, pools.values())) >= mode:
                    break
                if number not in used and number not in pool:
                    pool.append(number)
                    used.add(number)
        used.update(warm_pool)

        active_pool.sort()
        warm_pool.sort()
        extreme_pool.sort()
        final_codes = sorted([*active_pool, *warm_pool, *extreme_pool])
        self._assert_no_dead_water(final_codes, days)
        if len(final_codes) != mode or len(set(final_codes)) != mode:
            raise ValueError(f"{mode}码模式合法号码不足{mode}个")

        return {
            "final_codes": final_codes,
            "active_pool": active_pool,
            "warm_pool": warm_pool,
            "extreme_pool": extreme_pool,
            "banned_codes": banned_codes,
        }
