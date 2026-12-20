"""出票单（选号工具）API：生成 / 模拟 / 冻结到前瞻验证账本。

## 这个接口交付什么（以及**不**交付什么）

已独立验证的事实：本游戏每个号码等概率（1/49），赔率 47 时单注期望收益率恒为
``47 / 49 − 1 = −4.0816%``，**与选号方法、权重、注数、注码无关**；本池样本内走步
回测命中率落在抽样噪声内（``verdict = noise``）。所以本接口**绝不**声称、暗示或
包装「更容易中奖」—— 返回体里带机器可读的 ``claim = "NO_EDGE"``，
任何下游层都不得把它当预测结果展示。

它真正交付的五件事：纪律与花费控制 / 号码卫生 / 覆盖透明 / 可复现可审计 /
诚实风险披露（期望值、随机基线、结果分布、历史最久连续未中期数）。

## 三层分工（本文件只做编排，不做算术）

| 层 | 职责 |
|----|------|
| ``routers/pick.py``（本文件） | 取数与鉴权、把请求合并进设置、错误码映射 |
| ``services/pick_ticket.py`` | 纯核心：出票 / 覆盖报告 / 诚实页脚 / 逐字节复现 |
| ``services/lottery.py`` | **唯一**的选号排序与金额分配来源（本层不重写、不改变它） |

## 枚举口径

返回体里写进任何字段的枚举一律**英文或数字**（``claim`` / ``selection`` / ``mode`` /
``role`` / ``wave_type`` / ``soft_reasons`` / ``verdict`` / ``data_status`` …），
汉字只出现在 ``*_label``、``*_note``、``notes`` 之类的展示文案里。

## 冻结到账本是**可选**能力

``POST /api/pick/freeze`` 走可选的适配层 ``services.pick_freeze``（导入守卫在那里），
账本模块缺失 / 接口不兼容时返回 ``501``，出票与模拟**完全不受影响**。
本文件不直接依赖账本模块，线上推荐路径（``services/lottery``）更不依赖它。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from dependencies import actor_user_id, require_vip
from models.pick_ticket import (
    PickTicketFreezeRequest,
    PickTicketRequest,
    PickTicketSimulateRequest,
)
from repository import get_store
from services import (
    manual_slots,
    pick_freeze,
    precision_signals as precision,
    scan_ledger,
    single_pick,
    ticket_delta,
    ticket_streak,
)
from services.pick_ticket import (
    TicketDataError,
    build_ticket,
    simulate_ticket,
)

router = APIRouter(prefix="/api/pick", tags=["pick"])


async def _draws_and_settings(actor) -> tuple[list[dict], dict]:
    """取本池开奖（最新在前）与**当前用户**的生效设置（匿名落地全局模板）。"""
    store = await get_store()
    draws = await store.list_draws()
    settings = dict(await store.get_settings(actor_user_id(actor)))
    return draws, settings


@router.post("/ticket")
async def post_pick_ticket(
    payload: PickTicketRequest | None = None, actor=Depends(require_vip)
):
    """生成一张出票单（不落库、不写设置；同 seed + 同数据 + 同设置逐字节可复现）。

    请求里的 ``budget`` / ``pick_count`` / ``mode`` / 四个号码卫生开关都是**本次覆盖**，
    与 ``POST /api/recommend`` 的临场试算口径一致：只影响这一次返回，不改存储设置。
    """
    payload = payload or PickTicketRequest()
    draws, settings = await _draws_and_settings(actor)
    # 号码卫生类开关：先合并进设置，再交给纯核心（它内部会 clamp）
    settings.update(payload.toggle_overrides())
    try:
        return build_ticket(
            draws,
            settings=settings,
            budget=payload.budget,
            pick_count=payload.pick_count,
            seed=payload.seed,
            mode=payload.mode,
        )
    except TicketDataError as exc:
        # 数据不足这类问题一律 400 + 中文说明（不是 500，也不是用 0 值冒充）
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/simulate")
async def post_pick_simulate(payload: PickTicketSimulateRequest):
    """按一张票据的**形状**（注数 / 金额 / 赔率）给出诚实的结果分布与期望亏损。

    等概率假设下的数学期望与波动，不是历史预测，也不承诺任何命中能力。
    """
    try:
        return simulate_ticket(payload.ticket, periods=payload.periods)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail=f"票据结构不完整，无法模拟：{exc}"
        ) from exc


@router.get("/ledger")
async def get_pick_ledger(actor=Depends(require_vip)):
    """前瞻验证账本的进度 / 完整性 / 当前判定（账本模块缺失时 ``available=false``）。"""
    if not pick_freeze.is_available():
        return {
            "available": False,
            "reason": pick_freeze.unavailable_reason(),
            "note": "账本模块当前不可用；出票与模拟不受影响。",
        }
    store = await get_store()
    draws = await store.list_draws()
    try:
        return pick_freeze.status(draws)
    except Exception as exc:  # pragma: no cover - 账本文件损坏等罕见情况
        raise HTTPException(
            status_code=502, detail=f"账本读取失败：{type(exc).__name__}: {exc}"
        ) from exc


@router.get("/ledger/records")
async def get_pick_ledger_records(actor=Depends(require_vip)):
    """逐期冻结明细（票面 / 执行建议 / 实开 / 命中）：只读，不触发任何写入。"""
    if not pick_freeze.is_available():
        return {
            "available": False,
            "reason": pick_freeze.unavailable_reason(),
            "records": [],
        }
    store = await get_store()
    draws = await store.list_draws()
    try:
        return pick_freeze.records_detail(draws)
    except Exception as exc:  # pragma: no cover - 账本文件损坏等罕见情况
        raise HTTPException(
            status_code=502, detail=f"账本读取失败：{type(exc).__name__}: {exc}"
        ) from exc


@router.get("/precision")
async def get_precision_signals(actor=Depends(require_vip)):
    """精准算号（实验）：两条固定规则的下一期候选 + 前向统计。

    只读接口：候选号仅作参考，不进入票面、不参与金额与倍数计算。
    """
    store = await get_store()
    draws = await store.list_draws()
    try:
        return precision.report(draws, precision.load_log())
    except Exception as exc:  # pragma: no cover - 记录文件损坏等罕见情况
        raise HTTPException(
            status_code=502, detail=f"精准算号读取失败：{type(exc).__name__}: {exc}"
        ) from exc


def _single_rows(draws) -> list[dict]:
    """开奖记录按时间升序整理（单挑号服务只吃升序）。"""
    rows = [
        {
            "period": int(draw["period"]),
            "draw_date": str(draw["draw_date"]),
            "special_number": int(draw["special_number"]),
        }
        for draw in draws
    ]
    rows.sort(key=lambda row: (row["draw_date"], row["period"]))
    return rows


def _single_ticket(rows: list[dict], settings) -> list[int]:
    """本期正式票的 8 码（与 /recommend、前向账本同源）；失败时返回空列表。"""
    return single_pick.production_ticket(rows, settings)


@router.get("/signals")
async def get_signal_scan(actor=Depends(require_vip)):
    """规律信号扫描（只读）：50 条规律的候选号 + 全量普查效力 + 前向记账。

    只作人工参考：不参与选号、不改金额、不影响倍数与执行建议。
    每次请求会顺手做两件事（幂等）：把已开奖的期补结算、把下一期的综合前 3 冻结。
    """
    draws, settings = await _draws_and_settings(actor)
    rows = _single_rows(draws)
    try:
        return scan_ledger.report(rows, _single_ticket(rows, settings))
    except Exception as exc:  # pragma: no cover - 罕见计算异常
        raise HTTPException(
            status_code=502, detail=f"信号扫描失败：{type(exc).__name__}: {exc}"
        ) from exc


@router.get("/delta")
async def get_ticket_delta(actor=Depends(require_vip)):
    """本期变化层：档位切换 / 票面换号 / 信号新增消失 / 连开链变化。

    只回答「和上期比变了什么」，不做预测；只读，不参与选号。
    """
    draws, settings = await _draws_and_settings(actor)
    rows = _single_rows(draws)
    try:
        return await asyncio.to_thread(ticket_delta.report, rows, settings)
    except Exception as exc:  # pragma: no cover - 罕见计算异常
        raise HTTPException(
            status_code=502, detail=f"变化层计算失败：{type(exc).__name__}: {exc}"
        ) from exc


@router.get("/streak")
async def get_ticket_streak(actor=Depends(require_vip)):
    """票面号码的连推期数：当前票面的号连续在票面出现了多少期（含本期）。

    只读展示：不参与选号、不改金额、不影响倍数与执行建议。
    计算要重算最近若干期票面，放到线程里跑，避免阻塞事件循环。
    """
    draws, settings = await _draws_and_settings(actor)
    rows = _single_rows(draws)
    try:
        return await asyncio.to_thread(ticket_streak.report, rows, settings)
    except Exception as exc:  # pragma: no cover - 罕见计算异常
        raise HTTPException(
            status_code=502, detail=f"连推期数计算失败：{type(exc).__name__}: {exc}"
        ) from exc


@router.get("/single")
async def get_single_pick(actor=Depends(require_vip)):
    """单挑号：本期是否已摇定、若未摇给出预览、以及前向命中统计。

    只读接口：号码仅作人工参考，不进入票面、不影响倍数与执行建议。
    """
    draws, settings = await _draws_and_settings(actor)
    rows = _single_rows(draws)
    try:
        return single_pick.report(rows, _single_ticket(rows, settings), single_pick.load_log())
    except Exception as exc:  # pragma: no cover - 记录文件损坏等罕见情况
        raise HTTPException(
            status_code=502, detail=f"单挑号读取失败：{type(exc).__name__}: {exc}"
        ) from exc


@router.post("/single/shake")
async def post_single_pick_shake(actor=Depends(require_vip)):
    """摇一次单挑号：每期只能摇一次，重复调用返回同一结果（幂等）。"""
    draws, settings = await _draws_and_settings(actor)
    rows = _single_rows(draws)
    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="数据不足：至少需要 2 期开奖才能计算")
    try:
        log = single_pick.load_log()
        result = single_pick.shake(rows, _single_ticket(rows, settings), log)
        if not result.get("already"):
            single_pick.save_log(log)
        return result
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=502, detail=f"单挑号写入失败：{type(exc).__name__}: {exc}"
        ) from exc


class ManualSlotEntry(BaseModel):
    """人工加号位的一个号。"""

    number: int
    amount: int | None = None
    note: str | None = None


class ManualSlotsRequest(BaseModel):
    """本期人工号：最多 3 个，单期总额 ≤ 12 元。"""

    entries: list[ManualSlotEntry] = []


def _manual_rows(draws: list[dict]) -> list[dict]:
    rows = [
        {
            "period": int(draw["period"]),
            "draw_date": str(draw["draw_date"]),
            "special_number": int(draw["special_number"]),
        }
        for draw in draws
    ]
    rows.sort(key=lambda row: (row["draw_date"], row["period"]))
    return rows


def _manual_odds(settings: dict) -> int:
    try:
        value = int(settings.get("odds") or 0)
    except (TypeError, ValueError):
        return 47
    return value if value > 0 else 47


@router.get("/manual")
async def get_manual_slots(actor=Depends(require_vip)):
    """人工加号位：本期是否已保存 + 按号统计的长期表现。

    只记账：人工号不进入系统票面，也不影响倍数与执行建议。
    """
    draws, settings = await _draws_and_settings(actor)
    try:
        return manual_slots.report(
            _manual_rows(draws), manual_slots.load_log(), _manual_odds(settings)
        )
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=502, detail=f"人工号读取失败：{type(exc).__name__}: {exc}"
        ) from exc


@router.post("/manual")
async def post_manual_slots(
    payload: ManualSlotsRequest, actor=Depends(require_vip)
):
    """保存本期人工号：每期只能存一次，重复提交返回已有记录（``already``）。"""
    draws, settings = await _draws_and_settings(actor)
    rows = _manual_rows(draws)
    if not rows:
        raise HTTPException(status_code=400, detail="数据不足：至少需要 1 期开奖")
    try:
        entries = manual_slots.validate_entries(
            [entry.model_dump() for entry in payload.entries]
        )
    except manual_slots.SlotRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        log = manual_slots.load_log()
        result = manual_slots.save_entries(rows, entries, log)
        if not result.get("already"):
            manual_slots.save_log(log)
        return result
    except manual_slots.SlotRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=502, detail=f"人工号写入失败：{type(exc).__name__}: {exc}"
        ) from exc


@router.delete("/manual")
async def delete_manual_slots(actor=Depends(require_vip)):
    """清空本期**未结算**的人工号（开奖前可重填；已结算的历史不动）。"""
    draws, _settings = await _draws_and_settings(actor)
    log = manual_slots.load_log()
    changed = manual_slots.reset_period(_manual_rows(draws), log)
    if changed:
        manual_slots.save_log(log)
    return {"reset": changed, "stats": manual_slots.summary(log)}


@router.post("/freeze")
async def post_pick_freeze(
    payload: PickTicketFreezeRequest, actor=Depends(require_vip)
):
    """把一张出票单冻结进前瞻验证账本（append-only，冻结后不可改写）。

    拒绝而不是编造：目标期已开奖（禁止事后补冻）或已有冻结记录时返回 ``409``；
    账本模块不可用时返回 ``501``（前端据此降级，出票流程照常可用）。
    """
    if not pick_freeze.is_available():
        raise HTTPException(
            status_code=501,
            detail=(
                "前瞻验证账本当前不可用："
                f"{pick_freeze.unavailable_reason()}；"
                "出票单仍可正常生成与导出，冻结请改用 CLI。"
            ),
        )
    store = await get_store()
    draws = await store.list_draws()
    try:
        return pick_freeze.freeze_ticket(
            ticket=payload.ticket,
            draws=draws,
            include_fit_demo=payload.include_fit_demo,
        )
    except pick_freeze.FreezeRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except pick_freeze.FreezeUnavailable as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
