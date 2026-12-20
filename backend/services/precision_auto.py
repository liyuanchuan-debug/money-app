"""开奖录入后的「精准算号」前向记录钩子（**只写**，不参与选号 / 投注）。

与 ``forward_auto`` 同样的边界：只被 ``routers/draws.py`` 的录入后置任务调用，
任何异常都只记日志，不影响开奖录入本身。结算与冻结都在这一处完成：

  1. 用刚录入的这一期结算上一期冻结的候选（命中标记）；
  2. 把下一期的候选冻结进 ``backend/data/precision_signals.json``。
"""

from __future__ import annotations

import asyncio
import logging

from services import manual_slots as MS
from services import precision_signals as PS
from services import scan_ledger as SL
from services import single_pick as SP

logger = logging.getLogger(__name__)

_lock = asyncio.Lock()


async def refresh_precision(*, base_period: int | None = None) -> dict[str, object] | None:
    """录入一期后刷新实验记录，返回 ``{settled_period, frozen_period}``。"""
    from repository import get_store

    try:
        async with _lock:
            store = await get_store()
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
            if not rows:
                return None
            latest = rows[-1]
            if base_period is not None and int(latest["period"]) != int(base_period):
                logger.info(
                    "precision_refresh_skipped base_period=%s latest=%s",
                    base_period,
                    latest["period"],
                )
                return None
            log = PS.load_log()
            settled = PS.settle(log, latest["period"], latest["special_number"])
            frozen = PS.freeze_next(rows, log)
            if settled or frozen is not None:
                PS.save_log(log)
            # 单挑号（手动摇）：只结算已摇过的期，不自动生成
            sp_log = SP.load_log()
            if SP.settle(sp_log, latest["period"], latest["special_number"]):
                SP.save_log(sp_log)
            # 人工加号位：只结算人已填过的期，不自动生成
            try:
                odds = int((await store.get_settings(None)).get("odds") or 47)
            except Exception:
                odds = 47
            ms_log = MS.load_log()
            if MS.settle(
                ms_log, latest["period"], latest["special_number"], odds or 47
            ):
                MS.save_log(ms_log)
            # 规律信号综合前 3：结算刚开出的期 + 冻结下一期（面板请求也会兜底）
            sc_log = SL.load_log()
            sc_settled = SL.settle(sc_log, latest["period"], latest["special_number"])
            sc_frozen = SL.freeze_next(rows, sc_log)
            if sc_settled or sc_frozen is not None:
                SL.save_log(sc_log)
            logger.info(
                "precision_refresh_ok settled=%s frozen=%s scan_frozen=%s",
                latest["period"] if settled else None,
                frozen,
                sc_frozen,
            )
            return {"settled_period": latest["period"], "frozen_period": frozen}
    except Exception as exc:  # 实验记录失败绝不打断开奖录入
        logger.warning("precision_refresh_failed reason=%s", exc)
        return None
