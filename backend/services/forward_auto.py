"""开奖录入后的前瞻冻结钩子（**只写**，不参与任何选号 / 推荐）。

为什么单独一个模块：``services.forward_ledger`` 是纯计算 + 文件账本，
线上路径一律不得 import 它（``tests/test_forward_validate.py`` 的导入守卫守着，
防止账本反过来影响推荐）。本模块只做「读库 → 冻结下一期 → 落盘」这一件写侧的事，
且只被 ``routers/draws.py`` 的录入后置任务调用。

依赖方向仍是单向的：``routers/draws.py → services.forward_auto → services.forward_ledger``，
而 ``services/lottery.py`` / ``main.py`` 与推荐路径不接触这里，所以选号永远看不到账本。
"""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)

# 同一进程内串行化：连点两次录入时，第二次会看到「已冻结」并跳过，不会重复记账
_freeze_lock = asyncio.Lock()


async def freeze_next_hunter(*, base_period: int | None = None) -> int | None:
    """把最新已开奖期的**下一期** 8 码正式票与方案 C 影子票冻结进账本（幂等）。

    两者同期冻结、由账本同一套逻辑结算；影子票不参与推荐或真实出票。
    返回本次冻结的期号；已冻结 / 数据不足 / 任何异常都返回 ``None`` 并只记日志，
    绝不影响开奖录入本身。

    ``base_period``：录入接口传入的本次期号。若后台任务执行时最新期已经不是它
    （例如期间又录入了新的一期），就跳过，避免在错误的前缀上冻结。
    """
    from repository import get_store
    from services import forward_ledger as FL

    try:
        async with _freeze_lock:
            store = await get_store()
            latest = await store.get_latest_draw()
            if latest is None:
                return None
            if base_period is not None and int(latest["period"]) != int(base_period):
                logger.info(
                    "forward_freeze_skipped base_period=%s latest=%s",
                    base_period,
                    latest["period"],
                )
                return None

            draws = await store.list_draws()
            rows = sorted(
                (
                    {
                        "period": int(draw["period"]),
                        "draw_date": str(draw["draw_date"]),
                        "special_number": int(draw["special_number"]),
                    }
                    for draw in draws
                ),
                key=lambda row: (row["draw_date"], row["period"]),
            )
            ledger = FL.load_ledger()
            target = max(int(row["period"]) for row in rows) + 1
            frozen = {
                (int(record["period"]), str(entry["strategy"]))
                for record in ledger.get("records") or []
                for entry in record.get("strategies") or []
            }
            planned = [
                FL.STRATEGY_HUNTER,
                FL.STRATEGY_TEMPERATURE_C,
                FL.STRATEGY_HUNTER_UP_BAND,
            ]
            missing = [sid for sid in planned if (target, sid) not in frozen]
            if not missing:
                logger.info("forward_freeze_already_done period=%s", target)
                return None

            updated = FL.freeze_periods(
                ledger,
                rows,
                [target],
                settings=await store.get_settings(None),
                pick_count=8,
                include_fit_demo=False,
                strategies=missing,
            )
            FL.dump_ledger(updated)
            logger.info("forward_freeze_ok period=%s", target)
            return target
    except Exception as exc:  # 冻结失败绝不打断开奖录入
        logger.warning("forward_freeze_failed reason=%s", exc)
        return None
