"""资金账户业务异常与金额规则。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any


class BankrollError(Exception):
    status_code = 400
    code = "BANKROLL_ERROR"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class BankrollAuthenticationError(BankrollError):
    status_code = 401
    code = "UNAUTHORIZED"


class BankrollVersionConflict(BankrollError):
    status_code = 409
    code = "BANKROLL_VERSION_CONFLICT"


class InsufficientBankroll(BankrollError):
    status_code = 409
    code = "INSUFFICIENT_BANKROLL"


class InvalidBankrollAmount(BankrollError):
    status_code = 400
    code = "INVALID_BANKROLL_AMOUNT"


TRANSACTION_TYPES = frozenset({"deposit", "withdraw", "bet", "win"})
DEBIT_TRANSACTION_TYPES = frozenset({"withdraw", "bet"})


def transaction_delta(transaction_type: str, amount: Decimal) -> Decimal:
    if transaction_type not in TRANSACTION_TYPES:
        raise InvalidBankrollAmount(
            "交易类型必须是 deposit / withdraw / bet / win",
            details={"field": "type"},
        )
    if amount <= 0:
        raise InvalidBankrollAmount(
            "交易金额必须大于 0", details={"field": "amount"}
        )
    return -amount if transaction_type in DEBIT_TRANSACTION_TYPES else amount
