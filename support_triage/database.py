"""The database connection. Tables are in models/."""

import os
from functools import lru_cache

from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.orm import Session, sessionmaker


def database_url() -> str:
    """Return DATABASE_URL for the installed driver, or "" when it is not set."""
    raw_url = os.getenv("DATABASE_URL", "").strip()
    if not raw_url:
        return ""
    url = make_url(raw_url).set(drivername="postgresql+psycopg")
    return url.render_as_string(hide_password=False)


@lru_cache(maxsize=1)
def _engine(url: str) -> Engine:
    # hide_parameters keeps customer text out of SQLAlchemy errors and logs.
    return create_engine(url, hide_parameters=True, pool_pre_ping=True)


def session_factory() -> sessionmaker[Session] | None:
    url = database_url()
    return sessionmaker(_engine(url), expire_on_commit=False) if url else None
