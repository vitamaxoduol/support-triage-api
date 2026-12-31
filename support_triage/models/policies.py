from sqlalchemy import ARRAY, CheckConstraint, Double
from sqlalchemy.orm import Mapped, mapped_column

from support_triage.models.base import Base


class PolicySection(Base):
    """The search index. It is rebuilt from the files in knowledge/."""

    __tablename__ = "policy_sections"
    __table_args__ = (
        CheckConstraint("language IN ('en', 'sw')", name="ck_policy_sections_language"),
    )

    section_id: Mapped[str] = mapped_column(primary_key=True)
    language: Mapped[str] = mapped_column(primary_key=True)
    title: Mapped[str]
    heading: Mapped[str]
    body: Mapped[str]
    # Changes when the text or the embedding model changes.
    content_hash: Mapped[str]
    embedding_model: Mapped[str]
    embedding: Mapped[list[float]] = mapped_column(ARRAY(Double))
