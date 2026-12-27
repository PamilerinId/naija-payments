"""The provider contract.

Each provider writes its logic once, as small generators that yield a
``Request`` and receive the decoded JSON. The sync and async public methods
drive the same generators, so the two can never drift apart.
"""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Generator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, TypeVar

import httpx

from .errors import (
    ConfigurationError,
    InvalidWebhook,
    PaymentNotFound,
    PaymentRefused,
    ProviderError,
    ProviderUnavailable,
)
from .money import check_kobo
from .types import Checkout, Payment, PaymentStatus, Refund, WebhookEvent

T = TypeVar("T")


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    headers: Mapping[str, str] = field(repr=False, default_factory=dict)
    params: Mapping[str, str] | None = None
    json: Mapping[str, Any] | None = None
    not_found_ok: bool = False  # a 404 here means "no such payment"


Flow = Generator[Request, dict[str, Any], T]

# Paystack's rule, applied to every provider so a reference works on any of them.
_REFERENCE = re.compile(r"[A-Za-z0-9.=-]{1,100}")
_NOT_FOUND = re.compile(r"not found|no transaction|could not find|does not exist", re.I)


class PaymentProvider(ABC):
    """Subclass this to add a provider. See docs/adding-a-provider.md."""

    name: ClassVar[str]
    env: ClassVar[Mapping[str, str]]  # constructor argument -> environment variable
    optional_env: ClassVar[Mapping[str, str]] = {}
    base_url: str

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        async_client: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._client = client
        self._async_client = async_client
        self._timeout = timeout

    def __repr__(self) -> str:  # never print credentials
        return f"<{type(self).__name__} {self.base_url}>"

    # -- what a provider implements ------------------------------------------

    @abstractmethod
    def _checkout(
        self,
        *,
        amount_kobo: int,
        email: str,
        reference: str,
        callback_url: str,
        currency: str,
        customer_name: str | None,
        description: str | None,
        metadata: Mapping[str, Any],
    ) -> Flow[tuple[Request, Any]]:
        """Build the checkout. Yield any auth requests, return (request, parser)."""

    @abstractmethod
    def _verify(self, reference: str) -> Flow[Payment]: ...

    @abstractmethod
    def _refund(
        self, payment: Payment, amount_kobo: int, refund_reference: str, reason: str
    ) -> Flow[Refund]: ...

    @abstractmethod
    def parse_webhook(self, payload: bytes, headers: Mapping[str, str]) -> WebhookEvent:
        """Check the signature over the RAW body, then normalize the event."""

    # -- public API, sync ----------------------------------------------------

    def create_checkout(self, **kwargs: Any) -> Checkout:
        """Start a payment and get the URL to send the customer to.

        Arguments: ``amount_kobo``, ``email``, ``reference``, ``callback_url``, and
        optionally ``currency`` (NGN), ``customer_name``, ``description``,
        ``metadata`` and ``extra`` (fields passed straight to this provider, such
        as Paystack's ``subaccount``).
        """
        return self._run(self._checkout_flow(**kwargs))

    def verify_payment(self, reference: str) -> Payment:
        """Ask the provider what happened to a payment."""
        return self._run(self._verify(reference))

    def confirm_payment(
        self, reference: str, *, expected_kobo: int, currency: str = "NGN"
    ) -> Payment:
        """The one call to make before giving value.

        Verifies with the provider, then checks status, reference, currency and
        amount. Raises ``PaymentRefused`` if it must not be credited, and
        ``ProviderUnavailable`` if the provider could not be asked. An
        overpayment is accepted: compare ``payment.amount_kobo`` yourself.
        """
        return check_payment(
            self.verify_payment(reference), reference, check_kobo(expected_kobo), currency
        )

    def refund_payment(self, payment: Payment, **kwargs: Any) -> Refund:
        """Refund a verified payment: ``refund_reference``, optional ``amount_kobo``, ``reason``.

        Never retried automatically. After ``ProviderUnavailable``, check the
        provider's dashboard before trying again, or you may refund twice.
        """
        return self._run(self._refund_flow(payment, **kwargs))

    # -- public API, async ---------------------------------------------------

    async def acreate_checkout(self, **kwargs: Any) -> Checkout:
        return await self._arun(self._checkout_flow(**kwargs))

    async def averify_payment(self, reference: str) -> Payment:
        return await self._arun(self._verify(reference))

    async def aconfirm_payment(
        self, reference: str, *, expected_kobo: int, currency: str = "NGN"
    ) -> Payment:
        return check_payment(
            await self.averify_payment(reference), reference, check_kobo(expected_kobo), currency
        )

    async def arefund_payment(self, payment: Payment, **kwargs: Any) -> Refund:
        return await self._arun(self._refund_flow(payment, **kwargs))

    # -- shared flows --------------------------------------------------------

    def _checkout_flow(
        self,
        *,
        amount_kobo: int,
        email: str,
        reference: str,
        callback_url: str,
        currency: str = "NGN",
        customer_name: str | None = None,
        description: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> Flow[Checkout]:
        check_kobo(amount_kobo)
        if not _REFERENCE.fullmatch(reference):
            raise ConfigurationError(
                "Reference may only use letters, digits, '.', '-' and '=' (max 100). "
                "Paystack rejects anything else, including underscores."
            )
        request, parse = yield from self._checkout(
            amount_kobo=amount_kobo,
            email=email,
            reference=reference,
            callback_url=callback_url,
            currency=currency,
            customer_name=customer_name,
            description=description,
            metadata=metadata or {},
        )
        body = dict(request.json or {})
        clash = body.keys() & (extra or {}).keys()
        if clash:
            raise ConfigurationError(f"extra cannot override {', '.join(sorted(clash))}")
        body.update(extra or {})
        data = yield Request(request.method, request.path, request.headers, json=body)
        try:
            return Checkout(self.name, reference, parse(data), raw=data)
        except (KeyError, TypeError):
            raise self._malformed(data) from None

    def _refund_flow(
        self,
        payment: Payment,
        *,
        refund_reference: str,
        amount_kobo: int | None = None,
        reason: str = "Customer refund",
    ) -> Flow[Refund]:
        if payment.provider != self.name:
            raise ConfigurationError(f"{payment.provider} payment passed to {self.name}")
        amount = payment.amount_kobo if amount_kobo is None else check_kobo(amount_kobo)
        if amount > payment.amount_kobo:
            raise ConfigurationError("Refund is larger than the payment")
        return (yield from self._refund(payment, amount, refund_reference, reason))

    # -- drivers -------------------------------------------------------------

    def _run(self, flow: Flow[T]) -> T:
        client = self._client or httpx.Client(timeout=self._timeout)
        try:
            request = next(flow)
            while True:
                try:
                    response = client.request(**self._http_args(request))
                except httpx.HTTPError as e:
                    raise self._unreachable(e) from e
                request = flow.send(self._decode(request, response))
        except StopIteration as done:
            return done.value  # type: ignore[no-any-return]
        finally:
            if client is not self._client:
                client.close()

    async def _arun(self, flow: Flow[T]) -> T:
        client = self._async_client or httpx.AsyncClient(timeout=self._timeout)
        try:
            request = next(flow)
            while True:
                try:
                    response = await client.request(**self._http_args(request))
                except httpx.HTTPError as e:
                    raise self._unreachable(e) from e
                request = flow.send(self._decode(request, response))
        except StopIteration as done:
            return done.value  # type: ignore[no-any-return]
        finally:
            if client is not self._async_client:
                await client.aclose()

    def _http_args(self, request: Request) -> dict[str, Any]:
        return {
            "method": request.method,
            "url": self.base_url + request.path,
            "headers": dict(request.headers),
            "params": request.params,
            "json": request.json,
        }

    def _decode(self, request: Request, response: httpx.Response) -> dict[str, Any]:
        code = response.status_code
        if code == 429 or code >= 500:
            raise ProviderUnavailable(f"HTTP {code}", provider=self.name, status_code=code)
        try:
            # Decimal, not float: these numbers are money.
            data = json.loads(response.content, parse_float=Decimal)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            # A proxy or captive page answered, not the provider.
            raise ProviderUnavailable("reply was not JSON", provider=self.name, status_code=code)
        if code >= 400 or not self._succeeded(data):
            message = str(data.get("message") or data.get("responseMessage") or f"HTTP {code}")
            missing = request.not_found_ok and (code == 404 or _NOT_FOUND.search(message))
            error = PaymentNotFound if missing else ProviderError
            raise error(message, provider=self.name, status_code=code, response=data)
        return data

    @staticmethod
    @abstractmethod
    def _succeeded(data: Mapping[str, Any]) -> bool:
        """Whether the reply envelope says the API call worked."""

    def _unreachable(self, e: httpx.HTTPError) -> ProviderUnavailable:
        return ProviderUnavailable(type(e).__name__, provider=self.name)

    def _malformed(self, data: Any) -> ProviderUnavailable:
        # We cannot read the answer, so we do not know the outcome.
        return ProviderUnavailable("unexpected reply shape", provider=self.name, response=data)

    def _kobo(self, value: Any, *, minor: bool = False) -> int:
        """Read a provider amount as kobo. ``minor`` if the wire is already kobo."""
        try:
            amount = Decimal(str(value)) * (1 if minor else 100)
        except InvalidOperation:
            raise self._malformed({"amount": value}) from None
        if not amount.is_finite() or amount != amount.to_integral_value():
            raise self._malformed({"amount": value})
        return int(amount)


def check_payment(
    payment: Payment, reference: str, expected_kobo: int, currency: str = "NGN"
) -> Payment:
    if payment.reference != reference:
        raise PaymentRefused("reference_mismatch", payment)
    if payment.status is PaymentStatus.PARTIAL:
        raise PaymentRefused("underpaid", payment)
    if payment.status is not PaymentStatus.SUCCESS:
        raise PaymentRefused("not_successful", payment)
    if payment.currency.upper() != currency.upper():
        raise PaymentRefused("currency_mismatch", payment)
    if payment.amount_kobo < expected_kobo:
        raise PaymentRefused("underpaid", payment)
    return payment


def read_event(payload: bytes) -> dict[str, Any]:
    try:
        event = json.loads(payload, parse_float=Decimal)
    except ValueError:
        raise InvalidWebhook("Body is not JSON") from None
    if not isinstance(event, dict):
        raise InvalidWebhook("Body is not a JSON object")
    return event


def header(headers: Mapping[str, str], name: str) -> str | None:
    """Case-insensitive lookup, so any framework's headers (or a dict) work."""
    for key, value in headers.items():
        if key.lower() == name:
            return value.strip()
    return None


def now() -> float:
    return time.time()
