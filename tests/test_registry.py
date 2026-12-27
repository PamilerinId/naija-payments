import asyncio
from decimal import Decimal

import httpx
import pytest

from naija_payments import (
    ConfigurationError,
    Flutterwave,
    Payments,
    Paystack,
    ProviderError,
    ProviderUnavailable,
    create_provider,
    naira,
    registry,
    to_naira,
)

from .helpers import FakeProvider
from .test_providers import LINKS, ORDER


def both(first, second):
    a, b = FakeProvider(first), FakeProvider(second)
    providers = [Paystack(secret_key="a", **a.clients), Flutterwave(secret_key="b", **b.clients)]
    return Payments(providers), b


def test_checkout_falls_back_when_a_provider_is_down():
    payments, _ = both(httpx.ConnectError("down"), LINKS["flutterwave"])
    assert payments.create_checkout(**ORDER).provider == "flutterwave"
    payments, _ = both((502, {}), LINKS["flutterwave"])
    assert asyncio.run(payments.acreate_checkout(**ORDER)).provider == "flutterwave"


def test_no_fallback_on_a_considered_no():
    payments, second = both((400, {"status": False, "message": "bad email"}), None)
    with pytest.raises(ProviderError, match="bad email"):
        payments.create_checkout(**ORDER)
    assert second.requests == []


def test_naming_a_provider_turns_fallback_off():
    payments, second = both((502, {}), None)
    with pytest.raises(ProviderUnavailable):
        payments.create_checkout(**ORDER, provider="paystack")
    assert second.requests == []


def test_all_down():
    payments, _ = both((502, {}), (502, {}))
    with pytest.raises(ProviderUnavailable, match="flutterwave"):
        payments.create_checkout(**ORDER)


def test_from_env():
    payments = Payments.from_env("Paystack", env={"PAYSTACK_SECRET_KEY": "sk"})
    assert payments["PAYSTACK"].name == "paystack"
    with pytest.raises(ConfigurationError, match="MONNIFY_CONTRACT_CODE"):
        Payments.from_env("monnify", env={"MONNIFY_API_KEY": "a", "MONNIFY_SECRET_KEY": "b"})
    with pytest.raises(ConfigurationError, match="not configured"):
        payments["monnify"]


def test_third_party_plugins(monkeypatch):
    class Remita(Paystack):
        name = "remita"

    class Entry:
        value = "x:Remita"

        def load(self):
            return Remita

    def fake(group, name):
        return [Entry()] if name == "remita" else []

    monkeypatch.setattr(registry, "entry_points", fake)
    assert create_provider("remita", secret_key="k").name == "remita"
    with pytest.raises(ConfigurationError, match="Unknown"):
        create_provider("nope")


def test_money():
    assert naira("1.15") == 115
    assert naira(2500) == 250000
    assert to_naira(250050) == Decimal("2500.50")
    for bad in ("1.001", "abc", "NaN", "Infinity"):
        with pytest.raises(ValueError):
            naira(bad)
    with pytest.raises(TypeError):
        naira(1.15)
