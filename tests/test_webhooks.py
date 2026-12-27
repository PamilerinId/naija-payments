import hashlib
import hmac
import json
import time

import pytest

from naija_payments import ConfigurationError, Flutterwave, InvalidWebhook, Monnify, Paystack

from .helpers import FLW_HASH, MONNIFY_KEY, PAYSTACK_KEY, WHSEC

CHARGE = json.dumps(
    {"event": "charge.success", "data": {"reference": "ORD-1", "status": "success"}}
).encode()


def sha512(key, body):
    return hmac.new(key.encode(), body, hashlib.sha512).hexdigest()


def signed(secret=WHSEC, body=CHARGE, at=None):
    t = str(int(at if at is not None else time.time()))
    return f"t={t},v1=whk_1:{sha512(secret, t.encode() + b'.' + body)}"


def test_paystack_current_signature():
    provider = Paystack(secret_key=PAYSTACK_KEY, webhook_secret=WHSEC)
    event = provider.parse_webhook(CHARGE, {"Paystack-Signature": signed()})
    assert (event.reference, event.is_payment_success) == ("ORD-1", True)


def test_paystack_rotation_accepts_either_secret():
    provider = Paystack(secret_key=PAYSTACK_KEY, webhook_secret=["whsec_new", WHSEC])
    provider.parse_webhook(CHARGE, {"paystack-signature": signed()})
    two = signed("whsec_other") + "," + signed().split(",")[1]
    provider.parse_webhook(CHARGE, {"paystack-signature": two})


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "garbage",
        "t=1",
        "v1=whk_1:aa",
        signed("whsec_wrong"),
        signed(at=time.time() - 3600),
        signed(at=time.time() + 3600),
        signed(body=b"{}"),
        signed() + ",t=1",
        "t=" + "9" * 5000 + ",v1=whk_1:aa",
        "t=1,v1=whk_1:é",
    ],
)
def test_paystack_rejects(value):
    provider = Paystack(secret_key=PAYSTACK_KEY, webhook_secret=WHSEC)
    with pytest.raises(InvalidWebhook):
        provider.parse_webhook(CHARGE, {"paystack-signature": value} if value is not None else {})


def test_paystack_legacy_signature_only_without_webhook_secret():
    headers = {"x-paystack-signature": sha512(PAYSTACK_KEY, CHARGE)}
    assert Paystack(secret_key=PAYSTACK_KEY).parse_webhook(CHARGE, headers).is_payment_success
    strict = Paystack(secret_key=PAYSTACK_KEY, webhook_secret=WHSEC)
    with pytest.raises(InvalidWebhook):
        strict.parse_webhook(CHARGE, headers)
    with pytest.raises(InvalidWebhook):
        Paystack(secret_key=PAYSTACK_KEY).parse_webhook(CHARGE, {"x-paystack-signature": "é"})


def test_paystack_secret_key_is_not_a_webhook_secret():
    with pytest.raises(ConfigurationError, match="whsec_"):
        Paystack(secret_key=PAYSTACK_KEY, webhook_secret=PAYSTACK_KEY)


def test_flutterwave():
    provider = Flutterwave(secret_key="k", webhook_secret=FLW_HASH)
    body = json.dumps(
        {"event": "charge.completed", "data": {"tx_ref": "ORD-1", "status": "successful"}}
    ).encode()
    event = provider.parse_webhook(body, {"verif-hash": FLW_HASH})
    assert (event.reference, event.is_payment_success) == ("ORD-1", True)
    failed = body.replace(b"successful", b"failed")
    assert not provider.parse_webhook(failed, {"verif-hash": FLW_HASH}).is_payment_success
    for headers in ({}, {"verif-hash": "nope"}, {"flutterwave-signature": "x"}):
        with pytest.raises(InvalidWebhook):
            provider.parse_webhook(body, headers)
    with pytest.raises(ConfigurationError):
        Flutterwave(secret_key="k").parse_webhook(body, {"verif-hash": ""})


# Monnify's own published example: https://developers.monnify.com/docs/webhooks
SAMPLE_SECRET = "91MUDL9N6U3BQRXBQ2PJ9M0PW4J22M1Y"
SAMPLE_HASH = (
    "f04fb635e04d71648bd3cc7999003da6861483342c856d05ddfa9b2dafacb873"
    "b0de1d0f8f67405d0010b4348b721c49fa171d317972618debba6b638aedcd3c"
)
SAMPLE_BODY = (
    b'{"eventData":{"product":{"reference":"111222333","type":"OFFLINE_PAYMENT_AGENT"},'
    b'"transactionReference":"MNFY|76|20211117154810|000001",'
    b'"paymentReference":"0.01462001097368737","paidOn":"17/11/2021 3:48:10 PM",'
    b'"paymentDescription":"Mockaroo Jesse","metaData":{},"destinationAccountInformation":{},'
    b'"paymentSourceInformation":{},"amountPaid":78000,"totalPayable":78000,'
    b'"offlineProductInformation":{"code":"41470","type":"DYNAMIC"},"cardDetails":{},'
    b'"paymentMethod":"CASH","currency":"NGN","settlementAmount":77600,"paymentStatus":"PAID",'
    b'"customer":{"name":"Mockaroo Jesse","email":"111222333@ZZAMZ4WT4Y3E.monnify"}},'
    b'"eventType":"SUCCESSFUL_TRANSACTION"}'
)


def test_monnify_matches_the_published_hash():
    provider = Monnify(api_key="MK_PROD_X", secret_key=SAMPLE_SECRET, contract_code="1")
    event = provider.parse_webhook(SAMPLE_BODY, {"Monnify-Signature": SAMPLE_HASH})
    assert event.is_payment_success and event.signed
    assert event.reference == "0.01462001097368737"


def test_monnify_rejects_bad_and_missing_signatures():
    provider = Monnify(api_key="MK_PROD_X", secret_key=MONNIFY_KEY, contract_code="1")
    concatenated = hashlib.sha512(MONNIFY_KEY.encode() + SAMPLE_BODY).hexdigest()
    for headers in ({}, {"monnify-signature": ""}, {"monnify-signature": concatenated}):
        with pytest.raises(InvalidWebhook):
            provider.parse_webhook(SAMPLE_BODY, headers)


def test_monnify_unsigned_is_sandbox_only_and_opt_in():
    keys = {"secret_key": MONNIFY_KEY, "contract_code": "1"}
    with pytest.raises(InvalidWebhook):
        Monnify(api_key="MK_TEST_X", **keys).parse_webhook(SAMPLE_BODY, {})
    relaxed = Monnify(api_key="MK_TEST_X", allow_unsigned_sandbox=True, **keys)
    assert relaxed.parse_webhook(SAMPLE_BODY, {}).signed is False
    with pytest.raises(InvalidWebhook):
        relaxed.parse_webhook(SAMPLE_BODY, {"monnify-signature": "bad"})
    with pytest.raises(ConfigurationError):
        Monnify(api_key="MK_PROD_X", allow_unsigned_sandbox=True, **keys)
