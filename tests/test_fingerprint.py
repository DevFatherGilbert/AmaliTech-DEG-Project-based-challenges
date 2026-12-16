"""Unit tests for payload normalization and SHA-256 fingerprinting."""

from decimal import Decimal

from app.utils.fingerprint import (
    compute_payload_fingerprint,
    normalize_amount,
    normalize_currency,
)


def test_normalize_currency_strips_and_uppercases() -> None:
    assert normalize_currency(" ghs ") == "GHS"
    assert normalize_currency("usd") == "USD"


def test_normalize_amount_quantizes_to_two_decimals() -> None:
    assert normalize_amount(100) == Decimal("100.00")
    assert normalize_amount(100.5) == Decimal("100.50")
    assert normalize_amount("100.00") == Decimal("100.00")


def test_fingerprint_is_deterministic_across_equivalent_inputs() -> None:
    fp1 = compute_payload_fingerprint({"amount": 100, "currency": "ghs"})
    fp2 = compute_payload_fingerprint(
        {"amount": Decimal("100.00"), "currency": " GHS "}
    )
    fp3 = compute_payload_fingerprint({"amount": 100.0, "currency": "GHS"})

    assert len(fp1) == 64
    assert fp1 == fp2 == fp3


def test_fingerprint_differs_for_different_amounts_or_currencies() -> None:
    base = compute_payload_fingerprint({"amount": 100, "currency": "GHS"})
    diff_amount = compute_payload_fingerprint({"amount": 500, "currency": "GHS"})
    diff_currency = compute_payload_fingerprint({"amount": 100, "currency": "USD"})

    assert base != diff_amount
    assert base != diff_currency


def test_full_payload_fingerprint_ignores_json_key_order_and_checks_all_values() -> None:
    payload_a = {
        "amount": 5000,
        "currency": "RWF",
        "account": "12345",
    }
    payload_b = {
        "account": "12345",
        "currency": "RWF",
        "amount": 5000,
    }

    fingerprint = compute_payload_fingerprint(payload_a)
    assert fingerprint == compute_payload_fingerprint(payload_b)
    assert fingerprint != compute_payload_fingerprint({**payload_b, "amount": 5001})
    assert fingerprint != compute_payload_fingerprint({**payload_b, "currency": "USD"})
    assert fingerprint != compute_payload_fingerprint({**payload_b, "account": "54321"})
