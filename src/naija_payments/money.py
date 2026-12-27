"""Money is integer kobo everywhere. Naira exists only at the edges."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from .errors import ConfigurationError


def naira(amount: int | str | Decimal) -> int:
    """Convert naira to integer kobo: ``naira("2500.50") == 250050``.

    Floats are refused (``int(1.15 * 100)`` is 114), and so are fractions of a
    kobo, because silently rounding somebody's money is worse than an error.
    """
    if isinstance(amount, (float, bool)):
        raise TypeError("Pass naira as int, str or Decimal, not float")
    try:
        kobo = Decimal(amount) * 100
    except InvalidOperation:
        raise ValueError(f"Not an amount: {amount!r}") from None
    if not kobo.is_finite() or kobo != kobo.to_integral_value():
        raise ValueError(f"Not a whole number of kobo: {amount!r}")
    return int(kobo)


def to_naira(kobo: int) -> Decimal:
    """Convert integer kobo to naira: ``to_naira(250050) == Decimal("2500.50")``."""
    return (Decimal(kobo) / 100).quantize(Decimal("0.01"))


def check_kobo(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError("Amounts are integer kobo. Use naira('2500') to convert.")
    if value <= 0:
        raise ConfigurationError("Amount must be greater than zero")
    return value
