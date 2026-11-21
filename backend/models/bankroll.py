"""资金账户与交易请求模型。"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class BankrollAdjustmentIn(BaseModel):
    amount: Decimal = Field(..., max_digits=14, decimal_places=2)
    expected_version: int = Field(..., ge=0)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("amount")
    @classmethod
    def nonzero_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or value == 0:
            raise ValueError("调整金额必须是非零有限数值，最多保留两位小数")
        return value


class BankrollTransactionIn(BaseModel):
    type: Literal["deposit", "withdraw", "bet", "win"]
    amount: Decimal = Field(..., gt=0, max_digits=14, decimal_places=2)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("amount")
    @classmethod
    def finite_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("交易金额必须是有限数值")
        return value
