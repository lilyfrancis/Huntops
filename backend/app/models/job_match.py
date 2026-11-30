import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.db.base import Base


class JobMatch(Base):
    """A per-(user, job) fit score.

    Job Engine stored one fit_score directly on its single Airtable Jobs row
    because it only ever served one person. In a multi-tenant product, fit is
    a function of *this* user's résumé against *this* job, so it lives in its
    own table keyed on both — re-scoring a job overwrites this row, it never
    touches the job itself.
    """

    __tablename__ = "job_matches"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_job_match_user_job"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )

    fit_score: Mapped[float] = mapped_column(Float, nullable=False)
    skills_score: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    experience_score: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    geo_score: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    geo_boost_applied: Mapped[bool] = mapped_column(nullable=False, default=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # "ai" | "heuristic". Which scorer produced this.
    #
    # Not cosmetic: it is what lets the model re-score the rows it has never
    # read, and only those, once credit is back. Without it the choice is to
    # re-score everything (paying twice for work already done) or nothing
    # (leaving every user who joined during an outage on term-overlap scores
    # for ever).
    scored_by: Mapped[str] = mapped_column(String(10), nullable=False, default="ai")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
