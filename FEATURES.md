# Feature map

This file lists every feature of the reference design Claimgate was built to cover: an FNOL claims intake with LLM extraction (NVIDIA NIM), deterministic routing, a rate limiter and a no-build SPA. For each feature it shows where Claimgate implements it and how it was tested.

Tests are marked:
- **T**: pytest (`uv run pytest`);
- **B**: checked by hand in the browser;
- **A**: checked by hand against the live API.

| Reference feature | In Claimgate | Tested |
|---|---|---|
| `POST /api/process`: upload a PDF or TXT FNOL, get the extracted claim and a routing decision | Same endpoint. Returns `{extraction, decision, extractor, document, timings}`; the decision includes the rule trace | T, A, B |
| Errors: 400 for unsupported type, 429 for rate limit, 500/502 for processing or LLM failure | 400 (wrong type, empty, fake PDF), 413 (too large), 422 (scanned PDF with no text), 429 with `Retry-After`, 502 (model failure) | T |
| Document parser for PDF and TXT | `documents.py`: pypdf for PDFs, encoding-tolerant text | T |
| Extraction agent: NVIDIA NIM model, JSON validated with Pydantic | `llm_extractor.py`: NIM, Groq, OpenAI or any compatible API. Pydantic validation with one retry that feeds back the errors; fences and `<think>` blocks are stripped | T (fake LLM server) |
| — (reference needed a key for every document) | Offline form reader for labelled ACORD-style forms when no key is set. The reference's own three sample forms route correctly with it (complete → Specialist, half-filled → Manual review for the missing policy number, empty → Manual review) | T, A, B |
| Rule 1: missing mandatory fields → Manual review | Same. The check runs in code on top of what the model says, so a model can't hide missing data | T |
| Rule 2: fraud keywords (fraud, inconsistent, staged, suspicious, deliberate, unclear) → Investigation | Same terms and more, matched as whole words (so "unclearly" doesn't count) | T |
| Rule 3: injuries → Specialist queue | Same. Also finds injuries in the narrative and respects negations like "no one was hurt" | T |
| Rule 4: estimate under $25,000 → Fast track; otherwise Manual review | Same. The limit is configurable (`CLAIMGATE_FAST_TRACK_LIMIT`), and a claim with no estimate goes to Manual review | T |
| Reasoning text with the decision | A reason plus a per-rule trace with the deciding rule marked | T, B |
| Sliding-window rate limiter: 5/min for processing, 30/min general, per IP | Same limits, configurable with `CLAIMGATE_RATE_PROCESS` and `CLAIMGATE_RATE_GENERAL`. `CLAIMGATE_TRUST_PROXY` reads X-Forwarded-For behind a proxy | T (fake clock), A |
| SPA with hash router (`#/dashboard`, `#/queue/<ROUTE>`, `#/upload`) | `#/dashboard`, `#/queue/<ROUTE>`, `#/intake`, `#/claim/<id>` | B |
| Dashboard stats: total, average time, pending, auto-routed | Claims processed (with total estimated loss), average processing time, waiting on data, straight-through rate | B |
| Queue counts and queue tables | Sidebar counts and one view per queue, plus search on the overview | B |
| Upload with dropzone, file info and remove | Drag and drop or file picker, file chip with remove, one-click sample documents | B |
| Five-step pipeline display (ingest, extract, validate, route, complete) | Received → Read → Extract → Validate → Route, showing which step failed | B |
| Claim modal with JSON output | Claim drawer: decision, rule trace, missing fields, policy, incident, highlighted fraud terms, parties, assets, timings, document text, raw JSON, JSON download, delete with in-place confirm | B |
| Claims kept in `localStorage` and surviving refresh | Same (`claimgate.v1.claims`), plus "Clear all" | B |
| Sample documents (complete, half-filled, empty) | Seven samples, one per outcome, including a real PDF | T, B |
| Local run and Gunicorn production run | `uv run claimgate` (Uvicorn) and a Docker image | A |
| Render deployment (`render.yaml`) | `render.yaml` blueprint for the Docker image | — |
| Responsive layout | Every page checked at 390 px with no sideways scroll | B |
