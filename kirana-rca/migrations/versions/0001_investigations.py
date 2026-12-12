"""investigations: one row per investigation (the system of record)

Revision ID: 0001
Revises:
Create Date: 2026-12-12

Every investigation, whoever started it (CLI now; API, MCP, Slack later), is a row here: what was
asked, by whom, how it went, what it cost, which model and prompt version produced the report.
LangGraph's checkpointer keeps the step-by-step state in its own tables (R1); this table is the
summary people and dashboards query.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "investigations",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        # The conversation key: "cli:<uuid>" now, "slack:<channel>:<thread_ts>" later. Also
        # LangGraph's thread_id, so a follow-up question continues the same conversation.
        sa.Column("thread_id", sa.Text(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("report", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
        # Money as NUMERIC: exact, unlike float. Six decimals: a single LLM call can cost $0.000150.
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="investigations_status_check",
        ),
        schema="rca",
    )
    op.create_index("investigations_thread_idx", "investigations", ["thread_id"], schema="rca")
    op.create_index(
        "investigations_created_idx", "investigations", [sa.text("created_at DESC")], schema="rca"
    )


def downgrade() -> None:
    op.drop_table("investigations", schema="rca")
