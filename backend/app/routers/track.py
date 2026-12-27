"""Count a visit. Public, because a visitor has no account yet.

Everything here is written by a stranger, so nothing is trusted: fields are
bounded by the schema, a referrer is reduced to its host before storage,
and the endpoint is rate limited per address. The numbers it produces are
good enough to compare two ads against each other and should not be
presented as an audited figure — anybody can call it, and a browser that
blocks scripts never does.
"""

import logging
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.core.limiter import limiter
from app.db.base import get_db
from app.models.site_visit import SiteVisit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/track", tags=["track"])


def _trim(value: object, length: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()[:length]
    return cleaned or None


class VisitIn(BaseModel):
    """What a browser reports about the page it landed on.

    Every field is trimmed to the width of its column rather than refused
    for exceeding it, and nothing here returns a 422 on length. A visit is
    a number, not a transaction: refusing one because a mangled link
    carried a kilobyte of query string loses the count and protects
    nothing, and the inconsistent version of this — trimming a campaign
    while rejecting a long referrer — is the kind of difference nobody
    remembers when they add the next field.
    """

    # Random, generated in the browser. Not a user id and not joinable to
    # one: it exists only to tell forty visits from forty people.
    visitor_key: str
    landing_path: str = "/"
    source: str | None = None
    medium: str | None = None
    campaign: str | None = None
    content: str | None = None
    # Sent whole and reduced to a host here. Another site's full URL can
    # carry its own users' data in the query string, and none of that is
    # ours to keep.
    referrer: str | None = None

    @field_validator("visitor_key", mode="before")
    @classmethod
    def key_must_be_plain(cls, v: object) -> str:
        """Letters, digits and hyphens only.

        It is written by a stranger and read back onto an admin page. React
        escapes what it renders, so this is about keeping a junk value from
        becoming a permanent row in a grouping key rather than about markup.
        """
        if not isinstance(v, str):
            return "anonymous"
        cleaned = "".join(c for c in v.strip() if c.isalnum() or c == "-")[:64]
        return cleaned or "anonymous"

    @field_validator("landing_path", mode="before")
    @classmethod
    def path_only(cls, v: object) -> str:
        """Drop the query string: the campaign is already structured above,
        and keeping it twice invites the two copies to disagree."""
        if not isinstance(v, str):
            return "/"
        path = urlsplit(v.strip()).path or "/"
        return path[:200]

    @field_validator("source", "medium", "campaign", "content", mode="before")
    @classmethod
    def trim_campaign(cls, v: object) -> object:
        return _trim(v, 100)

    @field_validator("referrer", mode="before")
    @classmethod
    def trim_referrer(cls, v: object) -> object:
        # Generous, because only the host survives storage: this bound is
        # about not parsing something absurd, not about what is kept.
        return _trim(v, 2000)


@router.post("/visit", status_code=204)
# Generous, because a household or an office shares an address and a real
# person opens several tabs. Tight enough that one script cannot invent a
# campaign's worth of traffic while nobody is looking.
@limiter.limit("120/hour")
def record_visit(request: Request, payload: VisitIn, db: Session = Depends(get_db)) -> Response:
    host = None
    if payload.referrer:
        parsed = urlsplit(payload.referrer.strip())
        # Our own pages are not a referrer worth recording: this fires once
        # a session, so an internal one means the session began elsewhere.
        if parsed.hostname and parsed.hostname != request.url.hostname:
            host = parsed.hostname[:255]

    db.add(
        SiteVisit(
            visitor_key=payload.visitor_key,
            landing_path=payload.landing_path,
            utm_source=payload.source,
            utm_medium=payload.medium,
            utm_campaign=payload.campaign,
            utm_content=payload.content,
            referrer_host=host,
        )
    )
    db.commit()
    # No body. The browser has nothing to do with the answer, and a visitor
    # must never wait on analytics.
    return Response(status_code=204)
