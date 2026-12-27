# Recipes

The [FastAPI example](../examples/fastapi_app.py) is a complete, tested app. These show the same webhook elsewhere. They assume an `Order` with `reference`, `provider`, `amount_kobo` and `status`.

## Django

```python
from django.db import transaction
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from naija_payments import InvalidWebhook, PaymentRefused, Payments, ProviderUnavailable

payments = Payments.from_env("paystack", "flutterwave", "monnify")


@csrf_exempt
@require_POST
def payment_webhook(request, provider):
    try:
        event = payments.parse_webhook(provider, request.body, request.headers)
    except InvalidWebhook:
        return HttpResponse(status=401)
    if not event.is_payment_success:
        return HttpResponse(status=200)

    order = Order.objects.filter(reference=event.reference, provider=provider).first()
    if order is None:
        return HttpResponse(status=200)
    try:
        payments.confirm_payment(provider, order.reference, expected_kobo=order.amount_kobo)
    except PaymentRefused:
        return HttpResponse(status=200)
    except ProviderUnavailable:
        return HttpResponse(status=503)

    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status == "pending":
            order.status = "paid"
            order.save(update_fields=["status"])
            credit_customer(order)  # same transaction
    return HttpResponse(status=200)
```

## Flask

The body is the only difference: use `request.get_data()`, not `request.json`.

```python
@app.post("/webhooks/<provider>")
def payment_webhook(provider):
    event = payments.parse_webhook(provider, request.get_data(), request.headers)
    ...
```

## When the webhook never comes

Webhooks get lost. Run a job every few minutes over orders still `pending` after ten minutes, call `confirm_payment` with the same settle function as the webhook, and leave the order alone on `ProviderUnavailable`. Only expire an order when the provider has answered and `PaymentRefused.payment.status` is `failed`, or when it is still pending after your own deadline.

## Reuse connections

By default each call opens a connection. In a busy app, pass your own client:

```python
import httpx
from naija_payments import Paystack

paystack = Paystack(secret_key=KEY, async_client=httpx.AsyncClient(timeout=30))
```

You own a client that you pass in, so close it when the app stops.
