import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from support_triage.main import app
from support_triage.provider import get_provider


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def model_output():
    return {
        "category": "billing",
        "summary": "The customer reports two charges.",
        "evidence_quote": "charged twice",
        "draft_reply": "Could you share the invoice number?",
    }


@pytest.fixture
def fake_provider(model_output):
    provider = Mock()
    provider.generate.return_value = json.dumps(model_output)
    app.dependency_overrides[get_provider] = lambda: provider
    return provider


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
