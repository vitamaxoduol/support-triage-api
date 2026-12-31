"""PostgreSQL tests. Fakes prove application behavior, not model accuracy."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from sqlalchemy.orm import Session

from support_triage import demo
from support_triage.demo import CONTROL, CONVERSATION, EXPECTED_QUEUES, SIMULATED_REPLIES
from support_triage.main import app
from support_triage.models import RoutingDecision
from support_triage.providers.base import TriageError
from support_triage.providers.gemini import get_provider

WAIT = 10  # Upper bound for a synchronization event, never a fixed delay.


class FakeProvider:
    """Records what it received and answers through the real validation code."""

    model = "fake-model"

    def __init__(self):
        self.calls = []
        self.hooks = {}  # Number of messages received -> function returning a reply or None.
        self.community_reply = None

    def generate_conversation(self, messages):
        texts = tuple(message.text for message in messages)
        assert [message.message_id for message in messages] == list(range(1, len(texts) + 1))
        self.calls.append(texts)
        reply = self.hooks[len(texts)]() if len(texts) in self.hooks else None
        return reply or SIMULATED_REPLIES[texts]

    def generate_community(self, messages):
        self.calls.append(tuple(message.text for message in messages))
        return self.community_reply


def failing(status=504, detail="Gemini request timed out."):
    def fail():
        raise TriageError(status, detail)
    return fail


@pytest.fixture
def provider():
    fake = FakeProvider()
    app.dependency_overrides[get_provider] = lambda: fake
    return fake


@pytest.fixture
def api(client, provider, migrated_database, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", migrated_database)
    monkeypatch.setenv("STAFF_API_TOKEN", "test-token")
    client.headers["Authorization"] = "Bearer test-token"
    return client


@pytest.fixture
def db(migrated_database):
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        yield connection


def create(api, message=CONVERSATION[0], key=None, **extra):
    return api.post("/tickets", json={"message": message, **extra},
                    headers={"Idempotency-Key": key or str(uuid4())})


def reply(api, ticket_id, message, key=None):
    return api.post(f"/tickets/{ticket_id}/messages", json={"message": message},
                    headers={"Idempotency-Key": key or str(uuid4())})


def detail(api, ticket_id):
    response = api.get(f"/tickets/{ticket_id}")
    assert response.status_code == 200
    return response.json()


def expire_lease(db, ticket_id):
    db.execute("UPDATE tickets SET lease_expires_at = now() - interval '1 second' WHERE id = %s",
               [ticket_id])


# Conversation


def test_four_turns_and_history(api, provider):
    results = [create(api)]
    ticket_id = results[0].json()["ticket_id"]
    results += [reply(api, ticket_id, message) for message in CONVERSATION[1:]]
    assert [response.status_code for response in results] == [201] * 4
    bodies = [response.json() for response in results]
    assert [body["assigned_queue"] for body in bodies] == EXPECTED_QUEUES
    assert [body["previous_queue"] for body in bodies] == [None, *EXPECTED_QUEUES[:3]]
    assert bodies[2] == {
        "ticket_id": ticket_id, "message_id": 3, "policy": "standard", "version": 3,
        "routing_state": "routed", "superseded": False,
        "previous_queue": "account-support", "assigned_queue": "technical-support",
        "category": "technical", "active_issue": "The invoice PDF opens a blank page.",
        "evidence": [{"message_id": 3, "quote": "clicking Download PDF gives me a blank page"}],
        "draft_reply": "Which browser were you using when the blank page appeared?",
        "language": None, "review_required": False, "review_reasons": [],
        "source": "model", "draft_withheld": False,
    }
    assert bodies[3]["evidence"][0]["message_id"] == 3
    assert provider.calls == [tuple(CONVERSATION[:count]) for count in range(1, 5)]

    history = detail(api, ticket_id)
    assert [message["text"] for message in history["messages"]] == CONVERSATION
    assert [message["message_id"] for message in history["messages"]] == [1, 2, 3, 4]
    assert [item["assigned_queue"] for item in history["decisions"]] == EXPECTED_QUEUES
    assert [item["version"] for item in history["decisions"]] == [1, 2, 3, 4]
    assert {(item["source"], item["model"], item["prompt_version"])
            for item in history["decisions"]} == {("model", "fake-model", "conversation-v1")}


def test_standalone_control_shares_no_history(api, provider):
    create(api)
    body = create(api, CONTROL).json()
    assert body["assigned_queue"] == "manual-review"
    assert body["routing_state"] == "routed"
    assert body["review_reasons"] == ["unclear_request"]
    assert body["draft_reply"].count("?") == 1
    assert provider.calls[-1] == (CONTROL,)


def test_community_policy_is_fixed_for_the_ticket(api, provider):
    first, second = "Payment yangu bado haijaingia kwa M-Pesa.", "Kuna habari yoyote mpya?"
    provider.community_reply = json.dumps({
        "category": "payment_issue", "language": "mixed", "summary": "Payment is missing.",
        "evidence": [{"message_id": 1, "quote": "bado haijaingia"}],
        "draft_reply": "Ulitarajia payment hiyo tarehe gani?",
        "review_signals": ["payment_dispute"],
    })
    body = create(api, first, policy="community").json()
    assert (body["policy"], body["assigned_queue"], body["language"]) == (
        "community", "payments-support", "mixed")
    body = reply(api, body["ticket_id"], second).json()
    assert body["active_issue"] == "Payment is missing."
    assert body["review_reasons"] == ["payment_dispute"]
    assert provider.calls[-1] == (first, second)
    assert api.post(f"/tickets/{body['ticket_id']}/messages",
                    json={"message": "x", "policy": "standard"},
                    headers={"Idempotency-Key": "k"}).status_code == 422
    history = detail(api, body["ticket_id"])
    assert history["policy"] == "community"
    assert {item["prompt_version"] for item in history["decisions"]} == {"community-v1"}


# Validation and access


@pytest.mark.parametrize("change", [
    {"evidence": [{"message_id": 1, "quote": "an invented quote"}]},
    {"evidence": [{"message_id": 2, "quote": "I cannot get past sign-in"}]},
    {"evidence": [{"message_id": 1, "quote": " "}]},
    {"evidence": []},
    {"category": "sales"},
    {"active_issue": " "},
    {"assigned_queue": "billing-support"},
])
def test_invalid_model_output_fails_the_analysis(api, provider, change):
    bad = json.dumps({**json.loads(SIMULATED_REPLIES[(CONVERSATION[0],)]), **change})
    provider.hooks[1] = lambda: bad
    response = create(api)
    assert response.status_code == 502
    assert response.json()["detail"] == "Gemini returned invalid output."
    history = detail(api, response.json()["ticket_id"])
    assert (history["routing_state"], history["assigned_queue"]) == ("failed", None)
    assert history["decisions"] == []


def test_evidence_from_another_ticket_is_rejected(api, provider):
    other = create(api).json()["ticket_id"]
    provider.hooks[1] = lambda: SIMULATED_REPLIES[(CONVERSATION[0],)]  # Quotes the other ticket.
    response = create(api, CONTROL)
    assert response.status_code == 502
    assert response.json()["ticket_id"] != other


@pytest.mark.parametrize("body", [
    {}, {"message": " "}, {"message": "x" * 5001}, {"message": "a\x00b"}, {"message": 1},
    {"message": "x", "policy": "other"}, {"message": "x", "extra": 1},
])
def test_invalid_bodies_store_nothing(api, provider, db, body):
    before = db.execute("SELECT count(*) FROM tickets").fetchone()
    headers = {"Idempotency-Key": str(uuid4())}
    assert api.post("/tickets", json=body, headers=headers).status_code == 422
    assert provider.calls == []
    assert db.execute("SELECT count(*) FROM tickets").fetchone() == before


@pytest.mark.parametrize("headers", [
    {}, {"Idempotency-Key": ""}, {"Idempotency-Key": "has space"}, {"Idempotency-Key": "k" * 256},
])
def test_idempotency_key_is_required_on_both_writes(api, provider, headers):
    for path in ("/tickets", f"/tickets/{uuid4()}/messages"):
        assert api.post(path, json={"message": "x"}, headers=headers).status_code == 422
    assert provider.calls == []


def test_unknown_ticket(api, provider):
    assert reply(api, uuid4(), "x").status_code == 404
    assert api.get(f"/tickets/{uuid4()}").status_code == 404
    assert api.get("/tickets/not-an-id").status_code == 404
    assert provider.calls == []


def test_staff_token_is_required_on_stored_tickets(api, provider, monkeypatch):
    ticket_id = create(api).json()["ticket_id"]
    calls = len(provider.calls)

    def statuses():
        return {create(api).status_code, reply(api, ticket_id, "x").status_code,
                api.get(f"/tickets/{ticket_id}").status_code}

    api.headers["Authorization"] = "Bearer wrong"
    assert statuses() == {401}
    del api.headers["Authorization"]
    assert statuses() == {401}
    monkeypatch.setenv("STAFF_API_TOKEN", " ")
    api.headers["Authorization"] = "Bearer "
    assert statuses() == {503}
    assert len(provider.calls) == calls


# Idempotency


def test_replays_add_nothing(api, provider):
    create_key, reply_key = str(uuid4()), str(uuid4())
    first = create(api, key=create_key)
    ticket_id = first.json()["ticket_id"]
    again = create(api, f"  {CONVERSATION[0]} ", key=create_key)  # Same after trimming.
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json() == again.json()
    second = reply(api, ticket_id, CONVERSATION[1], reply_key)
    assert reply(api, ticket_id, CONVERSATION[1], reply_key).json() == second.json()
    assert len(provider.calls) == 2

    late = create(api, key=create_key).json()
    assert (late["message_id"], late["version"], late["superseded"]) == (1, 2, True)
    history = detail(api, ticket_id)
    assert len(history["messages"]) == len(history["decisions"]) == 2


def test_reused_key_with_another_body_conflicts(api, provider):
    key = str(uuid4())
    ticket_id = create(api, key=key).json()["ticket_id"]
    assert create(api, "Different", key=key).status_code == 409
    assert create(api, key=key, policy="community").status_code == 409
    # Keys are scoped to the operation, so a reply may reuse the creation key.
    assert reply(api, ticket_id, CONVERSATION[1], key).status_code == 201
    assert reply(api, ticket_id, "Different", key).status_code == 409
    assert len(provider.calls) == 2


@pytest.mark.parametrize("operation", ["create", "reply"])
def test_concurrent_duplicates_are_stored_and_analyzed_once(api, provider, operation):
    key = str(uuid4())
    if operation == "create":
        size = 1
        def send(_):
            return create(api, key=key)
    else:
        size = 2
        ticket_id = create(api).json()["ticket_id"]
        def send(_):
            return reply(api, ticket_id, CONVERSATION[1], key)
    started, release = threading.Event(), threading.Event()

    def hold():
        started.set()
        assert release.wait(WAIT)

    provider.hooks[size] = hold
    with ThreadPoolExecutor(6) as pool:
        futures = [pool.submit(send, n) for n in range(6)]
        try:
            assert started.wait(WAIT)
            # The five duplicates return while the first is still being analyzed.
            for _, future in zip(range(5), as_completed(futures, timeout=WAIT)):
                assert future.result().json()["routing_state"] == "pending"
        finally:
            release.set()
        responses = [future.result(WAIT) for future in futures]
    assert sorted(response.status_code for response in responses) == [200] * 5 + [201]
    assert {response.json()["routing_state"] for response in responses
            if response.status_code == 200} == {"pending"}
    assert len({response.json()["ticket_id"] for response in responses}) == 1
    history = detail(api, responses[0].json()["ticket_id"])
    assert len(history["messages"]) == len(history["decisions"]) == size
    assert len(provider.calls) == size


# Failure and recovery


@pytest.mark.parametrize(("status", "message"), [
    (503, "Gemini credentials are missing."), (503, "Gemini quota is exhausted."),
    (504, "Gemini request timed out."), (502, "Gemini request failed."),
])
def test_failure_keeps_the_message_and_the_same_key_retries(api, provider, status, message):
    ticket_id = create(api).json()["ticket_id"]
    key = str(uuid4())
    provider.hooks[2] = failing(status, message)
    response = reply(api, ticket_id, CONVERSATION[1], key)
    assert response.status_code == status
    assert response.json() == {"detail": message, "ticket_id": ticket_id,
                               "message_id": 2, "routing_state": "failed"}
    history = detail(api, ticket_id)
    assert (history["routing_state"], history["assigned_queue"]) == ("failed", "account-support")
    assert len(history["messages"]) == 2 and len(history["decisions"]) == 1

    provider.hooks.clear()
    retried = reply(api, ticket_id, CONVERSATION[1], key)
    assert retried.status_code == 200
    assert (retried.json()["routing_state"], retried.json()["version"]) == ("routed", 2)
    history = detail(api, ticket_id)
    assert len(history["messages"]) == len(history["decisions"]) == 2


def test_failed_creation_can_be_retried(api, provider):
    key = str(uuid4())
    provider.hooks[1] = failing()
    ticket_id = create(api, key=key).json()["ticket_id"]
    provider.hooks.clear()
    retried = create(api, key=key)
    assert retried.status_code == 200
    assert retried.json()["ticket_id"] == ticket_id
    assert retried.json()["routing_state"] == "routed"


def test_new_message_recovers_a_failed_ticket(api, provider):
    provider.hooks[1] = failing()
    ticket_id = create(api).json()["ticket_id"]
    body = reply(api, ticket_id, CONVERSATION[1]).json()
    assert (body["routing_state"], body["previous_queue"]) == ("routed", None)
    assert provider.calls[-1] == tuple(CONVERSATION[:2])


def test_abandoned_attempt_is_reclaimed_and_cannot_finish_later(api, provider, db):
    """The first attempt outlives its lease, a retry wins, then the first returns."""
    key = str(uuid4())
    ticket_id = create(api).json()["ticket_id"]
    started, release = threading.Event(), threading.Event()

    def hold():
        started.set()
        assert release.wait(WAIT)
        return json.dumps({**json.loads(SIMULATED_REPLIES[tuple(CONVERSATION[:2])]),
                           "category": "billing"})

    provider.hooks[2] = hold
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(reply, api, ticket_id, CONVERSATION[1], key)
        try:
            assert started.wait(WAIT)
            pending = reply(api, ticket_id, CONVERSATION[1], key).json()
            assert pending["routing_state"] == "pending"
            assert pending["assigned_queue"] == "account-support"  # Historical queue.
            assert pending["category"] is None
            assert len(provider.calls) == 2  # A live lease is not taken over.

            provider.hooks.clear()
            expire_lease(db, ticket_id)
            assert reply(api, ticket_id, CONVERSATION[1], key).json()["routing_state"] == "routed"
        finally:
            release.set()
        assert first.result(WAIT).json()["assigned_queue"] == "account-support"
    history = detail(api, ticket_id)
    assert [item["category"] for item in history["decisions"]] == ["account_access"] * 2
    assert len(history["messages"]) == 2


def test_abandoned_attempt_cannot_finish_while_the_retry_is_running(api, provider, db):
    """Same version, still pending: only the attempt ID tells the two apart."""
    key = str(uuid4())
    ticket_id = create(api).json()["ticket_id"]
    good = SIMULATED_REPLIES[tuple(CONVERSATION[:2])]
    replies = [json.dumps({**json.loads(good), "category": "billing"}), good]
    started = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    order = iter(range(2))

    def hold():
        attempt = next(order)
        started[attempt].set()
        assert release[attempt].wait(WAIT)
        return replies[attempt]

    provider.hooks[2] = hold
    with ThreadPoolExecutor(2) as pool:
        try:
            first = pool.submit(reply, api, ticket_id, CONVERSATION[1], key)
            assert started[0].wait(WAIT)
            expire_lease(db, ticket_id)
            retry = pool.submit(reply, api, ticket_id, CONVERSATION[1], key)
            assert started[1].wait(WAIT)
            release[0].set()
            assert first.result(WAIT).json()["routing_state"] == "pending"
            assert len(detail(api, ticket_id)["decisions"]) == 1
        finally:
            for event in release:
                event.set()
        assert retry.result(WAIT).json()["category"] == "account_access"
    assert len(detail(api, ticket_id)["decisions"]) == 2


# Stale results


@pytest.mark.parametrize("outcome", ["success", "failure"])
@pytest.mark.parametrize("newer", ["completed", "failed"])
def test_late_result_never_overwrites_a_newer_message(api, provider, outcome, newer):
    ticket_id = create(api).json()["ticket_id"]
    started, release = threading.Event(), threading.Event()

    def hold():
        started.set()
        assert release.wait(WAIT)
        if outcome == "failure":
            failing()()

    provider.hooks[2] = hold
    if newer == "failed":
        provider.hooks[3] = failing()
    with ThreadPoolExecutor(1) as pool:
        second = pool.submit(reply, api, ticket_id, CONVERSATION[1])
        try:
            assert started.wait(WAIT)
            third = reply(api, ticket_id, CONVERSATION[2])
            assert third.status_code == (201 if newer == "completed" else 504)
        finally:
            release.set()
        late = second.result(WAIT)

    state, queue, versions = (
        ("routed", "technical-support", [1, 3]) if newer == "completed"
        else ("failed", "account-support", [1])
    )
    assert late.status_code == 201  # Its message was added; its result was discarded.
    assert late.json()["superseded"] is True
    assert (late.json()["message_id"], late.json()["version"]) == (2, 3)
    assert (late.json()["routing_state"], late.json()["assigned_queue"]) == (state, queue)
    history = detail(api, ticket_id)
    assert [message["text"] for message in history["messages"]] == CONVERSATION[:3]
    assert (history["routing_state"], history["assigned_queue"]) == (state, queue)
    assert [item["version"] for item in history["decisions"]] == versions


# Storage


@pytest.mark.parametrize("policy", ["standard", "community"])
def test_nul_in_model_output_fails_the_analysis_and_can_be_retried(api, provider, policy):
    """PostgreSQL cannot store NUL, so it must not reach the database."""
    good = json.loads(SIMULATED_REPLIES[(CONVERSATION[0],)])
    if policy == "community":
        good["summary"] = good.pop("active_issue")
        good.update(language="en", review_signals=[])
    bad = json.dumps({**good, "draft_reply": "Hello\x00there"})
    provider.hooks[1] = lambda: bad
    provider.community_reply = bad
    key = str(uuid4())
    response = create(api, key=key, policy=policy)
    assert response.status_code == 502
    assert response.json()["routing_state"] == "failed"

    provider.hooks[1] = lambda: json.dumps(good)
    provider.community_reply = json.dumps(good)
    assert create(api, key=key, policy=policy).json()["routing_state"] == "routed"


def test_response_is_consistent_while_an_analysis_finishes(api, provider, db, monkeypatch):
    """The analysis tries to finish between a replay's ticket and decision reads."""
    started, release = threading.Event(), threading.Event()

    def hold():
        started.set()
        assert release.wait(WAIT)

    provider.hooks[1] = hold
    key = str(uuid4())
    real_get = Session.get
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(create, api, key=key)

        def get(self, entity, *args, **kwargs):
            if entity is RoutingDecision and not release.is_set():
                release.set()
                deadline = time.monotonic() + WAIT
                # Continue once the analysis has committed or is waiting for our lock.
                while not first.done() and not db.execute(
                    "SELECT 1 FROM pg_stat_activity"
                    " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                ).fetchone():
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
            return real_get(self, entity, *args, **kwargs)

        try:
            assert started.wait(WAIT)
            monkeypatch.setattr(Session, "get", get)
            replay = create(api, key=key).json()
            assert release.is_set()  # The replay reached the decision read.
        finally:
            release.set()
        assert first.result(WAIT).json()["routing_state"] == "routed"
    assert replay["routing_state"] == "pending"
    assert replay["category"] is None


def test_migration_matches_models_and_reverses(migrated_database, alembic_config, monkeypatch, db):
    monkeypatch.setenv("DATABASE_URL", migrated_database)
    command.check(alembic_config)  # Raises if the models and migration differ.
    command.downgrade(alembic_config, "base")
    assert db.execute("SELECT to_regclass('tickets')").fetchone() == (None,)
    command.upgrade(alembic_config, "head")
    command.check(alembic_config)


def test_database_enforces_the_rules(api, db):
    ticket_id = create(api).json()["ticket_id"]
    for statement, error in [
        ("INSERT INTO messages (ticket_id, sequence, ticket_version, body) "
         "VALUES (%s, 1, 1, 'x')", psycopg.errors.UniqueViolation),
        ("INSERT INTO routing_decisions SELECT * FROM routing_decisions WHERE ticket_id = %s",
         psycopg.errors.UniqueViolation),
        ("UPDATE tickets SET routing_state = 'pending' WHERE id = %s",
         psycopg.errors.CheckViolation),
        ("DELETE FROM tickets WHERE id = %s", psycopg.errors.ForeignKeyViolation),
    ]:
        with pytest.raises(error):
            db.execute(statement, [ticket_id])


def test_demo(migrated_database, monkeypatch, capsys):
    monkeypatch.setattr(demo, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("DATABASE_URL", migrated_database)
    monkeypatch.setenv("STAFF_API_TOKEN", "test-token")
    monkeypatch.setenv("STAFF_TOKENS", "")
    assert demo.main([]) == 0
    printed = capsys.readouterr().out
    assert "SIMULATED" in printed
    assert "by staff (demo-reviewer)" in printed
    assert "Withheld: True" in printed
    assert "superseded=True, queue stays technical-support" in printed
