"""Tests for the security helpers."""

from __future__ import annotations

from deploy_agent.security import (
    assert_allowed_remediation,
    redact,
    sanitise_for_model,
    scan_forbidden,
)


def test_redact_removes_secret_values():
    assert "secret-token" not in redact("pat=secret-token", ["secret-token"])


def test_short_values_are_not_redacted():
    assert redact("id=abc", ["abc"]) == "id=abc"


def test_scan_flags_forbidden_vendor_strings():
    forbidden = "mini" + "max"
    assert scan_forbidden(f"written by {forbidden}")
    assert scan_forbidden("plain english text") == []


def test_scan_flags_non_latin_characters():
    assert scan_forbidden("english with a stray \u4e2d character")


def test_assert_allowed_remediation_blocks_unknown_kind():
    try:
        assert_allowed_remediation("delete_namespace")
    except PermissionError as error:
        assert "not allowed" in str(error)
    else:
        raise AssertionError("expected PermissionError")


def test_sanitise_truncates_large_payloads():
    payload = sanitise_for_model("a" * 200_000, limit=100)
    assert payload.endswith("[truncated]")
    assert len(payload) < 200
