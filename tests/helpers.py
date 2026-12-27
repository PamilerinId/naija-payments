import json

import httpx

PAYSTACK_KEY = "sk_test_abc"
WHSEC = "whsec_test_123"
FLW_HASH = "my-secret-hash"
MONNIFY_KEY = "monnify-secret"


class FakeProvider:
    """Answers HTTP calls from a list, and records what was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        status, body = reply if isinstance(reply, tuple) else (200, reply)
        content = body if isinstance(body, str) else json.dumps(body)
        return httpx.Response(status, text=content)

    def body(self, index=-1):
        return json.loads(self.requests[index].content)

    @property
    def clients(self):
        transport = httpx.MockTransport(self)
        return {
            "client": httpx.Client(transport=transport),
            "async_client": httpx.AsyncClient(transport=transport),
        }


def paystack_tx(**over):
    tx = {"id": 1, "reference": "ORD-1", "status": "success", "amount": 250050, "currency": "NGN"}
    return {"status": True, "message": "ok", "data": {**tx, **over}}


def flutterwave_tx(**over):
    tx = {"id": 9, "tx_ref": "ORD-1", "status": "successful", "amount": 2500.5, "currency": "NGN"}
    return {"status": "success", "message": "ok", "data": {**tx, **over}}


def monnify(body):
    return {"requestSuccessful": True, "responseMessage": "success", "responseBody": body}


MONNIFY_LOGIN = monnify({"accessToken": "tok", "expiresIn": 3600})


def monnify_tx(**over):
    tx = {
        "transactionReference": "MNFY|1",
        "paymentReference": "ORD-1",
        "paymentStatus": "PAID",
        "amountPaid": "2500.50",
        "currency": "NGN",
    }
    return monnify({**tx, **over})
