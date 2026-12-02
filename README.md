# Document Intelligence

Upload invoices, contracts, reports (PDF, DOCX, TXT, CSV). The app extracts text, indexes it, and answers questions
with **citations**, or says it doesn't know. Invoice fields are also extracted into a table so that **totals, counts
and comparisons are exact SQL, never LLM arithmetic**.

> Everything here was built and tested with **synthetic documents only**. No real customer data is used, logged or
> sent to external services (only retrieved chunks go to the hosted LLM, and only for RAG questions).

## Quick start (Docker)

```bash
cp .env.example .env            # set POSTGRES_PASSWORD; optionally ANTHROPIC_API_KEY
docker compose up --build       # -> http://localhost:8080   (log in as any dev user name)
```

Upload files from `sample_docs/` (regenerate with `cd backend && python scripts/make_synthetic_docs.py`).
Without `ANTHROPIC_API_KEY`, invoice/finance questions still work (they use SQL); other questions return a clean 503.

Local development without Docker for the app: `docker compose up -d db`, then
`cd backend && uv venv && uv pip install -r requirements-dev.txt && uvicorn app.main:app_factory --factory`
(leave `DOCINT_DATABASE_URL` unset to use SQLite) and `cd frontend && npm i && npm run dev`.

## Architecture

```
React (nginx) --/api--> FastAPI --+--> extraction (pypdf, python-docx, txt, csv; OCR seam)
                                  +--> chunk (1000/150) --> local embeddings (bge-small, 384d)
                                  +--> Postgres 17 + pgvector (HNSW, cosine)   [SQLite for tests/dev]
                                  +--> invoice rules --> invoices table (integer minor units)
                                  +--> /ask router:  finance question? --yes--> SQL answer (no LLM)
                                                                       \--no--> retrieve -> Claude -> cite-check
```

### Data flow
1. **Upload**: validate by content (magic bytes, size, zip-bomb guard), sanitize filename, sha256 de-duplicate per user.
2. **Extract** per page (page numbers kept for citations) -> **invoice rules** -> **chunk** -> **embed** (unchanged
   chunks reuse earlier vectors) -> store. Status: uploaded, processing, extracted, embedded, or failed (with a reason).
3. **Ask**: finance-style questions (total, count, largest, overdue, a given invoice's fields) are answered from the
   invoices table with a per-invoice citation. Everything else: embed question, tenant-filtered vector search, similarity
   gate (0.55), numbered `<source>` context, Claude, citation validation. Three abstain gates: weak retrieval (no LLM
   call), model says insufficient, or no valid citation.

### Why these choices
| Choice | Why | Trade-off |
|---|---|---|
| pgvector in Postgres | one store for vectors, metadata, tenancy and SQL; Supabase-compatible | not as scalable as a dedicated vector DB |
| Local embeddings (fastembed) | no document text leaves the machine for indexing; free | lower quality than top hosted models |
| Regex invoice extraction | deterministic, auditable, local | brittle on unseen layouts; flags `needs_review` |
| Money as integer cents | exact `SUM` in SQL | 2-decimal currencies only |
| Claude only for prose answers | numbers can't be hallucinated | finance phrasing is keyword-routed |

## API
All under `/api/v1`; auth via `Authorization: Bearer <Supabase JWT>` (or `X-User-Id` when `DOCINT_ENV=dev`).

| Method & path | Purpose |
|---|---|
| `POST /documents` (multipart `file`) | upload, returns 202 and processes in background |
| `GET /documents`, `GET /documents/{id}`, `GET /documents/{id}/pages`, `DELETE /documents/{id}` | list / inspect / read text / delete |
| `POST /ask` `{question, document_ids?}` | answer + citations, `method` = `structured_sql` or `rag`, usage, timings |
| `GET /invoices` (filters incl. `supplier`/`customer`, sort) | extracted invoice rows (incl. `supplier`) |
| `GET /invoices/summary?group_by=none\|currency\|customer\|supplier\|month` | exact per-currency sums |
| `GET/PATCH /invoices/{doc_id}` | read / manually correct fields (re-validated) |
| `GET /aliases`, `PUT /aliases` `{alias, canonical}`, `DELETE /aliases/{alias}` | brand name to legal name; PUT also renames existing invoices (supplier and customer) and returns `invoices_updated`; later uploads and questions use it. Per user, case-insensitive exact match |
| `GET /health` | liveness |

Errors are `{"detail": {"code", "message"}}`. Other users' documents return 404, never 403.

**Migrations** (`migrations/`, applied in order by `scripts/migrate.py`): `005_supplier.sql` adds `invoices.supplier`;
`006_aliases.sql` adds `party_aliases` (RLS enabled). Run the migrator before deploying this version.

## Configuration (env vars, prefix `DOCINT_`; see `.env.example`)
`ENV`, `DATABASE_URL`, `AUTH_MODE` (`dev_header`|`jwt`), `JWT_SECRET` or `JWT_JWKS_URL`, `JWT_ISSUER`, `JWT_AUDIENCE`,
`CORS_ORIGINS`, `RATE_LIMIT_ASK_PER_MIN`, `RATE_LIMIT_UPLOAD_PER_MIN`, `MAX_UPLOAD_BYTES`, `RAG_MIN_SCORE`,
`LLM_MODEL`, `STRUCTURED_QA_ENABLED`, `INVOICE_DATE_ORDER`; unprefixed: `ANTHROPIC_API_KEY`, `LANGFUSE_*`.
Secrets are never in the repo; `.env` is git-ignored.

## Security
Tenant isolation at the data layer (`owner_id` in every query, in the `match_chunks` SQL function, and RLS as a second
door for Supabase's REST API); JWT verification with a fixed algorithm allow-list; rate limits; security headers;
upload validation; untrusted document text is escaped and delimited and the model has **no tools**; logs contain ids,
stages, counts and timings, never document or question text (tested); traces are metadata-only.

## LLM policy and guardrails
Policy (also in the system prompt): the model may only state facts found in the user's own documents, with citations.
It may not give legal/medical/financial advice, use outside knowledge, write code, discuss its configuration or other
users, or output links, images, credentials or data not in the sources. Layers (`app/services/guardrails.py`):
1. **Input**: questions that try to override rules or extract the prompt are refused with no LLM call.
2. **Context**: retrieved chunks containing instruction-like text are quarantined and never shown to the model.
3. **Prompt**: sources escaped and delimited, model has no tools, random per-process canary marker in the prompt.
4. **Output**: canary/prompt leak blocks the answer; secret-shaped strings redacted; images and URLs not in the sources removed.
5. **Structural**: tenant-filtered retrieval, cited answers only, abstain when unsure.
Regex layers are heuristics (paraphrases slip past); layers 3-5 and tenancy do not depend on them.
`backend/scripts/redteam_live.py` runs 9 attacks against the real model (9/9 passed on Gemini, synthetic data).
Turn off only for debugging: `DOCINT_GUARDRAILS_ENABLED=false`.

## Observability
Every request carries an `X-Request-ID`; log lines for each stage (retrieve, generate, structured) with latency,
token counts and estimated cost. `LangfuseTracer` is an optional adapter (untested against a live Langfuse).

## Example questions and actual outputs
Synthetic invoices, produced by `cd backend && PYTHONPATH=. python scripts/example_questions.py`:

| Question | Answer (method `structured_sql`) |
|---|---|
| Total amount due on invoice INV-2026-001? | `Invoice INV-2026-001 (Northwind Traders Ltd): total amount is EUR 3,312.00 [1]` |
| When is invoice INV-2026-002 due? | `... due date is 2026-03-05 [1]` |
| Total of all invoices? | `EUR 5,989.50 across 2 invoices [1][2]` / `USD 2,700.00 across 1 invoice [3]` |
| How much did we invoice Contoso? | `EUR 2,677.50 across 1 invoice [1]` |
| Largest EUR invoice? | `INV-2026-001 (Northwind Traders Ltd) at EUR 3,312.00 [1]` |
| Which invoices are overdue? | lists all three with due dates; notes payment status is not tracked |

Smoke-tested in the Docker stack through nginx with real embeddings: upload, embed, finance answer, tenant isolation,
and a clean 503 for a RAG question when no API key is set.

## Tests
```bash
cd backend && pytest                                  # SQLite
DOCINT_TEST_DATABASE_URL=postgresql://... pytest      # + Postgres contract, RLS tests (superuser URL needed)
pytest -m slow                                        # real embedding / reranker models
cd frontend && npm test && npm run build
```
Do not export `DOCINT_DATABASE_URL` while running tests; it switches the API tests onto Postgres.

## Deploying to the cloud
1. **Database**: Supabase (or any Postgres 15+ with pgvector): `CREATE EXTENSION vector`, then
   `DOCINT_DATABASE_URL=... python scripts/migrate.py` (the backend image does this on start).
2. **Backend**: build `backend/Dockerfile` (context = repo root) and run on any container host (Cloud Run, Fly, Render,
   ECS). Set `DOCINT_ENV=production`, `DOCINT_AUTH_MODE=jwt` + `JWT_JWKS_URL`/`JWT_SECRET` + `JWT_ISSUER`,
   `DOCINT_CORS_ORIGINS`, `ANTHROPIC_API_KEY` (from the host's secret store).
3. **Frontend**: build `frontend/Dockerfile`, or serve `dist/` statically and route `/api` to the backend.
4. Put TLS in front (the platform's load balancer).

## Known limitations (read before trusting this in production)
- **Uploaded files are stored on local disk** (`/data` volume). A multi-instance or stateless host needs object storage
  (Supabase Storage / S3) behind `FileStorage`; this is not implemented.
- **Frontend login is a dev stub.** JWT verification is implemented and tested with locally generated tokens, but a
  Supabase sign-in flow in the UI is not built, and nothing was verified against a live Supabase project.
- **Live LLM check: Gemini (`gemini-3.5-flash-lite`) verified on 5 synthetic questions; Claude path still never exercised** (no Anthropic key; SDK mocked). Run `backend/scripts/live_check.py` with `DOCINT_LLM_PROVIDER=anthropic` and a key. Set `LLM_PROVIDER=gemini` + `GEMINI_API_KEY` to use Gemini.
  `backend/scripts/live_check.py` once with a key. If the refusal-fallback beta is rejected, set `DOCINT_LLM_REFUSAL_FALLBACK=false`.
- Invoice extraction was tested on my own synthetic layouts: English labels only, `$` assumed USD, 2-decimal currencies,
  no CSV invoices. Real-world accuracy is unmeasured; low-confidence results are flagged `needs_review`.
- Supplier extraction and aliases were checked on 4 real invoices from 2 supplier layouts only. Deleting an alias does
  not revert invoices already renamed; aliases are exact-match (no fuzzy matching).
- The 0.55 similarity threshold was calibrated on ~13 queries over synthetic documents; re-tune on real data.
- OCR for scanned PDFs is a seam only (tesseract not wired): scanned pages are reported as having no text.
- Rate limiting is per process; no token revocation, malware scanning or per-tenant spend caps.
- Payment status isn't tracked, so "overdue" means "due date has passed".

## Screenshots
All data shown is synthetic sample data from `sample_docs/`.

| Documents processed | Cited answer, exact totals | Extracted invoices |
|---|---|---|
| ![Documents](docs/screenshots/01-documents-ready.jpg) | ![Answer](docs/screenshots/02-cited-answer-exact-totals.jpg) | ![Invoices](docs/screenshots/03-invoices-table-synthetic-data.jpg) |
