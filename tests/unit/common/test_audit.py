from core.common.audit import mask_sensitive_details


def test_masks_top_level_sensitive_keys() -> None:
    result = mask_sensitive_details({"password": "x", "username": "bob"})
    assert result == {"password": "***", "username": "bob"}


def test_masks_nested_sensitive_keys() -> None:
    result = mask_sensitive_details({"nested": {"api_key": "y", "note": "fine"}})
    assert result == {"nested": {"api_key": "***", "note": "fine"}}


def test_masks_case_insensitively() -> None:
    result = mask_sensitive_details({"Authorization": "Bearer xyz", "Token": "abc"})
    assert result == {"Authorization": "***", "Token": "***"}


def test_masks_inside_lists() -> None:
    result = mask_sensitive_details({"items": [{"secret": "x"}, {"ok": 1}]})
    assert result == {"items": [{"secret": "***"}, {"ok": 1}]}


def test_leaves_unrelated_values_untouched() -> None:
    result = mask_sensitive_details({"count": 5, "name": "widget"})
    assert result == {"count": 5, "name": "widget"}
