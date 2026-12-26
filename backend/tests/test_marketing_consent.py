"""Consent to marketing email, recorded rather than assumed.

The signup form asked for a name, an email and a password. A nurture
sequence sent on that basis has nothing behind it — which under the NDPR
and the GDPR makes the list unusable, not merely impolite.
"""

import uuid

from app.db.base import SessionLocal
from app.models.user import User
from tests.conftest import register_user


def _stored(user_id: str) -> User:
    session = SessionLocal()
    try:
        return session.get(User, uuid.UUID(user_id))
    finally:
        session.close()


def test_signing_up_without_answering_is_a_no(client):
    """An absent field is not agreement. The box is unticked and stays that
    way, so most signups will not send it at all."""
    data = register_user(client, email=f"quiet-{uuid.uuid4()}@example.com")
    user = _stored(data["user"]["id"])

    assert user.marketing_opt_in is False
    assert user.marketing_opt_in_at is None


def test_ticking_the_box_is_recorded_with_the_moment(client):
    """"When did they agree" is the question a complaint asks, and `true` is
    not an answer to it."""
    data = register_user(
        client, email=f"yes-{uuid.uuid4()}@example.com", marketing_opt_in=True
    )
    user = _stored(data["user"]["id"])

    assert user.marketing_opt_in is True
    assert user.marketing_opt_in_at is not None


def test_saying_no_explicitly_stamps_nothing(client):
    data = register_user(
        client, email=f"no-{uuid.uuid4()}@example.com", marketing_opt_in=False
    )
    user = _stored(data["user"]["id"])

    assert user.marketing_opt_in is False
    assert user.marketing_opt_in_at is None
