"""Create tickets, messages and routing decisions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def timestamp(name: str) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "tickets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("policy", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("current_queue", sa.Text()),
        sa.Column("routing_state", sa.Text(), nullable=False),
        sa.Column("attempt_id", sa.Uuid()),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("request_key", sa.Text(), nullable=False, unique=True),
        sa.Column("request_fingerprint", sa.Text(), nullable=False),
        timestamp("created_at"),
        timestamp("updated_at"),
        sa.CheckConstraint("policy IN ('standard', 'community')", name="ck_tickets_policy"),
        sa.CheckConstraint("version >= 1", name="ck_tickets_version"),
        sa.CheckConstraint(
            "routing_state IN ('pending', 'routed', 'failed')", name="ck_tickets_routing_state"
        ),
        sa.CheckConstraint(
            "(routing_state = 'pending') = (attempt_id IS NOT NULL)"
            " AND (attempt_id IS NULL) = (lease_expires_at IS NULL)",
            name="ck_tickets_pending_attempt",
        ),
    )
    op.create_table(
        "messages",
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id"), primary_key=True),
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("ticket_version", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("request_key", sa.Text()),
        sa.Column("request_fingerprint", sa.Text()),
        timestamp("created_at"),
        sa.UniqueConstraint("ticket_id", "request_key", name="uq_messages_ticket_request_key"),
        sa.CheckConstraint("sequence >= 1", name="ck_messages_sequence"),
    )
    op.create_table(
        "routing_decisions",
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("previous_queue", sa.Text()),
        sa.Column("assigned_queue", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("active_issue", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.Column("draft_reply", sa.Text(), nullable=False),
        sa.Column("language", sa.Text()),
        sa.Column("review_reasons", postgresql.JSONB(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        timestamp("created_at"),
    )


def downgrade() -> None:
    op.drop_table("routing_decisions")
    op.drop_table("messages")
    op.drop_table("tickets")
