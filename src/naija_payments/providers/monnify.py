"""Monnify, by Moniepoint. https://developers.monnify.com"""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Mapping
from typing import Any

from .. import base
from ..base import Flow, PaymentProvider, Request
from ..errors import ConfigurationError, InvalidWebhook
from ..money import to_naira
from ..types import Payment, PaymentStatus, Refund, RefundStatus, WebhookEvent

_STATUS = {
    "PAID": PaymentStatus.SUCCESS,
    "OVERPAID": PaymentStatus.SUCCESS,
    "PARTIALLY_PAID": PaymentStatus.PARTIAL,
    "FAILED": PaymentStatus.FAILED,
    "EXPIRED": PaymentStatus.FAILED,
    "CANCELLED": PaymentStatus.FAILED,
    "REVERSED": PaymentStatus.REVERSED,
}


class Monnify(PaymentProvider):
    """
    Test keys start with ``MK_TEST_`` and pick the sandbox automatically.

    Monnify's sandbox does not sign webhooks. To test against it, pass
    ``allow_unsigned_sandbox=True``; it is refused with live keys.
    """

    name = "monnify"
    env = {
        "api_key": "MONNIFY_API_KEY",
        "secret_key": "MONNIFY_SECRET_KEY",
        "contract_code": "MONNIFY_CONTRACT_CODE",
    }

    def __init__(
        self,
        *,
        api_key: str,
        secret_key: str,
        contract_code: str,
        sandbox: bool | None = None,
        allow_unsigned_sandbox: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        if not (api_key and secret_key and contract_code):
            raise ConfigurationError("Monnify needs api_key, secret_key and contract_code")
        self.sandbox = api_key.startswith("MK_TEST_") if sandbox is None else sandbox
        if allow_unsigned_sandbox and not self.sandbox:
            raise ConfigurationError("allow_unsigned_sandbox only works with the sandbox")
        self.base_url = "https://sandbox.monnify.com" if self.sandbox else "https://api.monnify.com"
        self._basic = base64.b64encode(f"{api_key}:{secret_key}".encode()).decode()
        self._secret_key = secret_key
        self._contract_code = contract_code
        self._allow_unsigned = allow_unsigned_sandbox
        # Kept per instance: in a multi-tenant app a shared token would let one
        # tenant act on another tenant's account.
        self._token: tuple[str, float] | None = None

    @staticmethod
    def _succeeded(data: Mapping[str, Any]) -> bool:
        return data.get("requestSuccessful") is True

    def _auth(self) -> Flow[dict[str, str]]:
        if self._token is None or base.now() >= self._token[1]:
            data = yield Request(
                "POST", "/api/v1/auth/login", {"Authorization": f"Basic {self._basic}"}
            )
            try:
                reply = data["responseBody"]
                expires = base.now() + int(reply.get("expiresIn", 0)) - 60
                self._token = (reply["accessToken"], expires)
            except (KeyError, TypeError):
                raise self._malformed(None) from None  # keep the token out of the error
        return {"Authorization": f"Bearer {self._token[0]}"}

    def _checkout(self, **c: Any) -> Flow[tuple[Request, Any]]:
        headers = yield from self._auth()
        body: dict[str, Any] = {
            "amount": float(to_naira(c["amount_kobo"])),  # naira, not kobo
            "customerEmail": c["email"],
            "customerName": c["customer_name"] or c["email"],
            "paymentReference": c["reference"],
            "paymentDescription": c["description"] or c["reference"],
            "currencyCode": c["currency"],
            "contractCode": self._contract_code,
            "redirectUrl": c["callback_url"],
        }
        if c["metadata"]:
            body["metaData"] = dict(c["metadata"])
        request = Request(
            "POST", "/api/v1/merchant/transactions/init-transaction", headers, json=body
        )
        return request, lambda d: d["responseBody"]["checkoutUrl"]

    def _verify(self, reference: str) -> Flow[Payment]:
        headers = yield from self._auth()
        data = yield Request(
            "GET",
            "/api/v2/merchant/transactions/query",
            headers,
            params={"paymentReference": reference},
            not_found_ok=True,
        )
        try:
            tx = data["responseBody"]
            paid = tx.get("amountPaid")  # absent or null until money arrives
            return Payment(
                provider=self.name,
                reference=tx["paymentReference"],
                provider_id=tx["transactionReference"],
                status=_STATUS.get(tx["paymentStatus"], PaymentStatus.PENDING),
                amount_kobo=self._kobo(0 if paid is None else paid),
                currency=tx.get("currency") or tx["currencyCode"],
                raw_status=tx["paymentStatus"],
                paid_at=tx.get("paidOn"),
                channel=tx.get("paymentMethod"),
                raw=data,
            )
        except (KeyError, TypeError):
            raise self._malformed(data) from None

    def _refund(
        self, payment: Payment, amount_kobo: int, refund_reference: str, reason: str
    ) -> Flow[Refund]:
        headers = yield from self._auth()
        body = {
            "transactionReference": payment.provider_id,
            "refundReference": refund_reference,
            "refundAmount": float(to_naira(amount_kobo)),
            "refundReason": reason[:64],  # Monnify's limits
            "customerNote": reason[:16],
        }
        data = yield Request("POST", "/api/v1/refunds/initiate-refund", headers, json=body)
        try:
            status = str(data["responseBody"]["refundStatus"])
            return Refund(
                self.name,
                payment.reference,
                str(data["responseBody"]["refundReference"]),
                amount_kobo,
                {"COMPLETED": RefundStatus.SUCCESS, "FAILED": RefundStatus.FAILED}.get(
                    status, RefundStatus.PENDING
                ),
                status,
                raw=data,
            )
        except (KeyError, TypeError):
            raise self._malformed(data) from None

    def parse_webhook(self, payload: bytes, headers: Mapping[str, str]) -> WebhookEvent:
        """HMAC-SHA512 of the raw body, keyed with the secret key.

        Monnify's prose describes SHA-512(secret + body). Its code samples and its
        published test hash are HMAC; tests/test_webhooks.py checks that hash.
        """
        given = base.header(headers, "monnify-signature")
        signed = given is not None
        if given is not None:
            expected = hmac.new(self._secret_key.encode(), payload, hashlib.sha512).hexdigest()
            if not hmac.compare_digest(expected.encode(), given.lower().encode()):
                raise InvalidWebhook("monnify-signature does not match")
        elif not self._allow_unsigned:
            raise InvalidWebhook("monnify-signature header is missing")
        event = base.read_event(payload)
        data = event.get("eventData") or {}
        kind = str(event.get("eventType", ""))
        reference = data.get("paymentReference") or data.get("reference") or ""
        paid = kind == "SUCCESSFUL_TRANSACTION"
        return WebhookEvent(self.name, kind, reference, paid, signed=signed, raw=event)
