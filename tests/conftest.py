import json
import os
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import sql
from sqlalchemy import make_url

from support_triage.main import app
from support_triage.providers.gemini import get_provider


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("STAFF_API_TOKEN", raising=False)
    monkeypatch.delenv("STAFF_TOKENS", raising=False)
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


@pytest.fixture(scope="session")
def alembic_config():
    return Config(Path(__file__).resolve().parents[1] / "alembic.ini")


@pytest.fixture(scope="session")
def migrated_database(alembic_config):
    """Create, migrate and drop a new database. Existing databases are untouched."""
    server = os.getenv("TEST_DATABASE_URL", "").strip()
    if not server:
        pytest.skip("Set TEST_DATABASE_URL to run the PostgreSQL tests")
    server_url = make_url(server).set(drivername="postgresql")
    name = f"triage_test_{uuid4().hex}"
    url = server_url.set(database=name).render_as_string(hide_password=False)
    with psycopg.connect(
        server_url.render_as_string(hide_password=False), autocommit=True
    ) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("DATABASE_URL", url)
                command.upgrade(alembic_config, "head")
            yield url
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )
