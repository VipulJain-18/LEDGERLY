"""Exact INR currency and Decimal parsing helpers using integer paise."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def rupees_to_paise(
    value: str | int | Decimal,
    *,
    allow_zero: bool = False,
    allow_negative: bool = False,
) -> int:
    """Convert rupee text/Decimal to exact integer paise without floating-point arithmetic."""
    if isinstance(value, float):
        raise TypeError("Float inputs are not permitted for currency conversion; use str or Decimal.")

    if isinstance(value, Decimal):
        raw_decimal = value
    else:
        cleaned = str(value).strip().replace(",", "").replace("₹", "").strip()
        if not cleaned:
            raise ValueError("Amount is required.")
        try:
            raw_decimal = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid rupee amount: {value!r}") from exc

    if not raw_decimal.is_finite():
        raise ValueError("Amount must be a finite number.")

    quantized = raw_decimal.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if not allow_negative and quantized < 0:
        raise ValueError("Amount cannot be negative.")
    if not allow_zero and quantized == 0:
        raise ValueError("Amount must be greater than zero.")

    return int(quantized * 100)


def paise_to_rupees(value: int) -> str:
    """Format integer paise as a plain 2-decimal rupee string (e.g., '1234.56')."""
    amount = Decimal(int(value)) / Decimal(100)
    return f"{amount:.2f}"


def _group_indian_digits(digits: str) -> str:
    """Apply Indian numbering grouping (e.g., 1234567 -> 12,34,567)."""
    if len(digits) <= 3:
        return digits
    last_three = digits[-3:]
    leading = digits[:-3]
    groups: list[str] = []
    while len(leading) > 2:
        groups.append(leading[-2:])
        leading = leading[:-2]
    if leading:
        groups.append(leading)
    groups.reverse()
    return f"{','.join(groups)},{last_three}"


def format_inr(
    paise: int,
    *,
    include_symbol: bool = True,
    show_plus: bool = False,
) -> str:
    """Format integer paise in Indian rupee notation (e.g., '₹1,23,456.78')."""
    value = int(paise)
    sign = ""
    if value < 0:
        sign = "-"
        value = -value
    elif show_plus and value > 0:
        sign = "+"

    whole = value // 100
    frac = value % 100
    grouped = _group_indian_digits(str(whole))
    symbol = "₹" if include_symbol else ""
    return f"{sign}{symbol}{grouped}.{frac:02d}"


def parse_decimal_units(value: str | int | Decimal, *, allow_zero: bool = True) -> str:
    """Parse and normalize investment unit quantities as an exact Decimal string."""
    if isinstance(value, float):
        raise TypeError("Float inputs are not permitted for unit quantities.")
    cleaned = str(value).strip().replace(",", "")
    if not cleaned:
        if allow_zero:
            return "0"
        raise ValueError("Units cannot be empty.")
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid unit quantity: {value!r}") from exc

    if not dec.is_finite() or dec < 0:
        raise ValueError("Units must be a non-negative finite number.")
    if not allow_zero and dec == 0:
        raise ValueError("Units must be greater than zero.")

    normalized = dec.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
