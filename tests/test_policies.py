"""Policy search and cited replies. Fakes prove application behavior, not model accuracy."""

import json
from collections import Counter
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from support_triage import policies as command
from support_triage.database import session_factory
from support_triage.main import app
from support_triage.providers.base import TriageError
from support_triage.providers.embeddings import (
    DIMENSIONS,
    EMBEDDING_MODEL,
    GeminiEmbedder,
    get_embedder,
)
from support_triage.providers.gemini import GeminiProvider
from support_triage.providers.prompts import policy_reply_instruction
from support_triage.schemas import CustomerMessage, PolicySectionMatch
from support_triage.services.drafts import wrong_language
from support_triage.services.policies import (
    MIN_SCORE,
    cosine,
    load_sections,
    outdated,
    rank,
    update_index,
)
from support_triage.services.policy_replies import ask
from support_triage.services.redaction import redact
from test_reviews import community_reply
from test_tickets import api, create, db, detail, failing, provider, reply  # noqa: F401

SECTIONS = load_sections()
IDS = sorted({item.section_id for item in SECTIONS})
MISSING = next(item for item in SECTIONS if item.key == ("missing-payments-1", "en"))
MISSING_SW = next(item for item in SECTIONS if item.key == ("missing-payments-1", "sw"))
QUESTION = "My money for March never came."


class FakeEmbedder:
    """Each section points its own way. A query points at the section named in its topics."""

    model = "fake-embedding"

    def __init__(self, topics=None):
        self.topics = topics or {}
        self.documents, self.queries = [], []

    def _vector(self, section_id):
        return [float(section_id == item) for item in IDS] + [float(section_id is None)]

    def embed_documents(self, documents):
        self.documents.append(list(documents))
        by_document = {item.document: item.section_id for item in SECTIONS}
        return [self._vector(by_document.get(document)) for document in documents]

    def embed_queries(self, queries):
        self.queries.append(list(queries))
        return [self._vector(self.topics.get(query)) for query in queries]


def answer(section=MISSING, **change):
    return json.dumps({
        "answered": True,
        "draft_reply": "Payments count as missing after the 10th. Which month is missing?",
        "citations": [{"section_id": section.section_id, "quote": section.body[:50]}], **change})


DECLINED = json.dumps({"answered": False, "draft_reply": "", "citations": []})


# Policies and questions


def test_policies_match_in_both_languages():
    english = [item for item in SECTIONS if item.language == "en"]
    kiswahili = [item for item in SECTIONS if item.language == "sw"]
    assert [item.section_id for item in english] == [item.section_id for item in kiswahili]
    assert len(IDS) == 16
    assert all(item.title and item.heading and item.body for item in SECTIONS)
    assert MISSING.title == "Missing and wrong payments"
    assert MISSING.heading == "Reporting a missing payment"
    assert "\n" not in MISSING.body  # Quotes must not depend on line breaks in the file.


def test_questions_cover_every_section_once_per_language_group():
    questions = command.load_questions()
    assert len({item["id"] for item in questions}) == len({q["question"] for q in questions}) == 60
    assert {item["expected_section"] for item in questions} - {None} == set(IDS)
    test = [item for item in questions if item["split"] == "test"]
    per_section = Counter(item["expected_section"] for item in test)
    assert per_section.pop(None) == 8 and set(per_section.values()) == {2}
    assert all(redact(item["question"]) == item["question"] for item in questions)


# Ranking


def test_ranking_takes_the_best_language_and_query():
    scores = [{("a", "en"): 0.5, ("a", "sw"): 0.9, ("b", "en"): 0.8}, {("b", "en"): 0.95}]
    assert rank(scores, 0.6) == [("b", 0.95), ("a", 0.9)]
    assert rank(scores, 0.92) == [("b", 0.95)]
    assert rank(scores, 0.99) == []
    assert rank(scores, 0.0, top=1) == [("b", 0.95)]


def test_cosine():
    assert cosine([3.0, 0.0], [5.0, 0.0]) == pytest.approx(1)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0


# Gemini


@pytest.fixture
def gemini(monkeypatch):
    constructor = MagicMock()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("support_triage.providers.gemini.genai.Client", constructor)
    return constructor.return_value.__enter__.return_value.models


def test_each_text_is_embedded_separately(gemini):
    vectors = [[0.1] * DIMENSIONS, [0.2] * DIMENSIONS]
    gemini.embed_content.return_value = SimpleNamespace(
        embeddings=[SimpleNamespace(values=vector) for vector in vectors])
    assert GeminiEmbedder().embed_documents([("T1", "one"), ("T2", "two")]) == vectors
    sent = gemini.embed_content.call_args.kwargs
    # A list of plain strings would return one merged vector.
    assert [[part.text for part in item.parts] for item in sent["contents"]] == [
        ["title: T1 | text: one"], ["title: T2 | text: two"]]
    assert sent["model"] == EMBEDDING_MODEL
    GeminiEmbedder().embed_queries(["a", "b"])
    assert gemini.embed_content.call_args.kwargs["contents"][0].parts[0].text == (
        "task: search result | query: a")


@pytest.mark.parametrize("values", [
    [], [[0.1] * DIMENSIONS], [[0.1] * DIMENSIONS, [0.1]], [[0.1] * DIMENSIONS, None]])
def test_missing_or_merged_embeddings_are_rejected(gemini, values):
    gemini.embed_content.return_value = SimpleNamespace(
        embeddings=[SimpleNamespace(values=value) for value in values])
    with pytest.raises(TriageError, match="invalid embeddings"):
        GeminiEmbedder().embed_queries(["one", "two"])


def test_embedding_errors_are_safe(gemini, monkeypatch):
    gemini.embed_content.side_effect = RuntimeError("SECRET")
    with pytest.raises(TriageError) as caught:
        GeminiEmbedder().embed_queries(["one"])
    assert (caught.value.status_code, caught.value.detail) == (502, "Gemini request failed.")
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(TriageError, match="credentials are missing"):
        GeminiEmbedder().embed_queries(["one"])


def test_the_model_sees_messages_and_policies_as_data(gemini):
    gemini.generate_content.return_value = SimpleNamespace(text=answer(), usage_metadata=None)
    ask(GeminiProvider(), [CustomerMessage(message_id=1, text=QUESTION)], [match()])
    sent = gemini.generate_content.call_args.kwargs
    assert sent["config"].system_instruction == policy_reply_instruction("en")
    contents = json.loads(sent["contents"])
    assert contents["messages"] == [{"message_id": 1, "text": QUESTION}]
    assert set(contents["policies"][0]) == {"section_id", "title", "heading", "text"}


# Checking the answer


def match(section=MISSING):
    return PolicySectionMatch(section_id=section.section_id, title=section.title,
                              heading=section.heading, text=section.body, score=0.9)


def cite(section_id, quote):
    return answer(citations=[{"section_id": section_id, "quote": quote}])


@pytest.mark.parametrize("raw", [
    "not json",
    answer(citations=[]),
    answer(draft_reply=" "),
    answer(draft_reply="a\x00b"),
    cite(MISSING.section_id, " "),
    cite(MISSING.section_id, "Every customer is paid double."),
    cite(MISSING.section_id, MISSING.body[:50].upper()),
    cite("registration-1", MISSING.body[:50]),  # A real section that was not found.
    cite("made-up-1", MISSING.body[:50]),
    answer(approved=True),
])
def test_unsupported_answers_are_rejected(raw):
    provider = SimpleNamespace(generate_policy_reply=lambda *_: raw)
    with pytest.raises(TriageError, match="invalid output"):
        ask(provider, [CustomerMessage(message_id=1, text=QUESTION)], [match()])


# The endpoint, with PostgreSQL


@pytest.fixture
def embedder(db):  # noqa: F811
    db.execute("DELETE FROM policy_sections")
    fake = FakeEmbedder({QUESTION: "missing-payments-1"})
    app.dependency_overrides[get_embedder] = lambda: fake
    yield fake
    db.execute("DELETE FROM policy_sections")


@pytest.fixture
def desk(api, provider, embedder):  # noqa: F811
    """A server with an index, and a function that opens a community ticket."""
    update_index(session_factory(), embedder, SECTIONS)
    provider.policy_calls = []
    provider.policy_reply = answer()

    def generate_policy_reply(messages, policies, language):
        provider.policy_calls.append((messages, policies, language))
        if callable(provider.policy_reply):
            provider.policy_reply()
        return provider.policy_reply

    provider.generate_policy_reply = generate_policy_reply

    def open_ticket(message=QUESTION, **change):
        provider.community_reply = community_reply(
            evidence=[{"message_id": 1, "quote": message[:5]}], **change)
        response = create(api, message, policy="community")
        assert response.status_code == 201
        return response.json()["ticket_id"]
    return SimpleNamespace(
        api=api, provider=provider, embedder=embedder, open=open_ticket,
        suggest=lambda ticket_id, **kw: api.post(f"/tickets/{ticket_id}/policy-reply", **kw))


def test_a_reply_cites_policy_and_changes_nothing(desk):
    ticket_id = desk.open()
    before = detail(desk.api, ticket_id)
    response = desk.suggest(ticket_id)
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "ticket_id": ticket_id, "version": 1, "answered": True,
        "draft_reply": "Payments count as missing after the 10th. Which month is missing?",
        "citations": [{"section_id": "missing-payments-1", "quote": MISSING.body[:50]}],
        "sections": [{"section_id": "missing-payments-1", "title": MISSING.title,
                      "heading": MISSING.heading, "text": MISSING.body, "score": 1.0}],
        "draft_warnings": [],
    }
    assert detail(desk.api, ticket_id) == before


def test_no_model_call_when_no_policy_is_found(desk):
    body = desk.suggest(desk.open("Do you sell bicycles?")).json()
    assert (body["answered"], body["draft_reply"], body["sections"]) == (False, None, [])
    assert desk.provider.policy_calls == []


def test_the_model_can_decline(desk):
    desk.provider.policy_reply = DECLINED
    body = desk.suggest(desk.open()).json()
    assert (body["answered"], body["draft_reply"], body["citations"]) == (False, None, [])
    assert [item["section_id"] for item in body["sections"]] == ["missing-payments-1"]


@pytest.mark.parametrize("language", ["sw", "mixed"])
def test_kiswahili_customers_get_the_kiswahili_policy(desk, language):
    desk.provider.policy_reply = answer(MISSING_SW)
    body = desk.suggest(desk.open(language=language)).json()
    assert body["sections"][0]["text"] == MISSING_SW.body
    assert body["answered"]


def test_a_vague_follow_up_searches_for_the_unresolved_issue(desk):
    ticket_id = desk.open()
    desk.embedder.topics = {"The March payment is missing.": "missing-payments-1"}
    desk.provider.community_reply = community_reply(
        summary="The March payment is missing.", evidence=[{"message_id": 1, "quote": "My"}])
    reply(desk.api, ticket_id, "Any update?")
    body = desk.suggest(ticket_id).json()
    assert desk.embedder.queries[-1] == ["Any update?", "The March payment is missing."]
    assert (body["answered"], body["version"]) == (True, 2)
    messages, *_ = desk.provider.policy_calls[0]
    assert [message.text for message in messages] == [QUESTION, "Any update?"]


def test_numbers_are_masked_before_search(desk):
    desk.suggest(desk.open("My phone is 0712 345 678. Where is my money?"))
    assert desk.embedder.queries[-1][0] == "My phone is [PHONE]. Where is my money?"


def test_risky_replies_carry_a_warning(desk):
    desk.provider.policy_reply = answer(draft_reply="Your payment was approved.")
    assert desk.suggest(desk.open()).json()["draft_warnings"] == ["draft_claims_action"]


def test_a_reply_in_the_wrong_language_carries_a_warning(desk):
    desk.provider.policy_reply = answer(draft_reply="Malipo yako huhesabiwa baada ya tarehe 10.")
    assert desk.suggest(desk.open()).json()["draft_warnings"] == ["draft_wrong_language"]


ENGLISH_DRAFT = "You should keep the extra money and report it."
KISWAHILI_DRAFT = "Unapaswa kuweka pesa za ziada na kuripoti."


@pytest.mark.parametrize("message,draft,expected", [
    ("I received this month's support two times.", KISWAHILI_DRAFT, True),
    ("I received this month's support two times.", ENGLISH_DRAFT, False),
    ("Nimepata pesa zaidi ya kawaida.", ENGLISH_DRAFT, True),
    ("Nimepata pesa zaidi ya kawaida.", KISWAHILI_DRAFT, False),
    ("I got an SMS, but my M-Pesa balance has not changed.", KISWAHILI_DRAFT, True),
    # A quoted button name does not change the language of the draft.
    ("Nimesahau PIN yangu.", 'Chagua "I forgot my PIN" kwenye ukurasa wa kuingia, ikiwa una simu yako.',
     False),
    # Both languages, or neither: the message does not say which one is right.
    ("Can my neighbour anichukulie pesa this month?", ENGLISH_DRAFT, False),
    ("Bonjour, où est mon argent ?", ENGLISH_DRAFT, False),
])
def test_wrong_language(message, draft, expected):
    assert wrong_language(message, draft) is expected


@pytest.mark.parametrize("message,language", [
    ("Can I spend it?", "en"),
    ("Nimesahau nywila yangu.", "sw"),
    ("Can my neighbour anichukulie pesa this month?", None),
    ("Bonjour", None),
])
def test_python_tells_the_model_which_language_to_use(message, language):
    asked = []
    provider = SimpleNamespace(
        generate_policy_reply=lambda *sent: asked.append(sent[2]) or DECLINED)
    earlier = CustomerMessage(message_id=1, text="Nimepata pesa mara mbili.")
    ask(provider, [earlier, CustomerMessage(message_id=2, text=message)], [match()])
    assert asked == [language]
    # An English question must not bring Kiswahili examples with it.
    assert ("unapaswa" in policy_reply_instruction(language)) == (language == "sw")


def test_labelled_messages_are_not_mistaken_for_the_other_language():
    drafts = {"en": ENGLISH_DRAFT, "sw": KISWAHILI_DRAFT}
    rows = [json.loads(line) for name in ("development", "heldout", "hard")
            for line in (command.ROOT / f"evaluation/{name}.jsonl").read_text("utf-8").splitlines()]
    messages = [(row["messages"][-1], row["language"]) for row in rows] + [
        (item["question"], item["language"]) for item in command.load_questions()]
    checked = [(text, language) for text, language in messages if language in drafts]
    assert len(checked) > 100
    assert [text for text, language in checked if wrong_language(text, drafts[language])] == []


def test_refusals(desk, db):  # noqa: F811
    ticket_id = desk.open()
    no_token = {"headers": {"Authorization": "Bearer wrong"}}
    assert desk.suggest(ticket_id, **no_token).status_code == 401
    assert desk.suggest(uuid4()).status_code == 404
    standard = create(desk.api).json()["ticket_id"]
    assert desk.suggest(standard).status_code == 422
    desk.provider.policy_reply = cite("made-up-1", "Anything")
    assert desk.suggest(ticket_id).json() == {"detail": "Gemini returned invalid output."}
    desk.provider.policy_reply = failing()
    assert desk.suggest(ticket_id).status_code == 504
    db.execute("DELETE FROM policy_sections")
    assert desk.suggest(ticket_id).json() == {"detail": "The policy search index is empty."}


# The index


def test_only_changed_sections_are_embedded_again(api, embedder):  # noqa: F811
    sessions = session_factory()
    assert update_index(sessions, embedder, SECTIONS) == (32, 0)
    assert update_index(sessions, embedder, SECTIONS) == (0, 0)
    edited = [*SECTIONS[1:-1], type(MISSING)(**{**vars(SECTIONS[-1]), "body": "New text."})]
    assert update_index(sessions, embedder, edited) == (1, 1)
    assert [len(batch) for batch in embedder.documents] == [32, 1]
    # A new embedding model makes every stored vector out of date.
    assert len(outdated(sessions, edited, "another-model")[0]) == 31


def test_a_failed_update_keeps_the_old_index(api, embedder, db):  # noqa: F811
    update_index(session_factory(), embedder, SECTIONS)
    embedder.embed_documents = failing_embedding
    with pytest.raises(TriageError):
        update_index(session_factory(), embedder,
                     [type(MISSING)(**{**vars(MISSING), "body": "New text."})])
    assert db.execute("SELECT count(*) FROM policy_sections").fetchone() == (32,)


def failing_embedding(documents):
    raise TriageError(503, "Gemini is busy. Try again shortly.")


def test_index_command_is_a_dry_run_by_default(api, embedder, db, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(command, "get_embedder", lambda: embedder)
    monkeypatch.setattr(command, "load_dotenv", lambda *a, **k: None)
    assert command.main(["index"]) == 0
    assert "Sections to embed: 32 of 32" in capsys.readouterr().out
    assert embedder.documents == []
    assert command.main(["index", "--live"]) == 0
    assert db.execute("SELECT count(*) FROM policy_sections").fetchone() == (32,)


# Measuring


@pytest.fixture
def measured(monkeypatch, tmp_path):
    """Run the commands with fakes and a temporary results folder."""
    questions = command.load_questions()
    fake = FakeEmbedder({item["question"]: item["expected_section"] for item in questions})
    # A question without a policy matches no section.
    fake.embed_queries = lambda queries: [
        fake._vector(fake.topics[q]) if fake.topics[q] else [0.0] * (len(IDS) + 1)
        for q in queries]
    (tmp_path / "evaluation").mkdir()
    (tmp_path / "evaluation" / "policy_questions.jsonl").write_text(
        (command.ROOT / "evaluation" / "policy_questions.jsonl").read_text("utf-8"), "utf-8")
    monkeypatch.setattr(command, "ROOT", tmp_path)
    monkeypatch.setattr(command, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(command, "get_embedder", lambda: fake)
    monkeypatch.setattr(command.time, "sleep", lambda seconds: None)
    return SimpleNamespace(questions=questions, embedder=fake, results=tmp_path / "evaluation/results")


def test_evaluate_is_a_dry_run_then_reuses_saved_scores(measured, capsys):
    assert command.main(["evaluate"]) == 0
    assert "Texts to embed: 92" in capsys.readouterr().out
    assert not measured.results.exists()
    command.main(["evaluate", "--live"])
    first = capsys.readouterr().out
    assert "| Right section found, in the top 3 | 32/32 |" in first
    assert "| Nothing found, when no policy applies | 8/8 |" in first
    command.main(["evaluate", "--live"])
    assert capsys.readouterr().out == first.partition("\n")[2]
    assert len(measured.embedder.documents) == 1


def test_replies_are_scored_and_only_failures_are_retried(measured, monkeypatch, capsys):
    assert command.main(["replies", "--live"]) == 1  # Needs the search scores first.
    command.main(["evaluate", "--live"])
    by_text = {item["question"]: item for item in measured.questions}
    seen = []

    def generate(messages, policies, language):
        question = by_text[messages[0].text]
        seen.append(question["id"])
        if question["id"] == "test-01" and seen.count("test-01") == 1:
            raise TriageError(503, "Gemini is busy. Try again shortly.")
        if question["id"] == "test-02":
            return DECLINED
        if question["id"] == "test-03":
            return "not json"
        return json.dumps({"answered": True, "draft_reply": "The customer should wait.", "citations": [
            {"section_id": policies[0].section_id, "quote": policies[0].text[:20]}]})

    monkeypatch.setattr(command, "GeminiProvider", lambda: SimpleNamespace(
        model="fake", generate_policy_reply=generate))
    capsys.readouterr()
    command.main(["replies"])
    assert "Calls to make: 46" in capsys.readouterr().out and seen == []
    command.main(["replies", "--live"])
    printed = capsys.readouterr().out
    assert "| Answered from the right policy | 29/32 |" in printed
    assert "| Declined, when no policy applies | 8/8 |" in printed
    assert "| Unusable answers; failed calls | 1; 1 |" in printed
    assert """| Drafts about "the customer", not "you" | 29 |""" in printed
    command.main(["replies", "--live"])
    assert len(seen) == 47 and seen[-1] == "test-01"
    assert "| Answered from the right policy | 30/32 |" in capsys.readouterr().out


def test_saved_scores_match_the_current_policies_and_questions():
    """If this fails, a policy or question changed. Run evaluate --live again."""
    questions = command.load_questions()
    scores = command.saved_scores(questions, SECTIONS)
    assert scores is not None
    covered = [scores[item["id"]] for item in questions
               if item["split"] == "development" and item["expected_section"]]
    expected = [item["expected_section"] for item in questions
                if item["split"] == "development" and item["expected_section"]]
    for row, section_id in zip(covered, expected, strict=True):
        assert section_id in dict(rank([row], MIN_SCORE))
