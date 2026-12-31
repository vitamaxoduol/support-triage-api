"""Read the policy files, keep their search index, and find sections by meaning."""

import hashlib
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from support_triage.models import PolicySection
from support_triage.providers.embeddings import EmbeddingProvider, Vector

KNOWLEDGE = Path(__file__).resolve().parents[2] / "knowledge"
LANGUAGES = ("en", "sw")
TOP_SECTIONS = 3
# Low enough to keep every answerable development question (the lowest scored 0.668). It
# lets some unrelated questions through, and the model then has to decline them.
MIN_SCORE = 0.66

Sessions = sessionmaker[Session]
Key = tuple[str, str]  # Section ID and language.


class PoliciesNotIndexed(Exception):
    pass


@dataclass(frozen=True)
class Section:
    section_id: str
    language: str
    title: str
    heading: str
    body: str

    @property
    def key(self) -> Key:
        return self.section_id, self.language

    @property
    def document(self) -> tuple[str, str]:
        return f"{self.title}: {self.heading}", self.body

    def content_hash(self, model: str) -> str:
        return hashlib.sha256(json.dumps([model, *self.document]).encode()).hexdigest()


def load_sections(folder: Path = KNOWLEDGE) -> list[Section]:
    """Read knowledge/<language>/<policy>.md. Section 2 of registration is registration-2."""
    sections = []
    for language in LANGUAGES:
        for path in sorted((folder / language).glob("*.md")):
            title, *parts = re.split(r"(?m)^## ", path.read_text(encoding="utf-8"))
            for part in parts:
                heading, _, body = part.partition("\n")
                number, _, name = heading.partition(". ")
                sections.append(Section(
                    f"{path.stem}-{int(number)}", language, title.strip().removeprefix("# "),
                    name.strip(), " ".join(body.split()),
                ))
    return sections


def outdated(
    sessions: Sessions, sections: Sequence[Section], model: str
) -> tuple[list[Section], list[Key]]:
    """Return the sections to embed again and the index entries to delete."""
    with sessions.begin() as session:
        indexed = {
            (row.section_id, row.language): row.content_hash
            for row in session.execute(select(
                PolicySection.section_id, PolicySection.language, PolicySection.content_hash))
        }
    changed = [item for item in sections if indexed.get(item.key) != item.content_hash(model)]
    return changed, sorted(indexed.keys() - {item.key for item in sections})


def update_index(
    sessions: Sessions, embedder: EmbeddingProvider, sections: Sequence[Section]
) -> tuple[int, int]:
    """Embed new and changed sections only. Return how many were embedded and deleted."""
    changed, removed = outdated(sessions, sections, embedder.model)
    # No transaction is open during the call. If it fails, the old index stays.
    vectors = embedder.embed_documents([item.document for item in changed]) if changed else []
    with sessions.begin() as session:
        if removed:
            session.execute(delete(PolicySection).where(
                tuple_(PolicySection.section_id, PolicySection.language).in_(removed)))
        for item, vector in zip(changed, vectors, strict=True):
            session.merge(PolicySection(
                section_id=item.section_id, language=item.language, title=item.title,
                heading=item.heading, body=item.body, embedding=vector,
                content_hash=item.content_hash(embedder.model), embedding_model=embedder.model,
            ))
    return len(changed), len(removed)


def read_index(sessions: Sessions, model: str) -> dict[Key, PolicySection]:
    with sessions() as session:
        rows = session.scalars(select(PolicySection).where(PolicySection.embedding_model == model))
        index = {(row.section_id, row.language): row for row in rows}
    if not index:
        raise PoliciesNotIndexed
    return index


def cosine(first: Vector, second: Vector) -> float:
    lengths = math.hypot(*first) * math.hypot(*second)
    return math.sumprod(first, second) / lengths if lengths else 0.0


def rank(
    scores: Iterable[Mapping[Key, float]], minimum: float, top: int = TOP_SECTIONS
) -> list[tuple[str, float]]:
    """Return the best section IDs. A section scores its best language and best query."""
    best: dict[str, float] = {}
    for by_key in scores:
        for (section_id, _), score in by_key.items():
            best[section_id] = max(score, best.get(section_id, -1.0))
    ranked = sorted(best.items(), key=lambda item: (-item[1], item[0]))
    return [item for item in ranked[:top] if item[1] >= minimum]
