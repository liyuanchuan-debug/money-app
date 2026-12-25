"""平码（正码）补录 API：批量粘贴导入 + 只读列表 + 单条删除。

与 ``routers.draws`` 的分工：draws 只存特码，本模块只存每期 6 个平码，
两张表用 ``period`` 关联；特码 / 日期一律以 draws 为准并做交叉校验。

权限：``GET`` 匿名只读；导入 / 删除仅 ADMIN。
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from dependencies import require_admin
from repository import get_store
from services.regular_draws import parse_regular_lines, resolve_regular_records

router = APIRouter(prefix="/api/regular", tags=["regular"])


class RegularImportIn(BaseModel):
    text: str = Field(..., description="多行文本：358期 2026-12-24: 23,47,46,20,02,44 + 11")
    replace_existing: bool = Field(
        default=True, description="同期已存在时是否覆盖平码（false 则跳过）"
    )


class RegularDrawOut(BaseModel):
    id: int
    period: int
    draw_date: date
    numbers: list[int]
    special_number: int


class RegularImportErrorOut(BaseModel):
    line: int
    text: str
    message: str


class RegularImportResult(BaseModel):
    imported: int
    skipped: int
    errors: list[RegularImportErrorOut] = Field(default_factory=list)
    saved: list[RegularDrawOut] = Field(default_factory=list)


@router.post("/import", response_model=RegularImportResult)
async def import_regular_draws(payload: RegularImportIn, _admin=Depends(require_admin)):
    """批量补录平码：逐行解析，单行失败不中断整批，合法行照常入库。"""
    store = await get_store()
    plan = parse_regular_lines(payload.text)

    draws = await store.list_draws()
    draws_by_period = {int(draw["period"]): draw for draw in draws}
    records, resolve_errors = resolve_regular_records(plan.records, draws_by_period)

    summary = await store.import_regular_draws(
        records, replace_existing=payload.replace_existing
    )
    saved_periods = {int(record["period"]) for record in records}
    saved_rows = await store.list_regular_draws()
    saved = [row for row in saved_rows if int(row["period"]) in saved_periods]
    saved.sort(key=lambda row: int(row["period"]))

    return {
        "imported": summary["imported"] + summary["updated"],
        "skipped": summary["skipped"],
        "errors": [
            {"line": item.line, "text": item.text, "message": item.message}
            for item in [*plan.errors, *resolve_errors]
        ],
        "saved": saved,
    }


@router.get("", response_model=list[RegularDrawOut])
async def list_regular_draws(
    limit: int | None = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """平码列表只读浏览；匿名可访问。"""
    store = await get_store()
    return await store.list_regular_draws(limit, offset)


@router.delete("/{record_id}")
async def delete_regular_draw(record_id: int, _admin=Depends(require_admin)):
    store = await get_store()
    deleted = await store.delete_regular_draw(record_id)
    if deleted == 0:
        raise HTTPException(status_code=404, detail="平码记录不存在")
    return {"deleted": deleted}
