"""Record staff reviews beside model decisions."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

MODEL_ONLY = ("active_issue", "draft_reply", "model", "prompt_version")


def upgrade() -> None:
    op.add_column("routing_decisions", sa.Column("reviewer", sa.Text()))
    op.add_column("routing_decisions", sa.Column("reviewer_reason", sa.Text()))
    op.add_column("routing_decisions", sa.Column("reviewed_version", sa.Integer()))
    for column in MODEL_ONLY:
        op.alter_column("routing_decisions", column, nullable=True)
    op.create_foreign_key(
        "fk_routing_decisions_reviewed", "routing_decisions", "routing_decisions",
        ["ticket_id", "reviewed_version"], ["ticket_id", "version"],
    )
    op.create_check_constraint(
        "ck_routing_decisions_source",
        "routing_decisions",
        "(source = 'model' AND num_nulls(active_issue, draft_reply, model, prompt_version) = 0"
        " AND num_nonnulls(reviewer, reviewer_reason, reviewed_version) = 0)"
        " OR (source = 'staff' AND num_nulls(reviewer, reviewer_reason) = 0"
        " AND num_nonnulls(active_issue, draft_reply, model, prompt_version) = 0)",
    )


def downgrade() -> None:
    # The old table cannot hold staff reviews, so downgrading deletes them.
    op.drop_constraint("ck_routing_decisions_source", "routing_decisions")
    op.drop_constraint("fk_routing_decisions_reviewed", "routing_decisions")
    op.execute("DELETE FROM routing_decisions WHERE source = 'staff'")
    for column in MODEL_ONLY:
        op.alter_column("routing_decisions", column, nullable=False)
    for column in ("reviewed_version", "reviewer_reason", "reviewer"):
        op.drop_column("routing_decisions", column)
