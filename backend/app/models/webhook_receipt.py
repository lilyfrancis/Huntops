"""Every inbound payment webhook, whether or not it did anything.

Written because "did Paystack ever call us?" has twice been unanswerable
while somebody's money was missing. A parked domain returns 200, so Paystack
marks a delivery successful and never retries; from this side that looks
exactly like a webhook that was never sent. Both times the answer came from
reading the Paystack dashboard by hand.

Deliberately recorded before the signature is checked and before anything is
granted, so a rejected or unhandled delivery still leaves a trace. A table
that only holds the successes cannot answer the question it exists for.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WebhookReceipt(Base):
    __tablename__ = "webhook_receipts"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    # "charge.success", "subscription.create", or "unparseable" when the body
    # was not JSON at all.
    event: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    # Paystack's transaction reference, which is how a payment in their
    # dashboard is matched to what happened here.
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    signature_ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    handled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Why nothing happened, when nothing happened.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
