"""Finding providers by name, and using several at once."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from importlib.metadata import entry_points
from typing import Any

from .base import PaymentProvider
from .errors import ConfigurationError, ProviderUnavailable
from .providers import Flutterwave, Monnify, Paystack
from .types import Checkout, Payment, Refund, WebhookEvent

ENTRY_POINT_GROUP = "naija_payments.providers"
_BUILT_IN: dict[str, type[PaymentProvider]] = {p.name: p for p in (Paystack, Flutterwave, Monnify)}


def provider_class(name: str) -> type[PaymentProvider]:
    """Look up a provider: built in, or from an installed plugin package.

    Built-in names win, so a plugin cannot quietly replace Paystack.
    """
    name = name.lower()
    if name in _BUILT_IN:
        return _BUILT_IN[name]
    for entry in entry_points(group=ENTRY_POINT_GROUP, name=name):
        cls = entry.load()
        if isinstance(cls, type) and issubclass(cls, PaymentProvider):
            return cls
        raise ConfigurationError(f"Plugin {entry.value} is not a PaymentProvider")
    raise ConfigurationError(f"Unknown payment provider: {name}")


def create_provider(name: str, **credentials: Any) -> PaymentProvider:
    """Build a provider from stored credentials, e.g. one tenant's row in your database."""
    return provider_class(name)(**credentials)


def provider_from_env(name: str, env: Mapping[str, str] | None = None) -> PaymentProvider:
    env = os.environ if env is None else env
    cls = provider_class(name)
    missing = [var for var in cls.env.values() if not env.get(var)]
    if missing:
        raise ConfigurationError(f"{name} needs {', '.join(missing)}")
    wanted = {**cls.env, **cls.optional_env}
    credentials: dict[str, Any] = {arg: env[var] for arg, var in wanted.items() if env.get(var)}
    return cls(**credentials)


class Payments:
    """Several providers behind one object.

    ``create_checkout`` tries them in order, moving on only when one is
    unavailable. Everything after that needs the provider that took the payment,
    so store ``checkout.provider`` with the order.
    """

    def __init__(self, providers: Iterable[PaymentProvider]) -> None:
        self._providers = {p.name: p for p in providers}
        if not self._providers:
            raise ConfigurationError("Configure at least one provider")

    @classmethod
    def from_env(cls, *names: str, env: Mapping[str, str] | None = None) -> Payments:
        """``Payments.from_env("paystack", "monnify")``, in order of preference."""
        return cls(provider_from_env(n, env) for n in names)

    def __getitem__(self, name: str) -> PaymentProvider:
        try:
            return self._providers[name.lower()]
        except KeyError:
            raise ConfigurationError(f"{name} is not configured") from None

    def _candidates(self, provider: str | None) -> list[PaymentProvider]:
        return [self[provider]] if provider else list(self._providers.values())

    def create_checkout(
        self,
        *,
        provider: str | None = None,
        extra: Mapping[str, Mapping[str, Any]] | None = None,
        **kwargs: Any,
    ) -> Checkout:
        """Start a payment. ``extra`` is keyed by provider name here."""
        failure: ProviderUnavailable | None = None
        for p in self._candidates(provider):
            try:
                return p.create_checkout(extra=(extra or {}).get(p.name), **kwargs)
            except ProviderUnavailable as e:
                # Safe to move on: the customer never received this link.
                failure = e
        assert failure is not None
        raise failure

    async def acreate_checkout(
        self,
        *,
        provider: str | None = None,
        extra: Mapping[str, Mapping[str, Any]] | None = None,
        **kwargs: Any,
    ) -> Checkout:
        failure: ProviderUnavailable | None = None
        for p in self._candidates(provider):
            try:
                return await p.acreate_checkout(extra=(extra or {}).get(p.name), **kwargs)
            except ProviderUnavailable as e:
                failure = e
        assert failure is not None
        raise failure

    def verify_payment(self, provider: str, reference: str) -> Payment:
        return self[provider].verify_payment(reference)

    async def averify_payment(self, provider: str, reference: str) -> Payment:
        return await self[provider].averify_payment(reference)

    def confirm_payment(self, provider: str, reference: str, **kwargs: Any) -> Payment:
        return self[provider].confirm_payment(reference, **kwargs)

    async def aconfirm_payment(self, provider: str, reference: str, **kwargs: Any) -> Payment:
        return await self[provider].aconfirm_payment(reference, **kwargs)

    def refund_payment(self, payment: Payment, **kwargs: Any) -> Refund:
        return self[payment.provider].refund_payment(payment, **kwargs)

    async def arefund_payment(self, payment: Payment, **kwargs: Any) -> Refund:
        return await self[payment.provider].arefund_payment(payment, **kwargs)

    def parse_webhook(
        self, provider: str, payload: bytes, headers: Mapping[str, str]
    ) -> WebhookEvent:
        return self[provider].parse_webhook(payload, headers)
