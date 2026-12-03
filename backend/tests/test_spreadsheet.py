import pandas as pd
import pytest

from app.extraction.extractor import extract_from_processed
from app.processing.spreadsheet import process_spreadsheet
from app.processing.types import ProcessingError
from eval import synth


def test_xlsx_multi_sheet_title_row_and_multiple_invoices(tmp_path, rng):
    invs = [synth.make_invoice(rng, i) for i in (1, 2, 3)]
    p = tmp_path / "x.xlsx"
    synth.write_xlsx(p, invs)
    proc = process_spreadsheet(p, "xlsx")
    assert {t.sheet for t in proc.tables} == {"Invoices", "Notes"}      # both sheets parsed
    found, method, _ = extract_from_processed(proc)
    assert method == "table" and len(found) == 3
    assert [f["invoice_number"] for f in found] == [i["invoice_number"] for i in invs]
    assert found[0]["total"] == invs[0]["total"] and len(found[0]["line_items"]) == len(invs[0]["line_items"])


@pytest.mark.parametrize("delim", [";", ",", "\t"])
def test_csv_delimiters(tmp_path, rng, delim):
    invs = [synth.make_invoice(rng, 1)]
    p = tmp_path / "x.csv"
    synth.write_csv(p, invs, delim)
    found, _, _ = extract_from_processed(process_spreadsheet(p, "csv"))
    assert found[0]["invoice_number"] == invs[0]["invoice_number"]


def test_csv_latin1_encoding(tmp_path):
    p = tmp_path / "l.csv"
    p.write_bytes("Invoice Number,Supplier,Total\nA-1,Café Müller,10.50\n".encode("latin-1"))
    found, _, _ = extract_from_processed(process_spreadsheet(p, "csv"))
    assert found[0]["supplier_name"] == "Café Müller"


def test_missing_values_stay_none(tmp_path):
    p = tmp_path / "m.csv"
    p.write_text("Invoice Number,Supplier,Total,Tax\nA-1,,10.50,\n")
    found, _, _ = extract_from_processed(process_spreadsheet(p, "csv"))
    assert found[0]["supplier_name"] is None and found[0]["tax"] is None and found[0]["invoice_date"] is None


def test_corrupted_xlsx_raises_processing_error(tmp_path):
    p = tmp_path / "bad.xlsx"
    p.write_bytes(b"PK\x03\x04 this is not really a zip")
    with pytest.raises(ProcessingError):
        process_spreadsheet(p, "xlsx")


def test_empty_workbook(tmp_path):
    p = tmp_path / "e.xlsx"
    pd.DataFrame().to_excel(p)
    with pytest.raises(ProcessingError):
        process_spreadsheet(p, "xlsx")


def test_non_invoice_sheet_falls_back_to_text(tmp_path):
    p = tmp_path / "o.csv"
    p.write_text("name,age\nbob,3\n")
    found, method, warns = extract_from_processed(process_spreadsheet(p, "csv"))
    assert found == [] and any("no recognisable" in w for w in warns)
