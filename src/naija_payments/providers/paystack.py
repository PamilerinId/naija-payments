"""Paystack. https://paystack.com/docs/api/"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from .. import base
from ..base import Flow, PaymentProvider, Request
from ..errors import ConfigurationError, InvalidWebhook
from ..types import Payment, PaymentStatus, Refund, RefundStatus, WebhookEvent

_HEX_SHA512 = re.compile(r"[0-9a-f]{128}")

_STATUS = {
    "success": PaymentStatus.SUCCESS,
    "failed": PaymentStatus.FAILED,
    "reversed": PaymentStatus.REVERSED,
    # "abandoned" is what an unfinished checkout reports, and the customer can
    # still go back and pay, so it is not a failure.
    "abandoned": PaymentStatus.PENDING,
}


class Paystack(PaymentProvider):
    """
    Paystack signs webhooks in two ways, and this class supports both:

    * ``Paystack-Signature`` (current), signed with a ``whsec_`` secret. Pass it
      as ``webhook_secret``; pass two while you rotate.
    * ``x-paystack-signature`` (deprecated), signed with your secret key. Used
      only when no ``webhook_secret`` is set.

    Once ``webhook_secret`` is set the old header is ignored, so nobody can pick
    the weaker check.
    """

    name = "paystack"
    env = {"secret_key": "PAYSTACK_SECRET_KEY"}
    optional_env = {"webhook_secret": "PAYSTACK_WEBHOOK_SECRET"}
    base_url = "https://api.paystack.co"
    webhook_tolerance = 300  # seconds

    def __init__(
        self, *, secret_key: str, webhook_secret: str | Sequence[str] | None = None, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        if not secret_key:
            raise ConfigurationError("Paystack needs secret_key")
        secrets = [webhook_secret] if isinstance(webhook_secret, str) else webhook_secret or []
        if any(not s.startswith("whsec_") for s in secrets):
            raise ConfigurationError(
                "Paystack webhook_secret must start with whsec_. If you only have a "
                "secret key, leave webhook_secret out."
            )
        self._secret_key = secret_key
        self._webhook_secrets = tuple(secrets)
        self._headers = {"Authorization": f"Bearer {secret_key}"}

    @staticmethod
    def _succeeded(data: Mapping[str, Any]) -> bool:
        return data.get("status") is True

    def _checkout(self, **c: Any) -> Flow[tuple[Request, Any]]:
        yield from ()
        metadata = dict(c["metadata"])
        if c["description"]:
            metadata.setdefault("description", c["description"])
        if c["customer_name"]:
            metadata.setdefault("customer_name", c["customer_name"])
        body = {
            "amount": c["amount_kobo"],
            "email": c["email"],
            "reference": c["reference"],
            "callback_url": c["callback_url"],
            "currency": c["currency"],
            "metadata": metadata,
        }
        request = Request("POST", "/transaction/initialize", self._headers, json=body)
        return request, lambda d: d["data"]["authorization_url"]

    def _verify(self, reference: str) -> Flow[Payment]:
        path = f"/transaction/verify/{quote(reference, safe='')}"
        data = yield Request("GET", path, self._headers, not_found_ok=True)
        try:
            tx = data["data"]
            return Payment(
                provider=self.name,
                reference=tx["reference"],
                provider_id=str(tx["id"]),
                status=_STATUS.get(tx["status"], PaymentStatus.PENDING),
                amount_kobo=self._kobo(tx["amount"], minor=True),
                currency=tx["currency"],
                raw_status=tx["status"],
                paid_at=tx.get("paid_at"),
                channel=tx.get("channel"),
                raw=data,
            )
        except (KeyError, TypeError):
            raise self._malformed(data) from None

    def _refund(
        self, payment: Payment, amount_kobo: int, refund_reference: str, reason: str
    ) -> Flow[Refund]:
        body = {
            "transaction": payment.reference,
            "amount": amount_kobo,
            "currency": payment.currency,
            "reference": refund_reference,
            "merchant_note": reason,
        }
        data = yield Request("POST", "/refund", self._headers, json=body)
        try:
            status = str(data["data"]["status"])
            return Refund(
                self.name,
                payment.reference,
                str(data["data"]["id"]),
                amount_kobo,
                {"processed": RefundStatus.SUCCESS, "failed": RefundStatus.FAILED}.get(
                    status, RefundStatus.PENDING
                ),
                status,
                raw=data,
            )
        except (KeyError, TypeError):
            raise self._malformed(data) from None

    def parse_webhook(self, payload: bytes, headers: Mapping[str, str]) -> WebhookEvent:
        if self._webhook_secrets:
            self._check_signature(payload, base.header(headers, "paystack-signature"))
        else:
            self._check_legacy_signature(payload, base.header(headers, "x-paystack-signature"))
        event = base.read_event(payload)
        data = event.get("data") or {}
        # Refund events carry the payment's reference under another name.
        reference = data.get("transaction_reference") or data.get("reference") or ""
        kind = str(event.get("event", ""))
        return WebhookEvent(self.name, kind, reference, kind == "charge.success", raw=event)

    def _check_signature(self, payload: bytes, value: str | None) -> None:
        """``t=<unix seconds>,v1=<key id>:<hex>``, with one v1 per live secret."""
        if not value:
            raise InvalidWebhook("Paystack-Signature header is missing")
        parts = [p.strip().partition("=") for p in value.split(",")]
        times = [v for k, _, v in parts if k == "t"]
        given = [v.partition(":")[2] for k, _, v in parts if k == "v1"]
        if len(times) != 1 or not re.fullmatch(r"[0-9]{1,12}", times[0]) or not given:
            raise InvalidWebhook("Paystack-Signature header is malformed")
        if abs(base.now() - int(times[0])) > self.webhook_tolerance:
            raise InvalidWebhook("Webhook timestamp is outside the allowed window")
        for secret in self._webhook_secrets:
            message = times[0].encode() + b"." + payload
            expected = hmac.new(secret.encode(), message, hashlib.sha512).hexdigest()
            for signature in given:
                if _HEX_SHA512.fullmatch(signature) and hmac.compare_digest(expected, signature):
                    return
        raise InvalidWebhook("Paystack signature does not match")

    def _check_legacy_signature(self, payload: bytes, value: str | None) -> None:
        expected = hmac.new(self._secret_key.encode(), payload, hashlib.sha512).hexdigest()
        if not value or not hmac.compare_digest(expected.encode(), value.encode()):
            raise InvalidWebhook("x-paystack-signature is missing or does not match")
