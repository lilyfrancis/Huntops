"""Where signups came from, and what they did next.

Built to be read next to an ad invoice. Every number here is one an owner
might spend money on the strength of, so the two things that matter are
that the day boundaries are the ones they mean, and that accounts they made
themselves are not counted as customers.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import as_utc
from app.models.application import Application
from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import UserRole
from app.models.user import User

settings = get_settings()

# A ledger action that means this account started paying. Renewals count:
# they are the same person on the same ad, still paying.
PAID_ACTION_PREFIXES = ("paystack_pass:", "paystack_subscription:", "paystack_renewal:")

# Today plus the six days before it. "Last 7 days" reads as a week of
# trading including the one in progress, not a 168-hour window ending now,
# which would put part of a day eight days back into the figure.
WINDOW_DAYS = 7


def reporting_timezone() -> ZoneInfo:
    """The zone whose midnight starts a reporting day.

    Falls back to UTC rather than failing the page: a misconfigured zone
    should cost an hour of precision in one figure, not the whole report.
    """
    try:
        return ZoneInfo(settings.REPORTING_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def real_seeker_filter():
    """Job seekers who are not us.

    Both halves matter. The flag catches accounts made from an ordinary
    address while testing, which no pattern could spot; the patterns catch
    the ones that exist already, before anybody has flagged anything.
    """
    clauses = [User.role == UserRole.job_seeker, User.is_test.is_(False)]
    for pattern in settings.analytics_test_email_patterns:
        # autoescape, because a pattern is configuration and may contain the
        # wildcards LIKE reads: an unescaped "_" would quietly match any
        # character and exclude accounts nobody meant to exclude.
        clauses.append(~func.lower(User.email).contains(pattern, autoescape=True))
    return and_(*clauses)


def _paid_user_ids(db: Session) -> set:
    conditions = [CreditLedgerEntry.action.startswith(p) for p in PAID_ACTION_PREFIXES]
    rows = (
        db.query(CreditLedgerEntry.user_id)
        .filter(or_(*conditions))
        .distinct()
        .all()
    )
    return {r[0] for r in rows}


def _applied_user_ids(db: Session) -> set:
    """Who has applied at least once.

    Distinct, because the column counts people rather than applications:
    one enthusiastic signup must not read as an ad that produced several.
    The applicant is candidate_id on this table, not user_id.
    """
    rows = db.query(Application.candidate_id).distinct().all()
    return {r[0] for r in rows}


def signup_report(db: Session, *, now: datetime | None = None) -> dict:
    """Signup counts and a breakdown by the ad that produced them.

    Read in Python rather than aggregated in SQL. Day boundaries need a
    timezone, and binding a datetime into a comparison has to be aware or
    naive with the answer depending on the database — the wrong choice
    matches every row or none, which is the worst way for a figure next to
    an invoice to fail. Grouping follows the rows for the same reason: one
    pass over them cannot disagree with itself the way four queries can.

    This reads every seeker row. That is right for a product counting
    signups in the hundreds and wrong somewhere in the hundred thousands,
    at which point these become one GROUP BY per figure.
    """
    tz = reporting_timezone()
    local_now = (now or datetime.now(tz)).astimezone(tz)
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_start = midnight.astimezone(ZoneInfo("UTC"))
    window_start = (midnight - timedelta(days=WINDOW_DAYS - 1)).astimezone(ZoneInfo("UTC"))

    seekers = (
        db.query(
            User.id,
            User.created_at,
            User.utm_source,
            User.utm_medium,
            User.utm_campaign,
            User.utm_content,
        )
        .filter(real_seeker_filter())
        .all()
    )

    applied = _applied_user_ids(db)
    paid = _paid_user_ids(db)

    today = week = 0
    groups: dict[tuple, dict] = {}

    for row in seekers:
        created = as_utc(row.created_at)
        if created is not None:
            if created >= today_start:
                today += 1
            if created >= window_start:
                week += 1

        key = (row.utm_source, row.utm_medium, row.utm_campaign, row.utm_content)
        bucket = groups.setdefault(
            key,
            {
                "source": row.utm_source,
                "medium": row.utm_medium,
                "campaign": row.utm_campaign,
                "content": row.utm_content,
                "signups": 0,
                "first_applications": 0,
                "paid_upgrades": 0,
            },
        )
        bucket["signups"] += 1
        if row.id in applied:
            bucket["first_applications"] += 1
        if row.id in paid:
            bucket["paid_upgrades"] += 1

    # Biggest first, and unattributed last whatever its size: it is the row
    # an owner can act on least, and putting it on top would push the ads
    # they are paying for below the fold.
    rows = sorted(
        groups.values(),
        key=lambda r: (r["source"] is None, -r["signups"], r["source"] or ""),
    )

    return {
        "signups": {"today": today, "last_7_days": week, "total": len(seekers)},
        "window_days": WINDOW_DAYS,
        "timezone": str(tz),
        "by_source": rows,
    }
