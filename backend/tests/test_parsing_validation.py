from datetime import date
from decimal import Decimal

import pytest

from app.parsing import parse_currency, parse_date, parse_money
from app.validation import find_duplicate_issues, validate_invoice


def good():
    return {"invoice_number": "INV-1", "invoice_date": "2024-03-01", "supplier_name": "Acme", "customer_name": "Bob",
            "subtotal": 100.0, "tax": 10.0, "total": 110.0, "currency": "USD",
            "line_items": [{"description": "a", "quantity": 2, "unit_price": 25, "amount": 50},
                           {"description": "b", "quantity": 1, "unit_price": 50, "amount": 50}],
            "confidence": {"total": 0.9}}


def codes(inv):
    return {i["code"] for i in validate_invoice(inv, today=date(2025, 1, 1))}


@pytest.mark.parametrize("raw,expected", [("$1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("1 234,56", "1234.56"),
                                          ("(12.00)", "-12.00"), (12.5, "12.5"), ("1,234", "1234")])
def test_parse_money(raw, expected):
    assert parse_money(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["abc", "", None, True])
def test_parse_money_rejects_garbage(raw):
    assert parse_money(raw) is None


def test_parse_date_formats_and_ambiguity():
    assert parse_date("2024-03-05") == ("2024-03-05", False)
    assert parse_date("13/03/2024") == ("2024-03-13", False)
    assert parse_date("05/03/2024") == ("2024-03-05", True)       # DMY default, flagged ambiguous
    assert parse_date("March 5, 2024")[0] == "2024-03-05"
    assert parse_date("31/02/2024")[0] is None                      # impossible date is not invented


def test_parse_currency():
    assert parse_currency("eur") == "EUR" and parse_currency("£") == "GBP" and parse_currency("xx") is None


def test_clean_invoice_has_no_errors():
    assert not [i for i in validate_invoice(good(), today=date(2025, 1, 1)) if i["severity"] == "error"]


@pytest.mark.parametrize("field", ["invoice_number", "invoice_date", "supplier_name", "total"])
def test_missing_required_fields(field):
    inv = good()
    inv[field] = None
    issues = validate_invoice(inv, today=date(2025, 1, 1))
    assert any(i["code"] == "MISSING_FIELD" and i["field"] == field and i["severity"] == "error" for i in issues)


def test_total_mismatch():
    inv = good()
    inv["total"] = 150.0
    assert "TOTAL_MISMATCH" in codes(inv)


def test_subtotal_vs_line_items_mismatch():
    inv = good()
    inv["subtotal"], inv["total"] = 105.0, 115.0
    assert "SUBTOTAL_MISMATCH" in codes(inv) and "TOTAL_MISMATCH" not in codes(inv)


def test_line_item_arithmetic():
    inv = good()
    inv["line_items"][0]["amount"] = 57
    assert "LINE_ITEM_MISMATCH" in codes(inv)


def test_rounding_tolerance_allows_one_cent():
    inv = good()
    inv["total"] = 110.01
    assert "TOTAL_MISMATCH" not in codes(inv)


def test_incorrect_numeric_values():
    inv = good()
    inv["tax"] = "ten"
    assert "INVALID_NUMBER" in codes(inv)
    inv = good()
    inv["tax"], inv["total"] = -10.0, 90.0
    assert "NEGATIVE_AMOUNT" in codes(inv)


def test_future_and_invalid_dates():
    inv = good()
    inv["invoice_date"] = "2030-01-01"
    assert "FUTURE_DATE" in codes(inv)
    inv["invoice_date"] = "not-a-date"
    assert "INVALID_DATE" in codes(inv)


def test_low_confidence_flag():
    inv = good()
    inv["confidence"] = {"total": 0.2}
    assert "LOW_CONFIDENCE" in codes(inv)


def test_missing_line_items_is_warned_not_invented():
    inv = good()
    inv["line_items"] = []
    assert "LINE_ITEMS_MISSING" in codes(inv)


def test_duplicate_and_conflict_detection():
    other = {"filename": "a.pdf", "invoice_number": "INV-1", "total": 110.0}
    assert find_duplicate_issues({"invoice_number": "INV-1", "total": 110.0}, [other])[0]["code"] == "DUPLICATE_INVOICE"
    assert find_duplicate_issues({"invoice_number": "INV-1", "total": 999.0}, [other])[0]["code"] == "CONFLICTING_DUPLICATE"
    assert find_duplicate_issues({"invoice_number": "INV-1", "total": 1}, []) == []
