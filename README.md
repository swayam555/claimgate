# Claimgate

Claimgate is the intake desk for insurance claims. Upload a First Notice of Loss (FNOL) document as a PDF or text file. Claimgate pulls out the policy, incident, people and damage, and sends the claim to one of four queues: **Fast track**, **Manual review**, **Investigation** or **Specialist**.

The split is deliberate: **a language model reads the document, and plain code makes the decision.** The model never picks the route. Routing is a fixed rule cascade that you can read, test and audit, and every decision comes with a trace of every rule that was checked.

## Routing rules

The rules are evaluated in order, and the first one that matches decides:

| # | Rule | Route |
|---|---|---|
| 1 | A mandatory field is missing (policy number, policyholder, date, location or description of the loss, and the VIN or plate for auto claims) | Manual review |
| 2 | The loss description contains a fraud-indicator term (*staged, inconsistent, deliberate, unclear, fabricated, contradictory…*, matched as whole words) | Investigation |
| 3 | Anyone involved has an injury recorded | Specialist |
| 4 | The estimate is under the fast-track limit (`CLAIMGATE_FAST_TRACK_LIMIT`, default $25,000) | Fast track |
| 5 | Anything else, including claims with no estimate | Manual review |

The missing-field check is done in code, on top of whatever the model reports, so a model that claims "nothing missing" can't push an incomplete claim through. See `src/claimgate/routing.py`.

## Extraction

- **LLM:** any OpenAI-compatible chat API. Set `NVIDIA_API_KEY` (NVIDIA NIM, `meta/llama-3.3-70b-instruct`), `GROQ_API_KEY` (Groq, `llama-3.3-70b-versatile`) or `OPENAI_API_KEY`, or point `CLAIMGATE_LLM_BASE_URL` / `CLAIMGATE_LLM_MODEL` / `CLAIMGATE_LLM_API_KEY` anywhere else.
  - The reply is validated against the claim schema (pydantic). If it doesn't fit, the model gets one retry with the validation errors.
  - Markdown fences and `<think>` blocks are stripped.
  - A bad key, rate limiting or a second invalid reply returns a clear 502.
- **Offline form reader:** used when no key is set. It reads labelled FNOL forms in ACORD style:
  - `KEY: value` pairs, several on one line
  - section headings and multi-line narratives
  - `INJURED PARTY 1: Name (Role)` blocks, witness lists, and damage paragraphs with an estimate inside

  Free-form letters need the LLM.

## The app

A single-page app with no build step (`web/`):

- **Overview:** claims processed, average processing time, claims waiting on data, straight-through rate, queue mix, and a searchable claims table.
- **Queues:** one view per route, with counts in the sidebar.
- **New claim:** drag and drop or file picker. A five-step pipeline (received, read, extract, validate, route) shows where a failure happened. Bundled sample documents are one click away.
- **Claim drawer** (`#/claim/CG-2026-0001`):
  - the decision and reason, and the rule trace with the deciding rule marked
  - missing fields; policy, incident and narrative, with fraud terms highlighted
  - parties with injuries, and assets with VIN or plate and estimates
  - extractor and timings, the document text and raw JSON, a JSON download, and delete

Claims are stored in the browser's `localStorage`, so the server stays stateless.

`POST /api/process` is rate-limited per IP with a sliding window: 5 per minute by default, and 30 per minute for other `/api` calls. Over the limit you get a 429 with `Retry-After`. Set `CLAIMGATE_TRUST_PROXY=1` behind a proxy that sets `X-Forwarded-For`.

## Run

```bash
uv sync
uv run claimgate                   # http://127.0.0.1:8061
NVIDIA_API_KEY=nvapi-... uv run claimgate
```

Docker:

```bash
docker compose up -d --build       # reads NVIDIA_API_KEY / GROQ_API_KEY from your shell or .env
```

Render: `render.yaml` is a blueprint for a Docker web service. Add `NVIDIA_API_KEY` in the dashboard.

## API

| Method | Path | |
|---|---|---|
| `POST` | `/api/process` | multipart `file` (.pdf or .txt, up to `CLAIMGATE_MAX_MB`, default 10). Returns `{extraction, decision, extractor, document, timings}` |
| `GET` | `/api/health` | which extractor is active, the fast-track limit, max upload size |
| `GET` | `/api/samples`, `/api/samples/{name}` | bundled sample documents |

Errors: 400 (wrong type, empty, not really a PDF), 413 (too large), 422 (unreadable or scanned PDF with no text), 429 (rate limit), 502 (model failure).

## Samples

`samples/` holds seven documents, one per outcome:

- a parking-lot fender-bender (fast track)
- an intersection crash with two injured people (specialist)
- a kitchen fire with inconsistent accounts (investigation)
- a $46,800 total loss (manual review)
- a hail claim with no policy number, date or VIN (manual review)
- a blank form
- a burst-pipe claim as a real PDF (fast track)

`samples/make_pdf.py` builds that PDF without any PDF library.

## Tests

```bash
uv run pytest -q
```

The tests cover every sample's route and the rule priority order, plus the threshold edges and whole-word fraud matching. They check that narrative injuries are found and that negations like "no one was hurt" are respected, and they test the PDF/TXT edge cases and the sliding window with a fake clock. The API tests run against a fake OpenAI-compatible server: schema-error retry, routing overriding a model that hides missing fields, a rejected key and the 429 path.

## License

MIT
