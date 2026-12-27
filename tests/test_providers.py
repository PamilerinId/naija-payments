import asyncio

import httpx
import pytest

from naija_payments import (
    ConfigurationError,
    Flutterwave,
    Monnify,
    PaymentNotFound,
    PaymentRefused,
    PaymentStatus,
    Paystack,
    ProviderError,
    ProviderUnavailable,
    RefundStatus,
)

from .helpers import (
    MONNIFY_KEY,
    MONNIFY_LOGIN,
    PAYSTACK_KEY,
    FakeProvider,
    flutterwave_tx,
    monnify,
    monnify_tx,
    paystack_tx,
)

ORDER = {
    "amount_kobo": 250050,
    "email": "ada@example.com",
    "reference": "ORD-1",
    "callback_url": "https://shop.ng/thanks",
}


def make(name, *replies):
    if name == "monnify":
        fake = FakeProvider(MONNIFY_LOGIN, *replies)
        keys = {"api_key": "MK_TEST_X", "secret_key": MONNIFY_KEY, "contract_code": "123"}
        return Monnify(**keys, **fake.clients), fake
    fake = FakeProvider(*replies)
    cls = {"paystack": Paystack, "flutterwave": Flutterwave}[name]
    return cls(secret_key=PAYSTACK_KEY, **fake.clients), fake


LINKS = {
    "paystack": {"status": True, "data": {"authorization_url": "https://pay"}},
    "flutterwave": {"status": "success", "data": {"link": "https://pay"}},
    "monnify": monnify({"checkoutUrl": "https://pay"}),
}
PAID = {"paystack": paystack_tx, "flutterwave": flutterwave_tx, "monnify": monnify_tx}
ALL = list(PAID)


@pytest.mark.parametrize("name", ALL)
def test_checkout_sends_each_provider_its_own_unit(name):
    provider, fake = make(name, LINKS[name])
    checkout = provider.create_checkout(**ORDER)
    assert (checkout.provider, checkout.payment_url) == (name, "https://pay")
    sent = {"paystack": 250050, "flutterwave": "2500.50", "monnify": 2500.5}[name]
    assert fake.body()["amount"] == sent


@pytest.mark.parametrize("name", ALL)
def test_sync_and_async_agree(name):
    sync = make(name, PAID[name]())[0].confirm_payment("ORD-1", expected_kobo=250050)
    provider, _ = make(name, PAID[name]())
    assert asyncio.run(provider.aconfirm_payment("ORD-1", expected_kobo=250050)) == sync
    assert sync.amount_kobo == 250050
    assert sync.status is PaymentStatus.SUCCESS


@pytest.mark.parametrize("name", ALL)
def test_underpayment_is_refused(name):
    provider, _ = make(name, PAID[name]())
    with pytest.raises(PaymentRefused) as e:
        provider.confirm_payment("ORD-1", expected_kobo=250051)
    assert e.value.reason == "underpaid"


@pytest.mark.parametrize("name", ALL)
def test_wrong_currency_is_refused(name):
    provider, _ = make(name, PAID[name](currency="GHS"))
    with pytest.raises(PaymentRefused, match="currency_mismatch"):
        provider.confirm_payment("ORD-1", expected_kobo=100)


@pytest.mark.parametrize("name", ALL)
def test_wrong_reference_is_refused(name):
    key = {"paystack": "reference", "flutterwave": "tx_ref", "monnify": "paymentReference"}[name]
    provider, _ = make(name, PAID[name](**{key: "SOMEONE-ELSE"}))
    with pytest.raises(PaymentRefused, match="reference_mismatch"):
        provider.confirm_payment("ORD-1", expected_kobo=100)


@pytest.mark.parametrize("name", ALL)
@pytest.mark.parametrize(
    "reply",
    [
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("down"),
        (503, {}),
        (429, {}),
        (200, "<html>proxy</html>"),
        (200, {"status": True, "requestSuccessful": True}),
    ],
)
def test_not_knowing_is_never_reported_as_failure(name, reply):
    if name == "flutterwave" and reply == (200, {"status": True, "requestSuccessful": True}):
        reply = (200, {"status": "success"})
    provider, _ = make(name, reply)
    with pytest.raises(ProviderUnavailable):
        provider.verify_payment("ORD-1")


@pytest.mark.parametrize("name", ALL)
def test_unknown_reference(name):
    message = {"message": "Transaction not found", "responseMessage": "Could not find it"}
    provider, _ = make(name, (404, message))
    with pytest.raises(PaymentNotFound):
        provider.verify_payment("ORD-1")


@pytest.mark.parametrize("name", ALL)
def test_unknown_status_stays_pending(name):
    key = "paymentStatus" if name == "monnify" else "status"
    provider, _ = make(name, PAID[name](**{key: "something-new"}))
    assert provider.verify_payment("ORD-1").status is PaymentStatus.PENDING


def test_rejection_is_a_provider_error():
    provider, _ = make("paystack", (401, {"status": False, "message": "Invalid key"}))
    with pytest.raises(ProviderError, match="Invalid key") as e:
        provider.create_checkout(**ORDER)
    assert not isinstance(e.value, ProviderUnavailable)


def test_bad_arguments_never_reach_the_network():
    provider, fake = make("paystack")
    for bad in (
        {"amount_kobo": 2500.5},
        {"amount_kobo": 0},
        {"reference": "ORD_1"},
        {"extra": {"amount": 1}},
    ):
        with pytest.raises(ConfigurationError):
            provider.create_checkout(**{**ORDER, **bad})
    assert fake.requests == []


def test_extra_reaches_the_provider():
    provider, fake = make("paystack", LINKS["paystack"])
    provider.create_checkout(**ORDER, extra={"subaccount": "ACCT_1"})
    assert fake.body()["subaccount"] == "ACCT_1"


def test_monnify_partial_payment_and_missing_amount():
    provider, _ = make("monnify", monnify_tx(paymentStatus="PARTIALLY_PAID"))
    with pytest.raises(PaymentRefused, match="underpaid"):
        provider.confirm_payment("ORD-1", expected_kobo=100)
    provider, _ = make("monnify", monnify_tx(paymentStatus="PENDING", amountPaid=None))
    assert provider.verify_payment("ORD-1").amount_kobo == 0


def test_monnify_token_is_reused_but_never_shared():
    provider, fake = make("monnify", monnify_tx(), monnify_tx())
    provider.verify_payment("ORD-1")
    provider.verify_payment("ORD-1")
    assert [r.url.path for r in fake.requests].count("/api/v1/auth/login") == 1
    other, other_fake = make("monnify", monnify_tx())
    other.verify_payment("ORD-1")
    assert other_fake.requests[0].url.path == "/api/v1/auth/login"


def test_monnify_picks_host_from_key():
    keys = {"secret_key": "s", "contract_code": "1"}
    assert "sandbox" in Monnify(api_key="MK_TEST_X", **keys).base_url
    assert "sandbox" not in Monnify(api_key="MK_PROD_X", **keys).base_url


REFUNDED = {
    "paystack": {"status": True, "data": {"id": 5, "status": "pending"}},
    "flutterwave": {"status": "success", "data": {"id": 5, "status": "completed"}},
    "monnify": monnify({"refundReference": "RF-1", "refundStatus": "IN_PROGRESS"}),
}


@pytest.mark.parametrize("name", ALL)
def test_partial_refund(name):
    provider, fake = make(name, PAID[name](), REFUNDED[name])
    payment = provider.verify_payment("ORD-1")
    refund = provider.refund_payment(payment, refund_reference="RF-000001", amount_kobo=100000)
    key = "refundAmount" if name == "monnify" else "amount"
    assert fake.body()[key] == (100000 if name == "paystack" else 1000)
    expected = RefundStatus.SUCCESS if name == "flutterwave" else RefundStatus.PENDING
    assert refund.status is expected
    with pytest.raises(ConfigurationError):
        provider.refund_payment(payment, refund_reference="RF-000002", amount_kobo=250051)


@pytest.mark.parametrize("name", ALL)
def test_credentials_stay_out_of_repr(name):
    provider, _ = make(name)
    assert PAYSTACK_KEY not in repr(provider) and MONNIFY_KEY not in repr(provider)
