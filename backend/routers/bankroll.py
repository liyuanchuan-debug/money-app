"""当前用户的资金账户与不可变交易流水。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends

from dependencies import require_bearer_user
from models.bankroll import BankrollAdjustmentIn, BankrollTransactionIn
from repository import get_store
from services.bankroll import transaction_delta

router = APIRouter(prefix="/api", tags=["bankroll"])


def _json_money(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _json_money(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_money(item) for item in value]
    return value


@router.get("/bankroll")
async def get_bankroll(user: dict = Depends(require_bearer_user)) -> dict:
    return _json_money(await (await get_store()).get_bankroll_summary(int(user["id"])))


@router.post("/bankroll")
async def adjust_bankroll(
    payload: BankrollAdjustmentIn,
    user: dict = Depends(require_bearer_user),
) -> dict:
    return _json_money(await (await get_store()).adjust_bankroll(
        int(user["id"]), payload.expected_version, payload.amount
    ))


@router.get("/transactions")
async def list_transactions(user: dict = Depends(require_bearer_user)) -> dict:
    transactions = await (await get_store()).list_bankroll_transactions(int(user["id"]))
    return {"transactions": _json_money(transactions)}


@router.post("/transactions", status_code=201)
async def create_transaction(
    payload: BankrollTransactionIn,
    user: dict = Depends(require_bearer_user),
) -> dict:
    return _json_money(await (await get_store()).create_bankroll_transaction(
        int(user["id"]),
        payload.type,
        transaction_delta(payload.type, payload.amount),
        payload.note,
    ))
