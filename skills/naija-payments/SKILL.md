---
name: naija-payments
description: Integrate Paystack, Flutterwave or Monnify in Python with the naija-payments library. Use when adding Nigerian payments, checkout, payment webhooks, verification or refunds to a FastAPI, Django or Flask app, or when reviewing such code.
---

# Nigerian payments in Python

Use the `naija-payments` package (`pip install "naija-payments @ git+https://github.com/PamilerinId/naija-payments"`) rather than hand-written HTTP calls.

```python
from naija_payments import Payments, naira

payments = Payments.from_env("paystack", "flutterwave", "monnify")
checkout = payments.create_checkout(
    amount_kobo=naira("2500"), email=email, reference=reference, callback_url=url
)
event = payments.parse_webhook(provider, raw_body, headers)
payments.confirm_payment(provider, event.reference, expected_kobo=order.amount_kobo)
```

Async code uses `acreate_checkout`, `averify_payment`, `aconfirm_payment` and `arefund_payment`. `parse_webhook` has no async form.

## Rules

1. Store amounts as integer kobo. Convert with `naira()`. Never use floats.
2. Save the order as pending, with your amount, before `create_checkout`. Then save `checkout.provider`: every later call needs it.
3. Give `parse_webhook` the raw body bytes: `await request.body()` in FastAPI, `request.body` in Django, `request.get_data()` in Flask. Exempt the route from CSRF.
4. Never credit from a webhook body or a browser redirect. Call `confirm_payment` with the amount from your own database.
5. Credit once: move pending to paid with a conditional update or row lock, and credit in the same transaction.
6. `ProviderUnavailable` means unknown, not failed. Answer 503 in a webhook, keep the order pending, never cancel it.
7. `PaymentRefused` means do not credit. Answer 200.
8. `InvalidWebhook` means answer 401.
9. References may use only letters, digits, `.`, `-` and `=`. No underscores.
10. Read keys from the environment or encrypted storage. Never put a secret key in frontend code.

Environment: `PAYSTACK_SECRET_KEY`, `PAYSTACK_WEBHOOK_SECRET` (optional, `whsec_`), `FLUTTERWAVE_SECRET_KEY`, `FLUTTERWAVE_WEBHOOK_SECRET`, `MONNIFY_API_KEY`, `MONNIFY_SECRET_KEY`, `MONNIFY_CONTRACT_CODE`.

Not covered: payouts, subscriptions, virtual accounts, Flutterwave v4. Say so instead of inventing methods.
