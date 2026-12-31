"""Add the policy search index."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "policy_sections",
        sa.Column("section_id", sa.Text(), primary_key=True),
        sa.Column("language", sa.Text(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("embedding", sa.ARRAY(sa.Double()), nullable=False),
        sa.CheckConstraint("language IN ('en', 'sw')", name="ck_policy_sections_language"),
    )


def downgrade() -> None:
    op.drop_table("policy_sections")
