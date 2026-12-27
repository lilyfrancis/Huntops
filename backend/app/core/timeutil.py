"""Timestamps that mean the same thing on every database.

DateTime(timezone=True) keeps its offset on Postgres and silently drops it
on SQLite. A value read back from one and compared against datetime.now(utc)
raises "can't compare offset-naive and offset-aware datetimes" — or, worse,
is bound into a query that matches every row on one backend and none on the
other. Everything written through this application is UTC, so reattaching
the offset on the way out is a restatement of fact, not a guess.
"""

from datetime import datetime, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    """Read a stored timestamp as UTC whether or not it kept its offset."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
