"""The FastAPI example is documentation people will copy, so it is tested."""

import json
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from examples.fastapi_app import create_app
from naija_payments import Payments, Paystack

from .helpers import PAYSTACK_KEY, FakeProvider, paystack_tx
from .test_providers import LINKS
from .test_webhooks import sha512


@pytest.fixture
def shop(tmp_path):
    fake = FakeProvider(LINKS["paystack"])
    path = str(tmp_path / "db.sqlite3")
    payments = Payments([Paystack(secret_key=PAYSTACK_KEY, **fake.clients)])
    client = TestClient(create_app(payments, path, "https://shop.ng"))
    params = {"email": "ada@example.com", "amount_naira": "2500.50"}
    reference = client.post("/top-up", params=params).json()["reference"]

    def deliver(*replies, signature=None):
        fake.replies = list(replies)
        body = json.dumps({"event": "charge.success", "data": {"reference": reference}}).encode()
        headers = {"x-paystack-signature": signature or sha512(PAYSTACK_KEY, body)}
        return client.post("/webhooks/paystack", content=body, headers=headers)

    def balance():
        with sqlite3.connect(path) as db:
            row = db.execute("SELECT balance_kobo FROM wallets").fetchone()
        return row[0] if row else 0

    return reference, deliver, balance


def test_credits_exactly_once(shop):
    reference, deliver, balance = shop
    paid = paystack_tx(reference=reference)
    assert deliver(paid).json() == {"status": "paid"}
    assert deliver(paid).json() == {"status": "already_paid"}
    assert balance() == 250050


def test_underpaid_is_not_credited(shop):
    reference, deliver, balance = shop
    reply = deliver(paystack_tx(reference=reference, amount=5000))
    assert (reply.status_code, reply.json()) == (200, {"status": "underpaid"})
    assert balance() == 0


def test_timeout_asks_for_redelivery_then_credits(shop):
    reference, deliver, balance = shop
    assert deliver(httpx.ReadTimeout("slow")).status_code == 503
    assert balance() == 0
    assert deliver(paystack_tx(reference=reference)).json() == {"status": "paid"}


def test_forged_webhook(shop):
    _, deliver, balance = shop
    assert deliver(signature="0" * 128).status_code == 401
    assert balance() == 0
