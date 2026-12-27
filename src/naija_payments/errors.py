"""Every error this library raises.

The split that matters is ``ProviderUnavailable`` versus everything else: it
means "we could not ask", never "the payment failed". Treating a timeout as a
failed payment is how a customer who paid gets their order cancelled.
"""

from __future__ import annotations

from typing import Any


class PaymentError(Exception):
    """Base class for all naija-payments errors."""


class ConfigurationError(PaymentError):
    """Missing or wrong credentials or arguments. Fix the code or the env."""


class ProviderError(PaymentError):
    """The provider answered, and the answer was no."""

    def __init__(
        self, message: str, *, provider: str, status_code: int | None = None, response: Any = None
    ) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status_code = status_code
        self.response = response


class PaymentNotFound(ProviderError):
    """The provider has no transaction with this reference."""


class ProviderUnavailable(ProviderError):
    """Timeout, dropped connection, 429 or 5xx. The outcome is UNKNOWN: retry later."""


class PaymentRefused(PaymentError):
    """The provider answered, but this payment must not be credited.

    ``reason`` is one of ``not_successful``, ``reference_mismatch``,
    ``currency_mismatch`` or ``underpaid``.
    """

    def __init__(self, reason: str, payment: Any) -> None:
        super().__init__(f"{payment.provider} payment {payment.reference} refused: {reason}")
        self.reason = reason
        self.payment = payment


class InvalidWebhook(PaymentError):
    """The webhook is unsigned, badly signed, stale or malformed. Answer 401."""
