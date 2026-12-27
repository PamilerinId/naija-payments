# Adding a provider

Subclass `PaymentProvider` and implement `_succeeded`, `_checkout`, `_verify`, `_refund` and `parse_webhook`. The simplest one to copy is [`flutterwave.py`](../src/naija_payments/providers/flutterwave.py).

The methods are generators: they `yield` a `Request` and get the decoded JSON back. The base class runs them for both sync and async, and turns timeouts, 429s, 5xxs and unreadable replies into `ProviderUnavailable`.

```python
def _verify(self, reference):
    data = yield Request("GET", f"/payments/{reference}", self._headers, not_found_ok=True)
    ...
    return Payment(...)
```

Rules:

1. Return kobo. Use `self._kobo(value)` for naira, or `self._kobo(value, minor=True)` for kobo.
2. Map a status you do not recognise to `PENDING`, never `FAILED`.
3. Check the signature over the raw bytes, with `hmac.compare_digest`, before parsing.
4. Never put credentials in an error or a `repr`.

## Ship it as your own package

Register it as an entry point and `create_provider("remita", ...)` finds it once installed:

```toml
[project.entry-points."naija_payments.providers"]
remita = "naija_payments_remita:Remita"
```

Built-in names cannot be replaced by a plugin.
