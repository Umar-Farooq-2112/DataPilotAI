"""PII detection and format-preserving masking (SPEC-008 R4).

A column is judged "PII-like" from its name or from the shape of its sampled values (email,
phone, person name, address, postal code, national id, credit card via Luhn, IBAN, IP address,
date of birth, or password/token/secret terms). Masking is deterministic and format-preserving:
digits become `9`, letters become `x`, an email's local part and domain label collapse to a single
`x`/`9` run each but the `@` and the first dot of the domain (its TLD) are kept, e.g.
`a@b.com` -> `x@x.xxx`. Masked values never let the original value be recovered, and the same
input always masks to the same output (no randomness), so repeated samples stay consistent within
one report. Raw sample values that feed this function must never be logged by the caller.
"""

from __future__ import annotations

import re

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[+()\-.\s\d]{7,20}$")
_IPV4_RE = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$")
_IBAN_RE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$")
_CARD_RE = re.compile(r"^[\d\s-]{12,24}$")

_PII_NAME_HINTS = (
    "email",
    "e_mail",
    "phone",
    "mobile",
    "telephone",
    "address",
    "street",
    "city",
    "postal",
    "zip",
    "zipcode",
    "ssn",
    "national_id",
    "passport",
    "first_name",
    "last_name",
    "full_name",
    "surname",
    "given_name",
    "customer_name",
    "contact_name",
    "dob",
    "date_of_birth",
    "birth_date",
    "password",
    "token",
    "secret",
    "card_number",
    "credit_card",
    "iban",
    "ip_address",
)


def column_name_suggests_pii(column_name: str) -> bool:
    name = column_name.lower()
    return any(hint in name for hint in _PII_NAME_HINTS)


def _luhn_valid(digits: str) -> bool:
    if not digits.isdigit() or len(digits) < 12:
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def value_suggests_pii(value: str) -> bool:
    """Best-effort shape detection on one sample value (R4)."""
    text = value.strip()
    if not text:
        return False
    if _EMAIL_RE.match(text):
        return True
    if _IPV4_RE.match(text):
        return True
    if _IBAN_RE.match(text.replace(" ", "")):
        return True
    digits_only = re.sub(r"[\s\-()+.]", "", text)
    if _CARD_RE.match(text):
        # Card-shaped (12-19 digits, spaces/hyphens allowed): only a Luhn-valid number counts as
        # PII by shape; a Luhn-invalid card-length digit string isn't claimed as a phone number
        # either (its length is outside typical phone lengths once grouping chars are stripped).
        return _luhn_valid(digits_only)
    if _PHONE_RE.match(text) and 7 <= len(digits_only) <= 15 and digits_only.isdigit():
        return True
    return False


def is_pii_like(column_name: str, sample_values: list[str]) -> bool:
    """A column is PII-like if its name hints at it, or at least one sample value's shape does
    (R4). An empty sample never makes a column PII-like by shape alone."""
    if column_name_suggests_pii(column_name):
        return True
    return any(value_suggests_pii(v) for v in sample_values if v)


def mask_value(value: str) -> str:
    """Format-preserving, deterministic masking (R4): digits -> `9`, letters -> `x`, every other
    character (punctuation, whitespace, `@`, `.`) is kept as-is, EXCEPT an email's local part and
    domain label are each collapsed to one masked character so `a@b.com` -> `x@x.xxx` rather than
    `x@x.xxx` char-for-char (which happens to coincide here, but collapsing avoids leaking the
    original length of long local-parts/domains)."""
    if _EMAIL_RE.match(value.strip()):
        return _mask_email(value.strip())
    return _mask_generic(value)


def _mask_char(ch: str) -> str:
    if ch.isdigit():
        return "9"
    if ch.isalpha():
        return "x"
    return ch


def _mask_generic(value: str) -> str:
    return "".join(_mask_char(ch) for ch in value)


def _mask_email(value: str) -> str:
    local, _, domain = value.partition("@")
    domain_name, _, tld = domain.rpartition(".")
    masked_local = "x" if local else ""
    masked_domain = "x" if domain_name else ""
    masked_tld = "".join("x" if ch.isalpha() else "9" if ch.isdigit() else ch for ch in tld)
    if domain_name:
        return f"{masked_local}@{masked_domain}.{masked_tld}"
    return f"{masked_local}@{masked_tld}"


__all__ = [
    "column_name_suggests_pii",
    "value_suggests_pii",
    "is_pii_like",
    "mask_value",
]
