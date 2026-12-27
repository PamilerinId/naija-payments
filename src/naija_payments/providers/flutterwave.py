"""Flutterwave v3 (Standard checkout). https://developer.flutterwave.com/v3.0/docs"""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from typing import Any

from .. import base
from ..base import Flow, PaymentProvider, Request
from ..errors import ConfigurationError, InvalidWebhook
from ..money import to_naira
from ..types import Payment, PaymentStatus, Refund, RefundStatus, WebhookEvent

_STATUS = {"successful": PaymentStatus.SUCCESS, "failed": PaymentStatus.FAILED}


class Flutterwave(PaymentProvider):
    """
    v3 does not sign the webhook body. ``verif-hash`` is just your own secret
    hash sent back, so it proves who sent the request and nothing about what is
    in it. Always ``confirm_payment`` before crediting.
    """

    name = "flutterwave"
    env = {"secret_key": "FLUTTERWAVE_SECRET_KEY"}
    optional_env = {"webhook_secret": "FLUTTERWAVE_WEBHOOK_SECRET"}
    base_url = "https://api.flutterwave.com/v3"

    def __init__(self, *, secret_key: str, webhook_secret: str | None = None, **kwargs: Any):
        super().__init__(**kwargs)
        if not secret_key:
            raise ConfigurationError("Flutterwave needs secret_key")
        self._webhook_secret = webhook_secret
        self._headers = {"Authorization": f"Bearer {secret_key}"}

    @staticmethod
    def _succeeded(data: Mapping[str, Any]) -> bool:
        return data.get("status") == "success"

    def _checkout(self, **c: Any) -> Flow[tuple[Request, Any]]:
        yield from ()
        customer = {"email": c["email"]}
        if c["customer_name"]:
            customer["name"] = c["customer_name"]
        body: dict[str, Any] = {
            "tx_ref": c["reference"],
            "amount": str(to_naira(c["amount_kobo"])),  # naira, not kobo
            "currency": c["currency"],
            "redirect_url": c["callback_url"],
            "customer": customer,
            "meta": dict(c["metadata"]),
        }
        if c["description"]:
            body["customizations"] = {"title": "Payment", "description": c["description"]}
        return Request("POST", "/payments", self._headers, json=body), lambda d: d["data"]["link"]

    def _verify(self, reference: str) -> Flow[Payment]:
        data = yield Request(
            "GET",
            "/transactions/verify_by_reference",
            self._headers,
            params={"tx_ref": reference},
            not_found_ok=True,
        )
        try:
            tx = data["data"]
            return Payment(
                provider=self.name,
                reference=tx["tx_ref"],
                provider_id=str(tx["id"]),
                status=_STATUS.get(tx["status"], PaymentStatus.PENDING),
                amount_kobo=self._kobo(tx["amount"]),
                currency=tx["currency"],
                raw_status=tx["status"],
                paid_at=tx.get("created_at"),
                channel=tx.get("payment_type"),
                raw=data,
            )
        except (KeyError, TypeError):
            raise self._malformed(data) from None

    def _refund(
        self, payment: Payment, amount_kobo: int, refund_reference: str, reason: str
    ) -> Flow[Refund]:
        # v3 takes no refund reference of ours, so keep it in the comment.
        body = {
            "amount": float(to_naira(amount_kobo)),
            "comments": f"{reason} [{refund_reference}]",
        }
        path = f"/transactions/{payment.provider_id}/refund"
        data = yield Request("POST", path, self._headers, json=body)
        try:
            status = str(data["data"]["status"])
            done = status.lower().startswith("completed")
            failed = status.lower() == "failed"
            return Refund(
                self.name,
                payment.reference,
                str(data["data"]["id"]),
                amount_kobo,
                RefundStatus.SUCCESS
                if done
                else RefundStatus.FAILED
                if failed
                else RefundStatus.PENDING,
                status,
                raw=data,
            )
        except (KeyError, TypeError):
            raise self._malformed(data) from None

    def parse_webhook(self, payload: bytes, headers: Mapping[str, str]) -> WebhookEvent:
        if not self._webhook_secret:
            raise ConfigurationError("Set webhook_secret to your Flutterwave secret hash")
        given = base.header(headers, "verif-hash")
        if not given:
            if base.header(headers, "flutterwave-signature"):
                raise InvalidWebhook("This is a Flutterwave v4 webhook; only v3 is supported")
            raise InvalidWebhook("verif-hash header is missing")
        if not hmac.compare_digest(self._webhook_secret.encode(), given.encode()):
            raise InvalidWebhook("verif-hash does not match")
        event = base.read_event(payload)
        data = event.get("data") or {}
        kind = str(event.get("event", ""))
        paid = kind == "charge.completed" and data.get("status") == "successful"
        return WebhookEvent(self.name, kind, data.get("tx_ref") or "", paid, raw=event)
