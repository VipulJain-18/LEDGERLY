"""Unit tests for INR Decimal-to-paise conversion and Indian currency formatting."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.money import (
    format_inr,
    paise_to_rupees,
    parse_decimal_units,
    rupees_to_paise,
)


def test_rupees_to_paise_exact_decimal_conversion():
    assert rupees_to_paise("1234.56") == 123456
    assert rupees_to_paise("1,23,456.78") == 12345678
    assert rupees_to_paise("₹ 500") == 50000
    assert rupees_to_paise(Decimal("99.95")) == 9995
    assert rupees_to_paise("0", allow_zero=True) == 0
    assert rupees_to_paise("-250.25", allow_negative=True) == -25025


def test_rupees_to_paise_rejects_floats_and_invalid_values():
    with pytest.raises(TypeError):
        rupees_to_paise(12.34)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        rupees_to_paise("0")

    with pytest.raises(ValueError):
        rupees_to_paise("-10")

    with pytest.raises(ValueError):
        rupees_to_paise("not-a-number")


def test_paise_to_rupees_and_format_inr():
    assert paise_to_rupees(123456) == "1234.56"
    assert format_inr(123456) == "₹1,234.56"
    assert format_inr(10000000) == "₹1,00,000.00"
    assert format_inr(123456789) == "₹12,34,567.89"
    assert format_inr(-50000) == "-₹500.00"
    assert format_inr(50000, show_plus=True) == "+₹500.00"


def test_parse_decimal_units():
    assert parse_decimal_units("10.5000") == "10.5"
    assert parse_decimal_units("0") == "0"
    with pytest.raises(ValueError):
        parse_decimal_units("-1")
    with pytest.raises(ValueError):
        parse_decimal_units("0", allow_zero=False)
