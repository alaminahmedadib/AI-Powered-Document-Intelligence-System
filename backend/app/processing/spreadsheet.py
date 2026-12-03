"""XLSX / XLS / CSV parsing with multi-sheet support and tolerant encodings."""
import csv
import io

import pandas as pd

from .types import Page, Processed, ProcessingError, Table

MAX_ROWS = 200_000


def _clean(df):
    df = df.dropna(how="all").dropna(axis=1, how="all")
    return df.reset_index(drop=True)


def _promote_header(df):
    """If pandas read the header as data (title rows above the header), find the real header row."""
    kw = ("invoice", "total", "amount", "supplier", "vendor", "date", "qty", "quantity", "description", "price")
    for i in range(min(10, len(df))):
        cells = [str(c).lower() for c in df.iloc[i].tolist() if pd.notna(c)]
        if sum(any(k in c for k in kw) for c in cells) >= 3:
            new = df.iloc[i + 1:].copy()
            new.columns = [str(c).strip() for c in df.iloc[i].tolist()]
            return new.reset_index(drop=True)
    return df


def _read_csv(path):
    raw = open(path, "rb").read()
    encodings = ("utf-16", "utf-8-sig") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252", "latin-1")
    for enc in encodings:
        try:
            text = raw.decode(enc)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    else:
        raise ProcessingError("CSV encoding could not be determined")
    if "\x00" in text:
        raise ProcessingError("File is binary, not a CSV")
    try:
        dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
        sep = dialect.delimiter
    except csv.Error:
        sep = ","
    try:
        df = pd.read_csv(io.StringIO(text), sep=sep, dtype=object, engine="python", on_bad_lines="skip")
    except Exception as e:
        raise ProcessingError(f"CSV could not be parsed: {e}") from e
    return {"Sheet1": df}


def _read_excel(path, kind):
    engine = "openpyxl" if kind == "xlsx" else "xlrd"
    try:
        return pd.read_excel(path, sheet_name=None, dtype=object, engine=engine)
    except ImportError as e:
        raise ProcessingError(f"Missing library for .{kind} files: {e}") from e
    except Exception as e:
        raise ProcessingError(f"Spreadsheet is corrupted, password-protected or unsupported: {e}") from e


def process_spreadsheet(path, kind):
    sheets = _read_csv(path) if kind == "csv" else _read_excel(path, kind)
    out = Processed(kind=kind)
    for n, (name, df) in enumerate(sheets.items(), 1):
        df = _promote_header(_clean(df))
        df.columns = [str(c).strip() for c in df.columns]
        if df.empty:
            out.warnings.append(f"Sheet '{name}' is empty and was skipped")
            continue
        if len(df) > MAX_ROWS:
            out.warnings.append(f"Sheet '{name}' truncated to {MAX_ROWS} rows")
            df = df.head(MAX_ROWS)
        rows = [{k: (None if pd.isna(v) else v) for k, v in r.items()} for r in df.to_dict("records")]
        out.tables.append(Table(str(name), list(df.columns), rows))
        text = f"Sheet: {name}\n" + df.fillna("").astype(str).head(2000).to_csv(sep="|", index=False)
        out.pages.append(Page(n, text, "sheet"))
    if not out.tables:
        raise ProcessingError("Spreadsheet contains no data")
    return out
