# AI-Powered Document Intelligence System

Upload invoices (PDF, JPG, PNG, TIFF, XLSX, XLS, CSV) → text / OCR / spreadsheet parsing → structured JSON extraction (LLM + rules, grounded, never invented) → validation & cross-document checks → searchable (keyword + semantic) with a review UI.

**Stack:** FastAPI · PostgreSQL (SQLite for dev) · Redis + RQ workers · pdfplumber + Tesseract · pandas/openpyxl · Claude API · React (Vite).
Design rationale, diagram and DB schema: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). AI disclosure: [`docs/AI_DISCLOSURE.md`](docs/AI_DISCLOSURE.md).

```
docint/
├── backend/app/        API, pipeline, processing (pdf/ocr/spreadsheet), extraction (llm/heuristic), validation, search
├── backend/tests/      pytest suite (parsing, validation, spreadsheet, PDF/OCR, extraction, API, failure scenarios)
├── backend/eval/       synthetic labeled dataset generator + evaluation script
├── frontend/           React UI (Vite)
├── docs/               architecture, evaluation report, AI disclosure
└── docker-compose.yml  one-command full stack
```

## Option A – Docker (full stack: Postgres + Redis + 2 workers)
```bash
cp .env.example .env            # put your ANTHROPIC_API_KEY in it (optional) and choose API_KEY
docker compose up --build
```
UI: http://localhost:8080 · API docs: http://localhost:8000/docs
The UI talks to the API through nginx; if you set `API_KEY`, the UI needs it too: build with `VITE_API_KEY=<same key>` (e.g. `args` in the frontend service) or leave `API_KEY` empty for local demos.
For real semantic search build the backend with ML: `docker compose build --build-arg WITH_ML=1 api worker` (adds `sentence-transformers`).

## Option B – Local development (no Docker, no Redis, no Postgres)
Prerequisites: Python 3.11+, Node 18+, **Tesseract OCR** (`sudo apt install tesseract-ocr` · `brew install tesseract` · Windows: UB-Mannheim installer, add to PATH).

```bash
# 1. Backend
cd backend
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
# optional, real semantic search (downloads ~90 MB model on first use):
pip install -r requirements-ml.txt
export ANTHROPIC_API_KEY=sk-ant-...                       # optional; without it the rule-based extractor is used
uvicorn app.main:app --reload --port 8000                 # SQLite + in-process thread pool, data in backend/data/

# 2. Frontend (new terminal)
cd frontend
npm install
npm run dev                                               # http://localhost:5173  (proxies /api to :8000)
```
Windows PowerShell: use `$env:ANTHROPIC_API_KEY="..."` instead of `export`.

### Local run with Redis workers (production-like)
```bash
docker run -d -p 6379:6379 redis:7
export REDIS_URL=redis://localhost:6379/0
uvicorn app.main:app --port 8000          # terminal 1
python -m app.worker                       # terminal 2 (start more for more throughput)
```

## Run the tests
```bash
cd backend
pytest -v                    # whole suite (API tests auto-skip if FastAPI is not installed; OCR tests skip without Tesseract)
pytest tests/test_api.py -v  # endpoints + failure scenarios only
```
Covered: parsing, validation rules (missing fields, numeric errors, line-item/subtotal/tax/total mismatches, duplicates, dates), digital & scanned PDFs, OCR on clean/noisy/rotated images, multi-sheet XLSX / CSV encodings & delimiters, LLM path (mocked), LLM failure fallback, hallucination grounding, prompt-injection text, upload→process→results, corrections, reprocessing, search, auth, size/type limits, corrupted files.

## Run the evaluation (actual measured metrics)
```bash
cd backend
python -m eval.evaluate          # builds eval/dataset (41 labeled files) if missing, runs the real pipeline
                                 # writes ../docs/EVALUATION_REPORT.md and eval/results.json
ANTHROPIC_API_KEY=sk-ant-... python -m eval.evaluate   # measure the LLM extractor instead of the rule-based one
python -m eval.evaluate --dataset path/to/your_dir     # your real documents + labels.json (same format as eval/dataset/labels.json)
```
Reports: field accuracy per file type, line-item precision/recall/F1, document success & failure rate, graceful rejection of corrupt files, validation detection rate, mean/median/p95 time. **Re-run it yourself and paste your numbers into the submission** – metrics depend on your machine, OCR version and (if used) the LLM.

## API summary (`/docs` has the interactive OpenAPI)
| Method & path | Purpose |
|---|---|
| `POST /api/documents` (multipart `files`) | upload many files → `202`, background processing |
| `GET /api/documents?status=&page=` | list with status / issue counts |
| `GET /api/documents/{id}` | metadata + extracted invoices + issues + history |
| `GET /api/documents/{id}/status` · `/text` · `/file` | progress, raw text, original file |
| `PATCH /api/invoices/{id}` | manual correction (re-validates, logs history) |
| `POST /api/invoices/{id}/approve` | accept as-is, resolves open issues |
| `POST /api/documents/{id}/reprocess[?force=true]` | re-queue a failed job |
| `GET /api/search?q=&mode=keyword\|semantic\|hybrid&supplier=&min_total=&date_from=…` | keyword filters + semantic search |
| `GET /api/stats` · `GET /api/health` | counters / health |

```bash
curl -F "files=@invoice.pdf" -F "files=@sheet.xlsx" -H "X-API-Key: $API_KEY" http://localhost:8000/api/documents
```

## Configuration (env vars, see `backend/app/config.py`)
`DATABASE_URL`, `REDIS_URL`, `API_KEY`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `MAX_UPLOAD_MB`, `MAX_PDF_PAGES`, `OCR_DPI`, `OCR_LANG`, `LLM_WORKERS`, `EMBEDDING_BACKEND`, `LOW_CONFIDENCE`, `AMOUNT_TOLERANCE`, `DATE_ORDER` (`DMY` or `MDY` for ambiguous dates like 03/04/2024).

## How the key requirements are met
- **Multi-page / 1000-page PDFs** – pages streamed lazily; per-page OCR fallback; invoices segmented and extracted in parallel; page cap configurable.
- **Poor quality / corrupted files** – OCR pre-processing + second pass, confidence stored per page and surfaced as warnings; magic-byte checks; corrupt files end as `failed` with a readable reason (not retried), `POST …/reprocess` re-queues.
- **No invented values** – prompt rules + code-level grounding (values not present in the text are discarded and noted) + `null` and `0` confidence for missing fields.
- **Validation** – `MISSING_FIELD`, `INVALID_NUMBER`, `NEGATIVE_AMOUNT`, `LINE_ITEM_MISMATCH`, `SUBTOTAL_MISMATCH`, `TOTAL_MISMATCH`, `TAX_UNCERTAIN`, `LINE_ITEMS_MISSING`, `INVALID_DATE`, `FUTURE_DATE`, `LOW_CONFIDENCE`, `DUPLICATE_INVOICE`, `CONFLICTING_DUPLICATE` (PDF↔PDF, PDF↔Excel), `DUPLICATE_FILE`. Any open issue ⇒ status `needs_review`.
- **Scalability** – stateless API, N workers, Postgres indexes, streaming uploads. **Security** – see ARCHITECTURE.md.

## Recording the walkthrough (suggested script, ~5 min)
Watch a short end-to-end walkthrough of the system architecture, multi-format extraction, validation guardrails, and evaluation metrics:
- **[Watch Walkthrough Video on Google Drive](https://drive.google.com/file/d/1ImC6__0Okcj-qDwYoEuAJ8g3id19o1yl/view?usp=sharing)**
1. `docker compose up` (or Option B) → show UI. 2. Upload `backend/eval/dataset/*` (mix of PDF/PNG/XLSX/CSV + corrupt files) → watch progress. 3. Open a clean invoice → fields + confidence. 4. Open a `needs_review` one → Validation tab, fix the total → issue disappears, History shows the correction. 5. Show a `failed` file → Reprocess. 6. Search: keyword (`INV-2024-0003`), semantic, filters. 7. Show `pytest` and `docs/EVALUATION_REPORT.md`.

## Known limits (be upfront in your write-up)
- The bundled dataset is synthetic; real-world accuracy must be measured on real labeled invoices.
- Rule-based extraction is English-centric and layout-sensitive; the LLM path is the generalising one.
- OCR quality on heavily degraded scans is limited by Tesseract – such cases are flagged (never silently "fixed").
- Embeddings in a JSON column are fine for ~100k chunks; use pgvector beyond that. The shared API key is a stand-in for real per-user auth.
