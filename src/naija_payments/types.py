"""The normalized shapes every provider returns."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class PaymentStatus(str, Enum):
    SUCCESS = "success"
    PENDING = "pending"  # not finished yet; ask again later
    PARTIAL = "partial"  # some money arrived, not all of it (Monnify)
    FAILED = "failed"
    REVERSED = "reversed"


class RefundStatus(str, Enum):
    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"


@dataclass(frozen=True)
class Checkout:
    """A started payment. Save ``provider`` with your order: you verify with it."""

    provider: str
    reference: str
    payment_url: str
    raw: Mapping[str, Any] = field(repr=False, default_factory=dict)


@dataclass(frozen=True)
class Payment:
    """What the provider says happened."""

    provider: str
    reference: str
    provider_id: str
    status: PaymentStatus
    amount_kobo: int
    currency: str
    raw_status: str
    paid_at: str | None = None
    channel: str | None = None
    raw: Mapping[str, Any] = field(repr=False, default_factory=dict)


@dataclass(frozen=True)
class WebhookEvent:
    """A webhook that passed its signature check.

    There is deliberately no ``amount`` here. Signed means the provider sent it,
    not that it matches your order: call ``confirm_payment`` before crediting.
    """

    provider: str
    type: str
    reference: str
    is_payment_success: bool
    signed: bool = True
    raw: Mapping[str, Any] = field(repr=False, default_factory=dict)


@dataclass(frozen=True)
class Refund:
    provider: str
    payment_reference: str
    refund_id: str
    amount_kobo: int
    status: RefundStatus
    raw_status: str
    raw: Mapping[str, Any] = field(repr=False, default_factory=dict)
