"""Unit tests for `core/analyzer/masking.py` (SPEC-008 R4), one per PII shape plus determinism."""

from core.analyzer import masking


def test_mask_email_format_preserving() -> None:
    assert masking.mask_value("a@b.com") == "x@x.xxx"
    assert masking.mask_value("jane.doe@example.org") == "x@x.xxx"


def test_mask_digits_to_nine_letters_to_x() -> None:
    assert masking.mask_value("555-123-4567") == "999-999-9999"
    assert masking.mask_value("Jane Doe") == "xxxx xxx"


def test_mask_is_deterministic() -> None:
    assert masking.mask_value("+1 (415) 555-0100") == masking.mask_value("+1 (415) 555-0100")


def test_column_name_suggests_pii() -> None:
    assert masking.column_name_suggests_pii("email")
    assert masking.column_name_suggests_pii("customer_email")
    assert masking.column_name_suggests_pii("phone_number")
    assert masking.column_name_suggests_pii("shipping_address")
    assert not masking.column_name_suggests_pii("order_status")


def test_value_suggests_pii_email() -> None:
    assert masking.value_suggests_pii("a@b.com")
    assert not masking.value_suggests_pii("pending")


def test_value_suggests_pii_phone() -> None:
    assert masking.value_suggests_pii("+1-415-555-0199")


def test_value_suggests_pii_ip_address() -> None:
    assert masking.value_suggests_pii("192.168.1.1")


def test_value_suggests_pii_credit_card_luhn() -> None:
    # A real Luhn-valid test PAN (widely published as a test number, not a live card).
    assert masking.value_suggests_pii("4111 1111 1111 1111")
    # Same shape, Luhn-invalid: not flagged by value shape alone.
    assert not masking.value_suggests_pii("4111 1111 1111 1112")


def test_value_suggests_pii_iban() -> None:
    assert masking.value_suggests_pii("GB29NWBK60161331926819")


def test_is_pii_like_by_name_even_with_no_samples() -> None:
    assert masking.is_pii_like("email", [])
    assert not masking.is_pii_like("status", [])


def test_is_pii_like_by_sample_shape() -> None:
    # shape detection requires the whole value to look like an email, not substring containment
    assert masking.is_pii_like("notes", ["contact me at a@b.com"]) is False
    assert masking.is_pii_like("contact", ["a@b.com", "c@d.org"])


def test_value_suggests_secret_vendor_token_prefixes() -> None:
    assert masking.value_suggests_secret("AKIAIOSFODNN7EXAMPLE")
    assert masking.value_suggests_secret("ghp_abcdefghijklmnopqrstuvwxyz0123456789")
    assert masking.value_suggests_secret("sk_live_51H8xyzABCDEFGHIJKLMNOP")
    assert masking.value_suggests_secret("xoxb-123456789012-abcdefghijklmnop")
    assert not masking.value_suggests_secret("pending")


def test_value_suggests_secret_jwt_and_pem() -> None:
    jwt = (
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
        "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    )
    assert masking.value_suggests_secret(jwt)
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow...\n-----END RSA PRIVATE KEY-----"
    assert masking.value_suggests_secret(pem)


def test_secret_shaped_value_is_pii_like_and_gets_masked() -> None:
    """A secret can land in any column, regardless of its name - shape alone is enough to mask
    it, since this guardrail must never depend on the column being named "secret"/"token"."""
    token = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
    assert masking.is_pii_like("notes", [token])
    assert masking.mask_value(token) != token
