"""Where signups came from, and what they did next.

Built to be read next to an ad invoice. Every number here is one an owner
might spend money on the strength of, so the two things that matter are
that the day boundaries are the ones they mean, and that accounts they made
themselves are not counted as customers.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import logging

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import as_utc
from app.models.application import Application
from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import UserRole
from app.models.site_visit import SiteVisit
from app.models.user import User

logger = logging.getLogger(__name__)
settings = get_settings()

# A ledger action that means this account started paying. Renewals count:
# they are the same person on the same ad, still paying.
PAID_ACTION_PREFIXES = ("paystack_pass:", "paystack_subscription:", "paystack_renewal:")

# Every ledger action that is a sale. Buying credits is real money but is not
# a tier upgrade, so it belongs here and not above: the funnel's "paid
# upgrades" column would otherwise count a top-up as a conversion to a plan.
PURCHASE_ACTION_PREFIXES = PAID_ACTION_PREFIXES + ("paystack_credits:",)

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


def reporting_window_start(days: int, now: datetime | None = None) -> datetime:
    """The UTC instant at which a window of `days` reporting-days began.

    Counted inclusive of today, so 1 is today and 7 is this day plus the six
    before it — the same arithmetic the signup tiles use, so a range on one
    half of the page means the same span as on the other.

    Boundaries are the reporting timezone's midnights, not UTC's. The server
    runs an hour behind Lagos, so for an hour after midnight the two
    calendars disagree: a sale made at eleven last night would land inside
    the UTC "today" and be counted twice over, once as yesterday's and once
    as today's.

    Named for the timezone rather than just `window_start`, because two
    functions above this unpack a local variable of that name out of
    _visit_day_bounds, and a reader should not have to work out which one
    is in scope.
    """
    tz = reporting_timezone()
    local_now = (now or datetime.now(tz)).astimezone(tz)
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    return (midnight - timedelta(days=max(1, days) - 1)).astimezone(ZoneInfo("UTC"))


def _visit_day_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Start of today and of the window, as UTC instants.

    One function so the tiles and the table cannot disagree about when
    today began.
    """
    return reporting_window_start(1, now), reporting_window_start(WINDOW_DAYS, now)


def visit_report(db: Session, *, now: datetime | None = None) -> dict:
    """How many visits and how many visitors, over the same spans as signups.

    Aggregated in SQL rather than read into Python, because this table grows
    with traffic and not with signups: a busy month is rows in the hundreds
    of thousands, and the page must not load them to count them. Comparing
    against a bound datetime is safe here because every row is written by
    the column default, which is always UTC.

    Visits and visitors are both reported. Forty visits from one person is
    an ad that found nobody, and a single figure cannot say which it is.
    """
    today_start, window_start = _visit_day_bounds(now)

    def count(since: datetime | None) -> int:
        q = db.query(func.count(SiteVisit.id))
        if since is not None:
            q = q.filter(SiteVisit.visited_at >= since)
        return q.scalar() or 0

    visitors = db.query(func.count(func.distinct(SiteVisit.visitor_key))).scalar() or 0

    return {
        "visits": {
            "today": count(today_start),
            "last_7_days": count(window_start),
            "total": count(None),
        },
        "visitors": visitors,
    }


def _visits_by_source(db: Session) -> dict[tuple, dict]:
    """Visits and visitors per campaign, over the same all-time span as the
    signup groups they are merged with."""
    rows = (
        db.query(
            SiteVisit.utm_source,
            SiteVisit.utm_medium,
            SiteVisit.utm_campaign,
            SiteVisit.utm_content,
            func.count(SiteVisit.id),
            func.count(func.distinct(SiteVisit.visitor_key)),
        )
        .group_by(
            SiteVisit.utm_source,
            SiteVisit.utm_medium,
            SiteVisit.utm_campaign,
            SiteVisit.utm_content,
        )
        .all()
    )
    return {
        (source, medium, campaign, content): {"visits": visits, "visitors": visitors}
        for source, medium, campaign, content, visits, visitors in rows
    }


def signup_report(db: Session, *, now: datetime | None = None) -> dict:
    """Signup counts and a breakdown by the ad that produced them.

    Read in Python rather than aggregated in SQL, because the rows have to
    be grouped by campaign anyway and one pass over them cannot disagree
    with itself the way four queries can.

    The day comparison is done here too, on values put through as_utc. A
    bound datetime does compare correctly against a column written in UTC,
    on both databases — but SQLite keeps the wall clock and drops the
    offset, so a row written with any other zone reads back shifted, and
    this table is old enough to have some. Visits are a different case and
    are aggregated in SQL; see visit_report.

    This reads every seeker row. That is right for a product counting
    signups in the hundreds and wrong somewhere in the hundred thousands,
    at which point these become one GROUP BY per figure.
    """
    today_start, window_start = _visit_day_bounds(now)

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

    # Visits merged in on the same key, and the keys unioned rather than
    # looked up: an ad with visits and no signups at all has no group of its
    # own here, and it is the single most important row on the page —
    # budget spent, nobody converted. Looking visits up per signup group
    # would leave it off the table entirely.
    visits = _visits_by_source(db)
    for key, counts in visits.items():
        groups.setdefault(
            key,
            {
                "source": key[0],
                "medium": key[1],
                "campaign": key[2],
                "content": key[3],
                "signups": 0,
                "first_applications": 0,
                "paid_upgrades": 0,
            },
        )
    for key, bucket in groups.items():
        counts = visits.get(key, {})
        bucket["visits"] = counts.get("visits", 0)
        bucket["visitors"] = counts.get("visitors", 0)

    # Biggest first, counting visits where there are no signups yet, so a
    # campaign that is spending and not converting rises rather than sinks.
    # Unattributed last whatever its size: it is the row an owner can act on
    # least, and on top it would push the ads they are paying for below the
    # fold.
    rows = sorted(
        groups.values(),
        key=lambda r: (
            r["source"] is None,
            -r["signups"],
            -r["visits"],
            r["source"] or "",
        ),
    )

    return {
        "signups": {"today": today, "last_7_days": week, "total": len(seekers)},
        **visit_report(db, now=now),
        "window_days": WINDOW_DAYS,
        "timezone": str(reporting_timezone()),
        "by_source": rows,
    }


def prune_visits(db: Session, *, now: datetime | None = None) -> int:
    """Delete visit rows past the retention window. Returns how many went.

    Counts are kept nowhere else, so this does lose history rather than
    roll it up. That is the deliberate trade: the figures this table feeds
    are for deciding where to spend next, which is a question about recent
    weeks, and nobody should discover the trade by running out of disk.
    """
    if settings.VISIT_RETENTION_DAYS <= 0:
        return 0

    cutoff = (now or datetime.now(ZoneInfo("UTC"))) - timedelta(days=settings.VISIT_RETENTION_DAYS)
    removed = (
        db.query(SiteVisit)
        .filter(SiteVisit.visited_at < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    if removed:
        logger.info("Pruned %d visit row(s) older than %s", removed, cutoff.date())
    return removed


# ---------------------------------------------------------------------------
# What people bought
# ---------------------------------------------------------------------------
#
# Read from the ledger's purchase columns rather than worked out from
# settings. Prices move — the packs were repriced and a plan's grant changed
# within a week — so a revenue figure derived from today's price list would
# misreport every earlier sale.


def is_a_sale():
    """Ledger rows that are a purchase, on both Postgres and SQLite."""
    return or_(*[CreditLedgerEntry.action.startswith(p) for p in PURCHASE_ACTION_PREFIXES])


def _money_label(minor: int, currency: str | None) -> str:
    """Minor units back to something a person reads."""
    return f"{(currency or '').upper()} {minor / 100:,.2f}".strip()


def purchase_report(
    db: Session, *, days: int | None = None, now: datetime | None = None
) -> dict:
    """Per item: how many bought it, how often, and what came in.

    `days` narrows to the last N reporting-days, counted inclusive of today
    exactly as the signup tiles above it count. None is every sale ever.

    Rows with no item are purchases made before this was recorded. They are
    reported as their own line rather than dropped, because a total that
    silently omits them is worse than one that says how much it cannot
    account for.
    """
    since = reporting_window_start(days, now) if days else None

    def in_range(query):
        return query.filter(CreditLedgerEntry.created_at >= since) if since else query

    grouped = (
        db.query(
            CreditLedgerEntry.purchase_item,
            CreditLedgerEntry.purchase_currency,
            func.count(CreditLedgerEntry.id),
            func.count(func.distinct(CreditLedgerEntry.user_id)),
            func.sum(func.coalesce(CreditLedgerEntry.purchase_amount, 0)),
            func.sum(CreditLedgerEntry.amount),
        )
        .filter(is_a_sale())
        .group_by(CreditLedgerEntry.purchase_item, CreditLedgerEntry.purchase_currency)
    )
    rows = in_range(grouped).all()

    items: list[dict] = []
    for item, currency, purchases, buyers, minor, credits in rows:
        minor = int(minor or 0)
        items.append(
            {
                "item": item or "unrecorded",
                "currency": currency,
                "purchases": int(purchases),
                "buyers": int(buyers),
                "revenue_minor": minor,
                "revenue": _money_label(minor, currency) if currency else None,
                "credits_granted": int(credits or 0),
            }
        )

    # Biggest earner first; a line we cannot price sorts last whatever its
    # count, because it is the one figure nobody should act on.
    items.sort(key=lambda r: (r["item"] == "unrecorded", -r["revenue_minor"], -r["purchases"]))

    by_currency: dict[str, int] = {}
    for row in items:
        if row["currency"]:
            by_currency[row["currency"]] = by_currency.get(row["currency"], 0) + row["revenue_minor"]

    return {
        "items": items,
        # Scoped to the same range as the rows: a footer totalling every
        # sale ever, under rows showing a week, is a figure someone reads
        # off and acts on.
        "paying_users": len(
            {
                r[0]
                for r in in_range(
                    db.query(CreditLedgerEntry.user_id).filter(is_a_sale())
                ).distinct()
            }
        ),
        "days": days,
        "since": since.isoformat() if since else None,
        "timezone": str(reporting_timezone()),
        "totals": [
            {"currency": code, "revenue_minor": minor, "revenue": _money_label(minor, code)}
            for code, minor in sorted(by_currency.items())
        ],
        "unpriced_purchases": sum(r["purchases"] for r in items if r["item"] == "unrecorded"),
    }


def purchases_for(db: Session, user_ids: list) -> dict:
    """Each user's buying history, in one query rather than one per row.

    The admin Users page renders fifty at a time; a lookup per row is fifty
    round trips to say the same thing.
    """
    if not user_ids:
        return {}

    rows = (
        db.query(
            CreditLedgerEntry.user_id,
            func.count(CreditLedgerEntry.id),
            func.sum(func.coalesce(CreditLedgerEntry.purchase_amount, 0)),
            func.max(CreditLedgerEntry.created_at),
        )
        .filter(
            CreditLedgerEntry.user_id.in_(user_ids),
            is_a_sale(),
        )
        .group_by(CreditLedgerEntry.user_id)
        .all()
    )
    summary = {
        uid: {
            "purchases": int(count),
            "spend_minor": int(minor or 0),
            "last_purchase_at": last,
            "last_item": None,
            "currency": None,
        }
        for uid, count, minor, last in rows
    }

    # The most recent item per user, which a GROUP BY cannot give alongside
    # the aggregates without a window function SQLite will not take.
    latest = (
        db.query(
            CreditLedgerEntry.user_id,
            CreditLedgerEntry.purchase_item,
            CreditLedgerEntry.purchase_currency,
            CreditLedgerEntry.created_at,
        )
        .filter(
            CreditLedgerEntry.user_id.in_(list(summary)),
            is_a_sale(),
        )
        .order_by(CreditLedgerEntry.created_at.asc())
        .all()
    )
    for uid, item, currency, _ in latest:
        if uid in summary:
            summary[uid]["last_item"] = item or summary[uid]["last_item"]
            summary[uid]["currency"] = currency or summary[uid]["currency"]

    for row in summary.values():
        row["spend"] = (
            _money_label(row["spend_minor"], row["currency"]) if row["currency"] else None
        )
    return summary
