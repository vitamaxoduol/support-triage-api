"""Staff access, database sessions and the provider, for the routes."""

import logging
import os
import re
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from support_triage.database import session_factory
from support_triage.providers.base import TriageProvider
from support_triage.providers.embeddings import EmbeddingProvider, get_embedder
from support_triage.providers.gemini import get_provider
from support_triage.services import tickets

bearer = HTTPBearer(auto_error=False, description="A staff token")
logger = logging.getLogger(__name__)


def _staff_by_token() -> dict[str, str | None]:
    """Map each configured token to a staff name, or None for the shared token.

    STAFF_TOKENS looks like "amina:token1,brian:token2". A malformed or duplicate
    entry disables access, because it could credit a review to the wrong person.
    """
    staff: dict[str, str | None] = {}
    shared = os.getenv("STAFF_API_TOKEN", "").strip()
    if shared:
        staff[shared] = None
    for entry in filter(None, map(str.strip, os.getenv("STAFF_TOKENS", "").split(","))):
        name, _, token = (part.strip() for part in entry.partition(":"))
        if (
            not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name)
            or not token
            or token in staff
            or name in staff.values()
        ):
            logger.error("STAFF_TOKENS has a malformed or duplicate entry.")
            return {}
        staff[token] = name
    return staff


def require_staff(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str | None:
    """Prototype access control. Return the staff name, or None for the shared token."""
    staff = _staff_by_token()
    if not staff:
        raise HTTPException(503, "Staff access is not configured.")
    supplied = (credentials.credentials if credentials else "").encode()
    for token, name in staff.items():
        if compare_digest(supplied, token.encode()):
            return name
    raise HTTPException(
        401, "Staff credentials are required.", headers={"WWW-Authenticate": "Bearer"}
    )


def require_reviewer(name: Annotated[str | None, Depends(require_staff)]) -> str:
    if name is None:
        raise HTTPException(403, "Reviews need a personal staff token.")
    return name


def get_sessions() -> tickets.Sessions:
    sessions = session_factory()
    if sessions is None:
        raise HTTPException(503, "Ticket storage is not configured.")
    return sessions


Sessions = Annotated[tickets.Sessions, Depends(get_sessions)]
Reviewer = Annotated[str, Depends(require_reviewer)]
Provider = Annotated[TriageProvider, Depends(get_provider)]
Embedder = Annotated[EmbeddingProvider, Depends(get_embedder)]
IdempotencyKey = Annotated[
    str, Header(min_length=1, max_length=255, pattern=r"^[\x21-\x7e]+$")
]
