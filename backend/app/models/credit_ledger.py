import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.db.base import Base


class CreditLedgerEntry(Base):
    """Immutable audit trail behind User.ai_credits.

    Every credit-affecting event (signup bonus, tier grant/renewal, future AI
    action spend) writes one row here *and* updates the cached balance on
    User in the same transaction — cheap reads, auditable history.
    """

    __tablename__ = "credit_ledger"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)  # positive = grant, negative = spend
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)

    # What was bought, and what was actually paid for it.
    #
    # Only purchase rows carry these; a spend or a signup bonus leaves them
    # empty. They are stored rather than derived because prices move: the
    # packs were repriced and a plan's credit grant changed within a week of
    # launch, so revenue worked out from today's settings would misreport
    # every purchase made before the change, silently and in the direction
    # that flatters. The checkout already takes this view — it carries the
    # credit count in the payment metadata so a repricing mid-checkout
    # cannot short the buyer — and the record of the sale deserves the same.
    #
    # The amount is in minor units (kobo, cents) exactly as Paystack reports
    # it: storing the integer the processor sent beats a float we rounded.
    purchase_item: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    purchase_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    purchase_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
