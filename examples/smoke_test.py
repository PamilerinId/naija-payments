"""Check your TEST keys against the real sandboxes. No money moves.

    PAYSTACK_SECRET_KEY=sk_test_... python examples/smoke_test.py

Tries every provider whose keys are set: starts a N100 checkout, then verifies
it and expects "not paid yet".
"""

import os
import sys
import uuid

from naija_payments import (
    ConfigurationError,
    PaymentError,
    PaymentNotFound,
    PaymentStatus,
    naira,
    provider_from_env,
)

LIVE = {
    "PAYSTACK_SECRET_KEY": "sk_live_",
    "FLUTTERWAVE_SECRET_KEY": "FLWSECK-",
    "MONNIFY_API_KEY": "MK_PROD_",
}


def main() -> int:
    for var, prefix in LIVE.items():
        if os.environ.get(var, "").startswith(prefix):
            print(f"{var} is a LIVE key. Use a test key.")
            return 1
    tried = failed = 0
    for name in ("paystack", "flutterwave", "monnify"):
        try:
            provider = provider_from_env(name)
        except ConfigurationError as e:
            print(f"skip {name}: {e}")
            continue
        tried += 1
        reference = f"SMOKE-{uuid.uuid4().hex[:12]}"
        try:
            checkout = provider.create_checkout(
                amount_kobo=naira(100),
                email="test@example.com",
                reference=reference,
                callback_url="https://example.com/thanks",
            )
            try:
                status = provider.verify_payment(reference).status
            except PaymentNotFound:
                status = PaymentStatus.PENDING  # some providers only list it once opened
            if status is not PaymentStatus.PENDING:
                raise PaymentError(f"expected pending, got {status}")
            print(f"ok   {name}: {checkout.payment_url}")
        except PaymentError as e:
            failed += 1
            print(f"FAIL {name}: {e}")
    return 1 if failed or not tried else 0


if __name__ == "__main__":
    sys.exit(main())
