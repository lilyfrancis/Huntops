"""One row per visit, so an ad can be judged on what it cost per signup.

Signups alone cannot do that. An ad that brings a thousand people and
converts five looks the same in a signup table as one that brings a hundred
and converts five, and the second is ten times the ad. The difference is
visible only with a denominator.

Deliberately not stored: IP addresses, user agents, full referrer URLs, or
anything else that identifies a person or follows them off this site. The
visitor key is a random value this site generates and only this site reads.
A referrer arrives as a host alone, because another site's full URL can
carry its own users' data in the query string and none of that is ours to
keep.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.db.base import Base


class SiteVisit(Base):
    __tablename__ = "site_visits"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Indexed because every figure here is "since when".
    visited_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True,
        default=lambda: datetime.now(timezone.utc),
    )

    # Random, generated in the browser, kept in that browser's own storage.
    # It separates "forty visits" from "forty people", which is the
    # difference between an ad that found an audience and one that found the
    # same person forty times. It identifies nobody: there is nothing to
    # join it to, here or anywhere else.
    visitor_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # The page they arrived on, path only. A query string would bring the
    # campaign parameters back in a second, less structured form.
    landing_path: Mapped[str] = mapped_column(String(200), nullable=False, default="/")

    utm_source: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    utm_medium: Mapped[str | None] = mapped_column(String(100), nullable=True)
    utm_campaign: Mapped[str | None] = mapped_column(String(100), nullable=True)
    utm_content: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Host only — "facebook.com", not the URL. Tells an untagged link from
    # typed-in traffic, which is the one thing the campaign fields cannot.
    referrer_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
