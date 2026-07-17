from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256


class ValidationError(ValueError):
    """Raised when an event cannot safely enter the ledger."""


_CURRENCY = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal):
            raise ValidationError("amount must be a Decimal")
        if not _CURRENCY.fullmatch(self.currency):
            raise ValidationError("currency must be a three-letter uppercase code")
        if not self.amount.is_finite():
            raise ValidationError("amount must be finite")
        exponent = self.amount.as_tuple().exponent
        if not isinstance(exponent, int) or exponent < -2:
            raise ValidationError("amount supports at most two decimal places")
        if self.amount == 0:
            object.__setattr__(self, "amount", Decimal("0.00"))

    @classmethod
    def parse(cls, amount: str, currency: str) -> Money:
        if "," in amount or "_" in amount or amount.strip() != amount:
            raise ValidationError("amount must use canonical decimal notation")
        try:
            value = Decimal(amount)
        except InvalidOperation as error:
            raise ValidationError("amount is not a decimal") from error
        return cls(value, currency)

    def canonical_amount(self) -> str:
        return f"{self.amount.quantize(Decimal('0.01')):.2f}"


@dataclass(frozen=True, slots=True)
class LedgerEvent:
    event_id: str
    occurred_at: datetime
    account_ref: str
    money: Money
    description: str

    def canonical(self) -> dict[str, str]:
        return {
            "account_ref": self.account_ref,
            "amount": self.money.canonical_amount(),
            "currency": self.money.currency,
            "description": self.description,
            "event_id": self.event_id,
            "occurred_at": self.occurred_at.isoformat(),
        }

    @property
    def content_hash(self) -> str:
        payload = json.dumps(
            self.canonical(), ensure_ascii=False, separators=(",", ":"), sort_keys=True
        )
        return sha256(payload.encode("utf-8")).hexdigest()
