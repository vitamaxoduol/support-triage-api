# Architecture

`support_triage/` is the application package. Each folder has one job:

| Path | Contents |
|---|---|
| `main.py` | Creates the app, adds the routes, and turns errors into safe responses |
| `api/` | HTTP routes. `dependencies.py` holds staff tokens, sessions and the provider |
| `services/` | The rules: `triage.py` checks model output and sets the queue and review flags; `tickets.py` handles stored conversations, retries and staff reviews; `redaction.py` masks personal data; `drafts.py` checks draft wording |
| `providers/` | `base.py` defines what a provider offers, `prompts.py` the prompts, `gemini.py` the model used by the API, `claude_code.py` an option for the benchmark only |
| `schemas/` | Pydantic shapes: `triage.py` for categories, queues and model output, `tickets.py` for stored tickets |
| `models/` | SQLAlchemy tables |
| `database.py` | The database connection |
| `demo.py`, `evaluate.py`, `benchmark.py` | Commands, run with `python -m support_triage.<name>` |

Outside the package:

| Path | Contents |
|---|---|
| `migrations/` | Alembic migrations |
| `evaluation/` | Benchmark messages and saved results |
| `examples/` | Fictional example tickets |
| `tests/` | Offline tests, and PostgreSQL tests that need `TEST_DATABASE_URL` |
| `docs/` | This page and the [evaluation](evaluation.md) |

## Who may import what

`api` uses `services`, which use `providers` and `models`. All of them may use `schemas`.
Nothing in `services` knows about HTTP routes, so the commands and tests can use the same
rules without a server.

## One stored message, step by step

1. `api/tickets.py` checks the staff token and the request.
2. `services/tickets.py` masks the message, saves it and marks the ticket pending.
3. `services/triage.py` sends the masked conversation to the provider, outside any database
   transaction, and checks the answer. Python sets the queue and the review flags.
4. `services/drafts.py` checks the draft. A risky draft is withheld.
5. `services/tickets.py` saves the decision, unless the ticket changed in the meantime.
