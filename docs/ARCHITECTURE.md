# Architecture

```mermaid
flowchart LR
  UI[React UI<br/>upload · progress · review · search] -->|REST + X-API-Key| API[FastAPI API]
  API -->|stream to disk, sha256| FS[(Upload volume)]
  API -->|metadata, status| DB[(PostgreSQL)]
  API -->|enqueue job| Q[(Redis / RQ)]
  Q --> W[Worker x N]
  W --> R{File type}
  R -->|digital PDF| P[pdfplumber text per page]
  P -->|page has no text| O[Tesseract OCR]
  R -->|JPG/PNG/TIFF| O
  R -->|XLSX/XLS/CSV| S[pandas / openpyxl]
  P & O & S --> X[Extraction]
  X -->|Groq LLM openai/gpt-oss-120b + grounding check| V[Validation rules]
  X -->|fallback: rule-based| V
  V --> DB
  W -->|chunks + embeddings| DB
  UI -->|GET /api/search| API
```
## Processing pipeline
1. **Upload** – files are streamed to disk (constant memory), size/extension checked, hashed (SHA-256), a `documents` row is created with status `queued` and a job is pushed to Redis. The API returns `202` immediately.
2. **Read** – magic-byte sniffing rejects renamed/corrupt files. PDFs are read page by page; pages without a text layer are rendered at 200 DPI and OCR'd. Images get EXIF-rotation, upscaling, auto-contrast, OSD rotation fix and a second "aggressive" (denoise + threshold) pass if OCR confidence is low. Spreadsheets: all sheets, title rows above the header are skipped, CSV delimiter/encoding auto-detected.
3. **Extract** – long PDFs (up to ~1000+ pages) are segmented into one segment per invoice and extracted in parallel. Claude returns strict JSON with per-field confidence; **every value is grounded** (must literally appear in the source text, otherwise it is discarded and noted). Spreadsheets with invoice-like columns are mapped directly (no LLM needed). If the LLM is unavailable the rule-based extractor takes over.
4. **Validate** – pure rules (missing fields, bad numbers, line-item math, subtotal/tax/total, dates, currency, low confidence) + cross-document rules (duplicate invoice, conflicting copies across PDF/Excel, duplicate file hash).
5. **Persist** – text, invoices, issues, events, text chunks with embeddings. Status becomes `completed` or `needs_review`.
6. **Review** – the UI shows issues, lets the user correct values (re-validated instantly, history logged) or approve.

## Database schema
| Table | Purpose | Key columns |
|---|---|---|
| `documents` | one row per uploaded file | id, filename, stored_path, kind, size_bytes, **sha256**, **status**, error, page_count, ocr_used, method, warnings, attempts, processing_ms, timestamps |
| `extracted_text` | full text + per-page info | document_id (PK/FK), text, page_info[{page, method, confidence}] |
| `invoices` | structured results (N per document) | id, document_id, invoice_number, invoice_date, supplier_name, customer_name, subtotal, tax, total, currency, line_items (JSON), confidence (JSON), notes, supplier_key + number_key (normalised, indexed → duplicate detection), corrected, reviewed |
| `validation_issues` | validation output | id, document_id, invoice_id, code, severity, field, message, resolved |
| `processing_events` | processing history / audit trail | id, document_id, stage, status, message, duration_ms, created_at |
| `chunks` | semantic search index | id, document_id, idx, text, embedding (JSON vector) |

Indexes: `documents(status, created_at, sha256)`, `invoices(invoice_number, invoice_date, supplier_name, total, (supplier_key, number_key))`.

```mermaid
erDiagram
  documents ||--o| extracted_text : has
  documents ||--o{ invoices : contains
  documents ||--o{ validation_issues : has
  invoices  ||--o{ validation_issues : raises
  documents ||--o{ processing_events : logs
  documents ||--o{ chunks : indexed_as
```

## Design decisions
| Decision | Why | Trade-off |
|---|---|---|
| FastAPI (Python) instead of NestJS | OCR, pandas, embeddings and the LLM SDK are all Python; one language, no bridge process | Task suggests Node; alternatives are explicitly allowed |
| PostgreSQL (SQLite for dev/tests) | relational integrity for documents → invoices → issues; JSON columns for flexible parts | |
| Redis + RQ (instead of BullMQ) | native Python, retries with back-off, trivially scalable by adding workers | Thread-pool fallback when Redis is absent |
| Embeddings in a JSON column + NumPy cosine | zero extra infrastructure, fine up to ~100k chunks | For millions of chunks switch the column to `pgvector` (only `search.rank` and the `chunks` query change) |
| sentence-transformers `all-MiniLM-L6-v2` (optional) with hashing fallback | real semantic search offline; fallback keeps the system working without a model download (lexical only) | Install `requirements-ml.txt` for true semantic search |
| LLM output grounding | "never invent values" is enforced in code, not just in the prompt | A correct but reformatted value (e.g. computed total) is dropped and sent to review |
| Decimal arithmetic for validation | no float rounding surprises | |

## Security
API-key auth (constant-time compare), per-IP rate limit, extension allow-list **and** magic-byte check, size limit enforced while streaming, UUID storage names (no path traversal), sanitised filenames, decompression-bomb guard for images, non-root container, CORS allow-list, prompt-injection-resistant prompt (document text treated as data) plus grounding check. For production add TLS termination, per-user auth (JWT/OIDC) instead of a shared key, virus scanning of uploads and object storage (S3) instead of a local volume.

## Scalability / reliability
Stateless API; workers scale horizontally; long PDFs are streamed page by page and segment-parallelised; Redis retries with back-off (deterministic failures such as corrupt files are *not* retried); failed jobs can be re-queued via API/UI; the semantic index failing never fails extraction.
