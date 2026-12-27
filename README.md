![naija-payments: threads for Paystack, Flutterwave and Monnify woven into one cloth marked with a naira sign](https://raw.githubusercontent.com/PamilerinId/naija-payments/main/docs/art/hero.svg)

# naija-payments

One Python interface for **Paystack**, **Flutterwave** and **Monnify**: checkout, verification, webhooks and refunds. Sync and async, fully typed, one dependency (`httpx`).

```bash
pip install "naija-payments @ git+https://github.com/PamilerinId/naija-payments"
```

> **Early release.** The tests use simulated provider replies. Run [`examples/smoke_test.py`](https://github.com/PamilerinId/naija-payments/blob/main/examples/smoke_test.py) with your own test keys before going live. A PyPI release is next.

```python
from naija_payments import Payments, naira

payments = Payments.from_env("paystack", "monnify")  # in order of preference

checkout = payments.create_checkout(
    amount_kobo=naira("2500.50"),
    email="ada@example.com",
    reference="ORDER-1001",
    callback_url="https://shop.ng/thanks",
)
# Save checkout.provider with the order, then redirect to checkout.payment_url
```

If Paystack is down, the customer gets a Monnify link instead.

When the webhook arrives:

```python
event = payments.parse_webhook("paystack", raw_body, headers)  # raises InvalidWebhook

if event.is_payment_success:
    payments.confirm_payment("paystack", event.reference, expected_kobo=order.amount_kobo)
    # No exception? The money is real, in naira, and enough. Credit the order.
```

Every network call has an async twin with an `a` in front: `acreate_checkout`, `aconfirm_payment`, `averify_payment`, `arefund_payment`.

## Why not just call the APIs?

Because these three providers disagree about almost everything:

| | Paystack | Flutterwave v3 | Monnify |
|---|---|---|---|
| Amounts | kobo | naira | naira |
| "It worked" | `success` | `successful` | `PAID` |
| Webhook check | HMAC with a `whsec_` secret and timestamp, or the older one with your secret key | your secret hash sent back, body **not signed** | HMAC with your secret key, **unsigned in sandbox** |
| API login | secret key | secret key | short-lived token |

And because the expensive bugs are the same in every integration:

- **A timeout is not a failed payment.** `ProviderUnavailable` means "we could not ask". It is never reported as failed, so you never cancel an order somebody paid for.
- **Signed is not verified.** A genuine webhook can still be for ₦50 on a ₦5,000 order. `confirm_payment` checks status, reference, currency and amount with the provider.
- **Money is integer kobo.** `int(1.15 * 100)` is `114` in Python. Floats are refused.
- **Paystack changed its webhook signature.** The old `x-paystack-signature` is deprecated and stops arriving if you delete your secret key. Both are supported; set `PAYSTACK_WEBHOOK_SECRET` to use the new one.

## The one part you must write

![A webhook passes three checks. Not signed: InvalidWebhook, answer 401. Provider cannot be asked: ProviderUnavailable, answer 503 to retry. Payment is not right: PaymentRefused, answer 200 without crediting. Otherwise credit it once, in the same transaction.](https://raw.githubusercontent.com/PamilerinId/naija-payments/main/docs/art/flow.svg)

Providers deliver webhooks more than once, sometimes at the same moment. Only your database can make sure you credit once:

1. Save the order as `pending` **before** creating the checkout.
2. Move it to `paid` with a conditional update (`... WHERE status = 'pending'`) or a row lock.
3. Credit the customer **in the same transaction**.

[`examples/fastapi_app.py`](https://github.com/PamilerinId/naija-payments/blob/main/examples/fastapi_app.py) does all three and is covered by the test suite. For Django and Flask, see [docs/recipes.md](https://github.com/PamilerinId/naija-payments/blob/main/docs/recipes.md).

## Errors

| Exception | Meaning | In a webhook, answer |
|---|---|---|
| `InvalidWebhook` | Forged, stale or malformed | 401 |
| `ProviderUnavailable` | Outcome unknown; ask again later | 503, so it is redelivered |
| `PaymentRefused` | Do not credit. See `.reason` | 200 |
| `PaymentNotFound` | No such reference at the provider | 200, and look into it |
| `ProviderError` | The provider rejected the request | 500, and look into it |
| `ConfigurationError` | Wrong keys or arguments | fix it |

All of them inherit from `PaymentError`.

## Configuration

| Provider | Required | Optional |
|---|---|---|
| Paystack | `PAYSTACK_SECRET_KEY` | `PAYSTACK_WEBHOOK_SECRET` (starts with `whsec_`) |
| Flutterwave | `FLUTTERWAVE_SECRET_KEY` | `FLUTTERWAVE_WEBHOOK_SECRET` (your secret hash; needed for webhooks) |
| Monnify | `MONNIFY_API_KEY`, `MONNIFY_SECRET_KEY`, `MONNIFY_CONTRACT_CODE` | |

**Many merchants in one app?** Build a provider per tenant from your own encrypted storage:

```python
from naija_payments import create_provider

provider = create_provider(row.provider, **decrypt(row.credentials))
```

Nothing is shared between instances, including Monnify's access token.

**Provider-only features** such as Paystack subaccounts go through `extra`:

```python
payments.create_checkout(..., extra={"paystack": {"subaccount": "ACCT_xxx"}})
```

## Refunds

```python
payment = payments.verify_payment("paystack", "ORDER-1001")
payments.refund_payment(payment, refund_reference="REFUND-1001", amount_kobo=naira(500))
```

Leave out `amount_kobo` to refund everything. Refunds are never retried for you: after `ProviderUnavailable`, check the dashboard first.

## Using an AI coding assistant?

This repo is also a Claude Code plugin that teaches the assistant these rules:

```
/plugin marketplace add PamilerinId/naija-payments
/plugin install naija-payments@naija-payments
```

## Scope

Version 0.1 covers one-off NGN-style checkouts. Not yet: payouts, subscriptions, virtual accounts, and Flutterwave v4. Remita, Squad, Kora or another provider can ship as its own package: see [docs/adding-a-provider.md](https://github.com/PamilerinId/naija-payments/blob/main/docs/adding-a-provider.md).

This is an independent project, not affiliated with Paystack, Flutterwave or Monnify. MIT licensed. Built by [Pamilerin Idowu](https://pamilerin.com).
