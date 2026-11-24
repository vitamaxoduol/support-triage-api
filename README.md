# support-triage-api

> My renewal was charged twice, but I only received one invoice.

Illustrative response from `POST /tickets/triage` (not a recorded model result):

```json
{
  "category": "billing",
  "assigned_queue": "billing-support",
  "summary": "The customer reports two renewal charges and one invoice.",
  "evidence_quote": "My renewal was charged twice",
  "draft_reply": "Could you share the invoice number so our billing team can check the two charges?"
}
```

A local FastAPI service using Pydantic v2 and Google's official `google-genai`
SDK. Gemini proposes a classification and reply; Python validates the output and
assigns the queue. Drafts require human review. Nothing is sent to customers and
no accounts are changed.

## Try it

From the repository root, with Python 3.12 and a POSIX shell:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

Edit `.env` and set `GEMINI_API_KEY` to your Gemini API key. Leave it blank to
try startup, validation, and offline tests without credentials. `.env` and other
local `.env.*` files are ignored by Git; `.env.example` contains no secrets.

Run the offline tests:

```bash
python -m pytest
```

The suite removes API keys and blocks network sockets; Unix sockets remain
available for the in-process TestClient's event loop. No Gemini calls are made.

Start the server:

```bash
python -m uvicorn support_triage.main:app --env-file .env --host 127.0.0.1 --port 8000
```

`--env-file .env` explicitly loads the configuration through `python-dotenv`.
Already-exported environment variables take precedence. The client is created
only when a valid ticket is submitted, so startup needs no credentials.

In another terminal, submit your first ticket:

```bash
curl -i http://127.0.0.1:8000/tickets/triage \
  -H 'Content-Type: application/json' \
  -d '{"message":"My renewal was charged twice, but I only received one invoice."}'
```

Check validation without a key (expect HTTP 422):

```bash
curl -i http://127.0.0.1:8000/tickets/triage \
  -H 'Content-Type: application/json' \
  -d '{"message":"   "}'
```

Interactive API documentation: <http://127.0.0.1:8000/docs>.

## Routing and validation

| Category | Assigned queue | Current request |
| --- | --- | --- |
| `billing` | `billing-support` | Charges, invoices, subscriptions, refunds |
| `account_access` | `account-support` | Sign-in, lockouts, password resets, verification codes |
| `technical` | `technical-support` | A feature fails, errors, or behaves unexpectedly |
| `unclear` | `manual-review` | Insufficient detail or independent issues without a primary request |

T06 needs account access restored before the customer can download an invoice,
so it goes to account support. T09 can already sign in and open invoices; the PDF
download feature fails, so it goes to technical support. Resolved background
issues do not determine the route. Unclear requests get one focused clarifying
question in the draft.

`message` is the only accepted request field. It must be a string of 1–5,000
characters after surrounding whitespace is trimmed. Invalid requests return
422 before Gemini is called. Python checks the category, nonblank output fields,
and an exact, case-sensitive, contiguous evidence quote from the trimmed message.
Unexpected output fields are rejected, including a model-supplied queue.

| Status | Meaning |
| --- | --- |
| 422 | Invalid request |
| 503 | Missing credentials or exhausted Gemini quota/rate limit |
| 504 | Gemini timeout |
| 502 | Malformed output or another upstream failure, including rejected credentials |

Provider errors have short fixed messages with no ticket text or credentials.
They are never converted into successful `manual-review` responses.

## Gemini configuration

The default model ID is `gemini-3.8-flash`, configurable using `GEMINI_MODEL`.
Google documents [structured output support for this Flash model](https://aistudio.google.com/docs/models/gemini-3.8-flash).
The request uses the [SDK's Pydantic response schema](https://googleapis.github.io/python-genai/#json-response-schema)
and the Gemini Developer API's `v1beta` endpoint. Each request has a 30-second
SDK timeout and one attempt (automatic retries disabled).

The system instruction treats ticket text as untrusted customer data and forbids
claims that refunds, unlocks, fixes, or other actions were performed. It contains
the routing policy, but no evaluation tickets or per-ticket expected labels.
Schema and quote checks cannot prove that a classification or draft is correct;
human review remains necessary, including for misleading or adversarial tickets.

## Evaluate the 12 fictional tickets

With the virtual environment active, run:

```bash
python -m support_triage.evaluate
```

This command loads the root `.env`, reads `examples/tickets.json`, and passes only
each message through the same `triage_ticket` function used by the endpoint. No
running server is required. Each row shows ID, expected queue, actual queue, and
PASS/FAIL/ERROR. It prints the model ID, UTC date, correct routes out of 12, and
provider error count. Failed calls stay in the denominator. Exit code 0 means
all routes matched; 1 means at least one mismatch or error. Model outputs can vary
between runs. Only these fictional tickets are submitted by this command.

Verification on **2026-11-24**, configured model **`gemini-3.8-flash`**:

- All **52 offline tests passed** with network access blocked, including actual
  SDK serialization over an in-memory HTTP transport (see tests and CI).
- The documented server command started successfully without credentials;
  the whitespace-only curl request returned **422**.
- Live evaluation could not complete: `GEMINI_API_KEY` was absent. The command
  printed 12 missing-credential errors and `Correct routes: 0/12; provider errors: 12`.
  **This is not a model accuracy score.** No live predictions or mismatches were
  observed. Set the key and rerun the command above to measure routing accuracy.
- Fake-provider tests verify backend behavior and evaluation accounting only;
  their results are never reported as model accuracy.

## Code map

- `support_triage/main.py`: endpoint and HTTP error handling.
- `support_triage/schemas.py`: request/output schemas and fixed queue mapping.
- `support_triage/provider.py`: lazy Gemini calls, policy, timeout, safe errors.
- `support_triage/triage.py`: shared output validation and queue assignment.
- `support_triage/evaluate.py`: evaluation command.
- `tests/`: offline endpoint, SDK adapter, and evaluation tests.

Dependencies are pinned in `requirements.txt`. GitHub Actions runs the offline
suite on Python 3.12. V1 has one business endpoint and no database, frontend,
authentication, deployment, or help-desk integrations.
