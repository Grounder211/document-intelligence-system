# Cheat Sheet: Document Intelligence (one page)

## Say this first (30 seconds)
Upload invoices and contracts, ask questions in plain English, get cited answers. Invoice fields go in a table so totals are exact (SQL). Text questions use RAG: chunk, embed, store in pgvector, retrieve, LLM answers with citations. Guardrails, per-user isolation, and an eval script. Pure RAG scored 0/5 on cross-invoice questions; hybrid scored 5/5 and 29/29 overall.

## Numbers to remember
| Item | Value |
|---|---|
| Embedding model | BAAI/bge-small-en-v1.5, 384 dimensions, local (fastembed, ONNX) |
| Chunking | ~1000 characters, 150 overlap, never crosses a page |
| Retrieval | 8 candidates, 5 sent to the LLM, similarity threshold 0.55 |
| Vector DB | Postgres 17 + pgvector 0.8.7, HNSW index (cosine, m=16, ef_construction=64) |
| LLM | Gemini flash-lite (Claude supported, never run live) |
| Cost per question | about $0.0005-0.001 (SQL answers: $0) |
| Real data tested | 4 invoices, 2 suppliers, total GBP 8,034.47 |
| Eval | 29 answerable + 6 must-refuse questions |
| Pure RAG | 21/29 overall, 0/5 cross-invoice, 6/6 refusals |
| Hybrid (SQL + RAG) | 29/29, 5/5 cross-invoice, 6/6 refusals |
| Red-team | 9/9 attacks blocked |
| Tests | 234 passing |

## Pipeline in one line each
- **Ingest:** validate file, extract text per page, classify, extract invoice fields (rules + arithmetic check), chunk, embed, store.
- **Ask:** input guardrail, SQL handler (money, counts, lists), else embed question, vector search (owner-filtered), boost exact IDs, quarantine bad chunks, LLM, citation check, output guardrails.

## Why (short answers)
- **RAG?** Private, changing documents; needs citations; cheaper and fresher than fine-tuning or stuffing prompts.
- **Embeddings?** Text becomes 384 numbers; similar meaning is close; search by cosine similarity.
- **Local embeddings?** Free, private, fast on CPU. Trade-off: weaker than the best paid models.
- **pgvector, not Pinecone?** Vectors, invoice tables and users in one database: SQL filters, one backup, no extra vendor.
- **HNSW?** No training step, good recall at small and medium scale.
- **Chunk 1000/150?** One topic per chunk, boundary facts kept. Trade-off: date and total can land in different chunks.
- **Tokenisation?** Embedding model uses WordPiece (max 512 tokens; a chunk is about 250). The LLM has its own tokens; usage is returned and costed.
- **SQL for money?** LLMs cannot aggregate across retrieved fragments or do reliable arithmetic. Integer minor units, exact SUM.
- **Rules, not an LLM, for invoice fields?** Deterministic, private, free, checkable (subtotal + VAT + shipping = total). Trade-off: brittle on new layouts, so `needs_review` and manual correction.

## Top problems and fixes
1. RAG cannot sum across invoices: SQL handler (0/5 to 5/5).
2. Embeddings blind to invoice numbers: boost documents containing the ID from the question.
3. Date chunk dropped by the per-chunk threshold: keep the best document's weaker chunks.
4. Guardrail rejected a correct answer (echoed a number from the question): allow numbers the user typed; invented numbers still blocked.
5. Brand name vs legal name: per-user alias table.
6. NUL bytes in a PDF crashed Postgres only: strip once after extraction (SQLite never showed it).
7. Gemini 503s: retry twice with backoff (free tier still flaky).
8. Prompt injection: input regex, chunk quarantine, delimiters, canary, output checks, citation validation.

## Security in 4 lines
Owner filter inside the SQL query. Cross-user access returns 404. JWT, rate limits, upload quotas, security headers. No document text in logs; Docker non-root, read-only.

## Be honest about limits
4 invoices from 2 layouts. Claude never run live. Dev login stub. Local disk storage. English only, no OCR. Thresholds tuned on a small set.

## Questions they may ask
- *What would you improve next?* More real documents in the eval, hybrid BM25 + vector search, reranker, token-based chunking, real auth, object storage, OCR, run Claude live.
- *How do you evaluate?* Script builds questions from the extracted table, asks via the real API, scores correctness, right document cited, refusals, cost, latency.
- *How do you stop hallucination?* Sources only, similarity gate, citation validation, invented-number check, abstain path.
- *What surprised you?* A correct answer rejected by my own guardrail; a bug that only showed on Postgres.
