"""开奖总表导入 API（整期批量导入）与特码记录查询。

与 ``services.mark_six`` 的分工：
- 解析 / 校验 / 补中文标签全在领域模块里完成，路由只负责串流程与返回文案；
- 解析失败只记入 ``errors``（带行号与原文），合法行照常入库；
- 数据模型只保留特码：波色 / 五行 / 河合码 的旧装饰在解析阶段被静默忽略。

权限（见 ``dependencies``，受 ``AUTH_ENFORCED`` 灰度开关控制）：

| 接口 | 要求 |
|------|------|
| ``GET /api/draws`` / ``latest`` | **匿名可读**（只读浏览） |
| ``GET /api/draws/next-period`` | 任意已审批用户（录入预填） |
| ``POST /api/draws/quick`` / ``correct`` / ``import``、``DELETE /api/draws*`` | **仅 ADMIN** |
"""

from __future__ import annotations

import logging
from datetime import date, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from dependencies import actor_user_id, require_actor, require_admin
from repository import DRAW_ACTION_CORRECT, get_store
from routers.lottery import generate_all_pattern_recommendations
from services.forward_auto import freeze_next_hunter
from services.precision_auto import refresh_precision
from services.lottery import lattice_band_hit_stats
from services.mark_six import (
    APP_TIMEZONE_NAME,
    decorate_draw,
    parse_draw_lines,
    resolve_draws,
)
from services.regular_draws import validate_regular_numbers

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["draws"])


# --------------------------------------------------------------------------- #
# 请求 / 响应模型
# --------------------------------------------------------------------------- #
class DrawImportIn(BaseModel):
    text: str = Field(..., description="粘贴的多行开奖文本，每行 = 日期 + 期号 + … + 特码")
    replace_existing: bool = Field(
        default=True, description="同一日期已存在时是否覆盖（false 则跳过）"
    )


class DrawQuickIn(BaseModel):
    """快捷录入一期（自动补期号 / 日期，命中同一条则覆盖）。"""

    special_number: int = Field(..., ge=1, le=49, description="特码 1-49（必填）")
    period: int | None = Field(
        default=None, ge=1, description="期号；留空自动取 max(period)+1"
    )
    draw_date: date | None = Field(
        default=None, description="开奖日期；留空取今天（UTC+8）"
    )
    regular_numbers: list[int] | None = Field(
        default=None,
        description="可选：同期 6 个平码，与特码一起入库（写 regular_draws）",
    )


class DrawCorrectIn(BaseModel):
    """纠正已保存开奖的特码（可顺带改日期）。"""

    special_number: int = Field(..., ge=1, le=49, description="纠正后的特码 1-49")
    draw_date: date | None = Field(
        default=None, description="可选：同时改开奖日期；留空保留原日期"
    )


class DrawOut(BaseModel):
    id: int
    draw_date: date
    period: int
    special_number: int
    zodiac: str | None = None
    # 展示用中文标签（落库仍是英文码）
    zodiac_label: str | None = None


class LatticeBandLatestOut(BaseModel):
    """刚录入 / 纠正的那一期，相对「当时预测带」是否命中。"""

    target_index: int
    period: int | None = None
    anchor: int
    actual: int
    diff: int
    hit: bool
    low: float
    high: float


class LatticeBandHitStatsOut(BaseModel):
    """本池预测带 walk-forward 命中统计（与 GET /api/lattice/hit-rate 同口径）。"""

    scope: str
    data_status: str
    sample_size: int
    evaluated: int
    hits: int
    misses: int
    hit_rate: float | None = None
    lattice_window: int
    rule: str
    latest: LatticeBandLatestOut | None = None


class AutoRecommendOut(BaseModel):
    """8码平推后台生成排队回执；queued 不代表已经生成成功。"""

    status: str
    base_period: int
    target_period: int
    patterns: list[int]


class DrawQuickOut(DrawOut):
    """快捷录入回执：开奖对象 + 本期是否落在录入前预测带内 + 累计命中率。"""

    lattice_band: LatticeBandHitStatsOut | None = None
    auto_recommend: AutoRecommendOut
    # 同批入库的平码（未填则为 None）
    regular_numbers: list[int] | None = None


class DrawCorrectOut(BaseModel):
    """纠正开奖回执：含新旧特码与重算条数。"""

    draw: DrawOut
    action: str = DRAW_ACTION_CORRECT
    action_label: str
    period: int
    old_special_number: int
    new_special_number: int
    old_draw_date: date
    new_draw_date: date
    resettled_rounds: int
    correction_id: int | None = None
    lattice_band: LatticeBandHitStatsOut | None = None


class NextPeriodOut(BaseModel):
    """快捷录入表单的预填值（与 add_draw 的缺省口径完全一致）。"""

    suggested_period: int
    suggested_draw_date: date
    timezone: str
    has_draws: bool
    latest_draw: DrawOut | None = None


class DrawImportErrorOut(BaseModel):
    line: int
    text: str
    message: str


class DrawImportResult(BaseModel):
    imported: int
    skipped: int
    warnings: list[str] = Field(default_factory=list)
    errors: list[DrawImportErrorOut] = Field(default_factory=list)
    lattice_band: LatticeBandHitStatsOut | None = None


async def _lattice_band_after_write(
    store,
    *,
    user_id: int | None,
    focus_period: int | None = None,
) -> dict | None:
    """录入 / 纠正 / 导入后即时重算预测带命中（不落库，按最新 draws）。"""
    draws = await store.list_draws()
    if len(draws) < 3:
        return None
    settings = await store.get_settings(user_id)
    # recent 要覆盖 focus_period，纠正老期时不能只留最近 20 条
    stats = lattice_band_hit_stats(
        [int(draw["special_number"]) for draw in draws],
        periods=[int(draw["period"]) for draw in draws],
        window=int(settings.get("lattice_window") or 0),
        small_max=int(settings["small_max"]),
        normal_max=int(settings["normal_max"]),
        recent_limit=len(draws),
    )
    latest = stats.get("latest")
    if focus_period is not None:
        focused = next(
            (
                row
                for row in stats.get("recent") or []
                if row.get("period") == int(focus_period)
            ),
            None,
        )
        if focused is not None:
            latest = focused
    # 响应体不附带整段 recent，避免快捷录入回执过重
    return {
        "scope": stats["scope"],
        "data_status": stats["data_status"],
        "sample_size": stats["sample_size"],
        "evaluated": stats["evaluated"],
        "hits": stats["hits"],
        "misses": stats["misses"],
        "hit_rate": stats["hit_rate"],
        "lattice_window": stats["lattice_window"],
        "rule": stats["rule"],
        "latest": latest,
    }


# --------------------------------------------------------------------------- #
# 开奖总表
# --------------------------------------------------------------------------- #
@router.post("/draws/import", response_model=DrawImportResult)
async def import_draws(payload: DrawImportIn, admin=Depends(require_admin)):
    """批量导入开奖总表：逐行解析，单行失败只记入 errors，不中断整批。"""
    store = await get_store()

    parsed_draws, parse_errors = parse_draw_lines(payload.text)
    draw_payloads, warnings = resolve_draws(parsed_draws)

    summary = await store.import_draws(
        draw_payloads, replace_existing=payload.replace_existing
    )
    lattice_band = await _lattice_band_after_write(
        store, user_id=actor_user_id(admin)
    )
    return {
        "imported": summary["imported"] + summary["updated"],
        "skipped": summary["skipped"],
        "warnings": warnings,
        "errors": [
            {"line": item.line, "text": item.text, "message": item.message}
            for item in parse_errors
        ],
        "lattice_band": lattice_band,
    }


@router.get("/draws", response_model=list[DrawOut])
async def list_draws(
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """开奖列表只读浏览；匿名可访问（写操作另有 ADMIN 门禁）。"""
    store = await get_store()
    draws = await store.list_draws(limit, offset)
    return [decorate_draw(draw) for draw in draws]


@router.get("/draws/latest", response_model=DrawOut | None)
async def get_latest_draw():
    """最新一期只读；匿名可访问。"""
    store = await get_store()
    draw = await store.get_latest_draw()
    return decorate_draw(draw)


@router.get("/draws/next-period", response_model=NextPeriodOut)
async def get_next_period(_actor=Depends(require_actor)):
    """快捷录入表单的预填值：建议期号 + 今天（UTC+8）+ 最新一期。

    期号 / 日期的推导口径与 ``add_draw`` 的缺省值同源，前端直接用即可，
    不必自己在浏览器里算日期，避免时区口径不一致。
    """
    store = await get_store()
    latest = await store.get_latest_draw()
    return {
        "suggested_period": await store.suggest_next_period(),
        # 今天已被占用时顺延到下一个空闲日，避免连续录入时预填撞车再覆盖旧期
        "suggested_draw_date": await store.suggest_next_draw_date(),
        "timezone": APP_TIMEZONE_NAME,
        "has_draws": latest is not None,
        "latest_draw": decorate_draw(latest),
    }


@router.post("/draws/quick", response_model=DrawQuickOut)
async def quick_add_draw(
    payload: DrawQuickIn,
    background_tasks: BackgroundTasks,
    admin=Depends(require_admin),
):
    """快捷录入一期特码，直接写进唯一事实来源 ``draws``。

    - 期号 / 日期留空则自动补（期号 = max(period)+1；日期 = 今天起第一个空闲日）；
    - 同一日期且未换期号（或显式同一期号）已存在 → 覆盖修正，不产生重复行；
    - 同一天再报**另一个**期号 → 自动顺延到下一个空闲日期并新增（绝不改名顶掉旧期）；
    - 返回补好生肖的一期，并附带「该期是否落在录入前预测带内」与累计命中率。

    返回 200（而非 201）：本接口是 upsert，可能只是更新既有的一期。
    显式纠正已有期请优先用 ``POST /api/draws/{id}/correct``（带新旧号回执与审计）。
    """
    store = await get_store()
    # 平码先校验再写库：避免特码已落库、平码却因格式错误没进去
    if payload.regular_numbers is not None:
        invalid = validate_regular_numbers(
            payload.regular_numbers, payload.special_number
        )
        if invalid:
            raise HTTPException(status_code=400, detail=invalid)
    try:
        draw = await store.add_draw(
            special_number=payload.special_number,
            period=payload.period,
            draw_date=payload.draw_date,
        )
    except ValueError as exc:  # 特码越界 / 期号或日期冲突
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.regular_numbers is not None:
        await store.import_regular_draws(
            [
                {
                    "period": int(draw["period"]),
                    "draw_date": draw["draw_date"],
                    "numbers": payload.regular_numbers,
                    "special_number": int(draw["special_number"]),
                }
            ]
        )
    decorated = decorate_draw(draw)
    lattice_band = await _lattice_band_after_write(
        store,
        user_id=actor_user_id(admin),
        focus_period=int(decorated["period"]),
    )
    base_period = int(decorated["period"])
    target_period = await store.suggest_next_period()
    background_tasks.add_task(
        generate_all_pattern_recommendations,
        admin,
        base_period=base_period,
    )
    # 前瞻账本：录完开奖即刻冻结下一期 8 码票面（幂等、失败不影响录入）
    background_tasks.add_task(freeze_next_hunter, base_period=base_period)
    # 精准算号（实验）：结算上一期候选 + 冻结下一期，只记录不参与选号
    background_tasks.add_task(refresh_precision, base_period=base_period)
    return {
        **decorated,
        "regular_numbers": payload.regular_numbers,
        "lattice_band": lattice_band,
        "auto_recommend": {
            "status": "queued",
            "base_period": base_period,
            "target_period": target_period,
            "patterns": [8],
        },
    }


@router.post("/draws/{draw_id}/correct", response_model=DrawCorrectOut)
async def correct_draw(
    draw_id: int,
    payload: DrawCorrectIn,
    admin=Depends(require_admin),
):
    """纠正已保存开奖的特码（可改日期），并重算该期采用快照的命中 / 盈亏。

    - 必须指定已存在的 ``draw_id``；
    - 覆盖原特码，写入 ``draw_corrections`` 审计；
    - 对该期所有用户的 ``recommend_rounds`` 重新结算。
    """
    store = await get_store()
    try:
        result = await store.correct_draw(
            draw_id,
            payload.special_number,
            draw_date=payload.draw_date,
            actor_user_id=actor_user_id(admin),
        )
    except ValueError as exc:
        detail = str(exc)
        status = 404 if "不存在" in detail else 400
        raise HTTPException(status_code=status, detail=detail) from exc

    logger.info(
        "draw_corrected action=%s draw_id=%s period=%s old=%s new=%s "
        "actor=%s resettled=%s correction_id=%s",
        result.get("action"),
        draw_id,
        result.get("period"),
        result.get("old_special_number"),
        result.get("new_special_number"),
        actor_user_id(admin),
        result.get("resettled_rounds"),
        result.get("correction_id"),
    )
    lattice_band = await _lattice_band_after_write(
        store,
        user_id=actor_user_id(admin),
        focus_period=int(result["period"]),
    )
    return {
        **result,
        "lattice_band": lattice_band,
        "draw": decorate_draw(result["draw"]),
    }


@router.delete("/draws/{draw_id}")
async def delete_draw(draw_id: int, _admin=Depends(require_admin)):
    store = await get_store()
    deleted = await store.delete_draw(draw_id)
    if deleted == 0:
        raise HTTPException(status_code=404, detail="开奖记录不存在")
    return {"deleted": deleted}


@router.delete("/draws")
async def clear_draws(_admin=Depends(require_admin)):
    store = await get_store()
    deleted = await store.clear_draws()
    return {"deleted": deleted}
