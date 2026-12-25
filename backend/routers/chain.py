"""连肖票面：只读生成、历史回放与开奖后的自动结算统计。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends

from dependencies import require_vip
from repository import get_store
from services.chain import build_chain_report

router = APIRouter(prefix="/api/chain", tags=["chain"])


@router.get("")
async def get_chain_report(_actor=Depends(require_vip)):
    store = await get_store()
    draws, regular = await asyncio.gather(
        store.list_draws(), store.list_regular_draws()
    )
    draws_key = tuple(
        sorted(
            (int(row["period"]), str(row["draw_date"])[:10], int(row["special_number"]))
            for row in draws
        )
    )
    regular_key = tuple(
        sorted(
            (int(row["period"]), tuple(int(number) for number in row["numbers"]))
            for row in regular
        )
    )
    return await asyncio.to_thread(build_chain_report, draws_key, regular_key)
