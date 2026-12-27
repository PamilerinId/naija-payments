"""A complete payment flow: checkout, webhook, and crediting exactly once.

    pip install "fastapi[standard]" "naija-payments @ git+https://github.com/PamilerinId/naija-payments"
    export PAYSTACK_SECRET_KEY=sk_test_...
    fastapi dev examples/fastapi_app.py

SQLite keeps this runnable. The two rules carry over to any database:
flip pending -> paid with a conditional UPDATE, and credit in the SAME transaction.
"""

import os
import sqlite3
import uuid
from contextlib import closing

from fastapi import FastAPI, HTTPException, Request

from naija_payments import (
    InvalidWebhook,
    PaymentRefused,
    Payments,
    ProviderUnavailable,
    naira,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS wallets (email TEXT PRIMARY KEY, balance_kobo INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS orders (
    reference TEXT PRIMARY KEY, provider TEXT, email TEXT NOT NULL,
    amount_kobo INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
);
"""


def create_app(payments: Payments, database: str, public_url: str) -> FastAPI:
    app = FastAPI()

    def connect() -> sqlite3.Connection:
        db = sqlite3.connect(database)
        db.row_factory = sqlite3.Row
        return db

    with closing(connect()) as db:
        db.executescript(SCHEMA)

    @app.post("/top-up")
    async def top_up(email: str, amount_naira: str) -> dict[str, str]:
        try:
            amount = naira(amount_naira)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        reference = f"TOPUP-{uuid.uuid4().hex}"
        # Save the order BEFORE calling the provider, so no webhook can beat it.
        with closing(connect()) as db, db:
            db.execute(
                "INSERT INTO orders (reference, email, amount_kobo) VALUES (?, ?, ?)",
                (reference, email, amount),
            )
        checkout = await payments.acreate_checkout(
            amount_kobo=amount,
            email=email,
            reference=reference,
            callback_url=f"{public_url}/thanks",
        )
        with closing(connect()) as db, db:
            db.execute(
                "UPDATE orders SET provider = ? WHERE reference = ?",
                (checkout.provider, reference),
            )
        return {"payment_url": checkout.payment_url, "reference": reference}

    @app.post("/webhooks/{provider}")
    async def webhook(provider: str, request: Request) -> dict[str, str]:
        try:
            # The RAW body. Parsing and re-dumping the JSON breaks the signature.
            event = payments.parse_webhook(provider, await request.body(), request.headers)
        except InvalidWebhook:
            raise HTTPException(401, "Invalid webhook") from None
        if not event.is_payment_success:
            return {"status": "ignored"}
        return {"status": await settle(provider, event.reference)}

    async def settle(provider: str, reference: str) -> str:
        with closing(connect()) as db:
            order = db.execute("SELECT * FROM orders WHERE reference = ?", (reference,)).fetchone()
        if order is None or order["provider"] != provider:
            return "unknown"
        try:
            # Compare against OUR amount, never one from the webhook or browser.
            await payments.aconfirm_payment(provider, reference, expected_kobo=order["amount_kobo"])
        except PaymentRefused as e:
            return e.reason  # asking again gives the same answer, so answer 200
        except ProviderUnavailable:
            raise HTTPException(503, "Try again") from None  # the provider will redeliver

        with closing(connect()) as db, db:  # one transaction
            claimed = db.execute(
                "UPDATE orders SET status = 'paid' WHERE reference = ? AND status = 'pending'",
                (reference,),
            )
            if claimed.rowcount == 0:
                return "already_paid"
            db.execute(
                "INSERT INTO wallets VALUES (?, ?) ON CONFLICT (email) "
                "DO UPDATE SET balance_kobo = balance_kobo + excluded.balance_kobo",
                (order["email"], order["amount_kobo"]),
            )
        return "paid"

    return app


if os.environ.get("PAYSTACK_SECRET_KEY"):
    app = create_app(
        Payments.from_env("paystack"),
        "payments.sqlite3",
        os.environ.get("PUBLIC_URL", "http://localhost:8000"),
    )
