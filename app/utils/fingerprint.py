"""Canonical payload normalization and SHA-256 request fingerprinting."""

import hashlib
import json
from decimal import Decimal
from typing import Any


def normalize_currency(currency: str) -> str:
    """Normalize a currency code to uppercase trimmed form."""
    return currency.strip().upper()


def normalize_amount(amount: Decimal | int | float | str) -> Decimal:
    """Normalize a monetary amount to two decimal places."""
    return Decimal(str(amount)).quantize(Decimal("0.01"))


def compute_payload_fingerprint(payload: dict[str, Any]) -> str:
    """Compute a SHA-256 digest from canonical JSON for the complete request payload."""
    canonical_payload = dict(payload)
    if "amount" in canonical_payload:
        canonical_payload["amount"] = str(normalize_amount(canonical_payload["amount"]))
    if "currency" in canonical_payload:
        canonical_payload["currency"] = normalize_currency(canonical_payload["currency"])

    serialized = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
