"""record every inbound payment webhook

"Did Paystack ever call us?" has twice been unanswerable while somebody's
money was missing. A parked domain returns 200, so Paystack marks the
delivery successful and never retries; from this side that looks exactly
like a webhook that was never sent.

Revision ID: 0044_webhook_receipts
Revises: 0043_job_slug
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0044_webhook_receipts"
down_revision = "0043_job_slug"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "webhook_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "received_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.Column("event", sa.String(length=60), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column("signature_ok", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("handled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("note", sa.Text(), nullable=True),
    )
    op.create_index("ix_webhook_receipts_received_at", "webhook_receipts", ["received_at"])
    op.create_index("ix_webhook_receipts_event", "webhook_receipts", ["event"])
    op.create_index("ix_webhook_receipts_reference", "webhook_receipts", ["reference"])


def downgrade() -> None:
    op.drop_table("webhook_receipts")
