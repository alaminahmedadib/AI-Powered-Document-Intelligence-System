"""End-to-end API tests (inline queue + temp SQLite). Skipped automatically if FastAPI isn't installed."""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from eval import synth  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "queue_mode", "inline")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "up")
    monkeypatch.setattr(settings, "api_key", "")
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    db.init_db(f"sqlite:///{tmp_path}/t.db")
    from app.main import app
    with TestClient(app) as c:
        yield c


def upload(client, path, name=None):
    with open(path, "rb") as f:
        r = client.post("/api/documents", files=[("files", (name or path.name, f))])
    return r


def make_pdf(tmp_path, rng, n=1, error=None, name="a.pdf"):
    inv = synth.make_invoice(rng, n, error)
    p = tmp_path / name
    synth.write_pdf(p, [inv])
    return p, inv


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_upload_process_and_fetch_results(client, tmp_path, rng):
    p, inv = make_pdf(tmp_path, rng)
    r = upload(client, p)
    assert r.status_code == 202
    doc_id = r.json()["documents"][0]["id"]
    d = client.get(f"/api/documents/{doc_id}").json()
    assert d["status"] in ("completed", "needs_review")
    assert d["invoices"][0]["total"] == inv["total"]
    assert client.get(f"/api/documents/{doc_id}/status").json()["status"] == d["status"]
    assert inv["invoice_number"] in client.get(f"/api/documents/{doc_id}/text").json()["text"]
    assert [e["stage"] for e in d["events"]][0] == "upload"


def test_multiple_files_in_one_request(client, tmp_path, rng):
    files = []
    for i in range(3):
        p, _ = make_pdf(tmp_path, rng, i + 1, name=f"f{i}.pdf")
        files.append(("files", (p.name, p.read_bytes())))
    r = client.post("/api/documents", files=files)
    assert len(r.json()["documents"]) == 3 and client.get("/api/documents").json()["total"] == 3


def test_validation_error_flags_for_review(client, tmp_path, rng):
    p, _ = make_pdf(tmp_path, rng, error="total_mismatch")
    d = client.get(f"/api/documents/{upload(client, p).json()['documents'][0]['id']}").json()
    assert d["status"] == "needs_review" and any(i["code"] == "TOTAL_MISMATCH" for i in d["issues"])


def test_manual_correction_resolves_issue(client, tmp_path, rng):
    p, inv = make_pdf(tmp_path, rng, error="total_mismatch")
    d = client.get(f"/api/documents/{upload(client, p).json()['documents'][0]['id']}").json()
    iid = d["invoices"][0]["id"]
    good_total = round(inv["subtotal"] + inv["tax"], 2)
    r = client.patch(f"/api/invoices/{iid}", json={"total": good_total})
    assert r.status_code == 200 and not any(i["code"] == "TOTAL_MISMATCH" for i in r.json()["issues"])
    d2 = client.get(f"/api/documents/{d['id']}").json()
    assert d2["invoices"][0]["corrected"] and any(e["stage"] == "correction" for e in d2["events"])


def test_correction_rejects_bad_date(client, tmp_path, rng):
    p, _ = make_pdf(tmp_path, rng)
    d = client.get(f"/api/documents/{upload(client, p).json()['documents'][0]['id']}").json()
    assert client.patch(f"/api/invoices/{d['invoices'][0]['id']}", json={"invoice_date": "31/31/2024"}).status_code == 422


def test_duplicate_invoice_across_documents(client, tmp_path, rng):
    p, _ = make_pdf(tmp_path, rng, name="one.pdf")
    upload(client, p)
    d2 = client.get(f"/api/documents/{upload(client, p, 'two.pdf').json()['documents'][0]['id']}").json()
    codes = {i["code"] for i in d2["issues"]}
    assert "DUPLICATE_INVOICE" in codes and "DUPLICATE_FILE" in codes and d2["status"] == "needs_review"


def test_search_keyword_semantic_and_filters(client, tmp_path, rng):
    p, inv = make_pdf(tmp_path, rng)
    upload(client, p)
    kw = client.get("/api/search", params={"q": inv["invoice_number"], "mode": "keyword"}).json()
    assert kw["count"] == 1
    sem = client.get("/api/search", params={"q": inv["supplier_name"], "mode": "semantic"}).json()
    assert sem["count"] >= 1
    flt = client.get("/api/search", params={"supplier": inv["supplier_name"].split()[0], "min_total": inv["total"] - 1}).json()
    assert flt["count"] == 1
    assert client.get("/api/search", params={"max_total": 0.5}).json()["count"] == 0


# ----- failure scenarios -----
def test_corrupted_file_marked_failed_then_reprocess(client, tmp_path):
    p = tmp_path / "bad.pdf"
    p.write_bytes(b"%PDF-1.4 broken")
    d = client.get(f"/api/documents/{upload(client, p).json()['documents'][0]['id']}").json()
    assert d["status"] == "failed" and d["error"]
    r = client.post(f"/api/documents/{d['id']}/reprocess")
    assert r.status_code == 202
    assert client.get(f"/api/documents/{d['id']}").json()["status"] == "failed"      # still corrupt, still graceful


def test_reprocess_non_failed_requires_force(client, tmp_path, rng):
    p, _ = make_pdf(tmp_path, rng)
    did = upload(client, p).json()["documents"][0]["id"]
    assert client.post(f"/api/documents/{did}/reprocess").status_code == 409
    assert client.post(f"/api/documents/{did}/reprocess", params={"force": True}).status_code == 202


def test_unsupported_extension_rejected(client, tmp_path):
    p = tmp_path / "x.exe"
    p.write_bytes(b"MZ")
    assert "Unsupported" in upload(client, p).json()["documents"][0]["error"]


def test_oversize_rejected(client, tmp_path):
    p = tmp_path / "big.csv"
    p.write_bytes(b"a,b\n" + b"1,2\n" * 400_000)           # > 1 MB limit set in fixture
    assert "exceeds" in upload(client, p).json()["documents"][0]["error"]


def test_path_traversal_filename_is_sanitised(client, tmp_path, rng):
    p, _ = make_pdf(tmp_path, rng)
    d = upload(client, p, "../../etc/passwd.pdf").json()["documents"][0]
    assert d["filename"] == "passwd.pdf"


def test_unknown_ids_404(client):
    assert client.get("/api/documents/nope").status_code == 404
    assert client.patch("/api/invoices/999", json={"tax": 1}).status_code == 404


def test_api_key_enforced(client, monkeypatch):
    monkeypatch.setattr(settings, "api_key", "secret")
    assert client.get("/api/documents").status_code == 401
    assert client.get("/api/documents", headers={"X-API-Key": "secret"}).status_code == 200
