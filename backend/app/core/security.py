import uuid
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import get_db
from app.models.enums import UserRole
from app.models.user import User
from app.services import credits, tier_passes

settings = get_settings()
security = HTTPBearer()
# auto_error off: this one answers None instead of raising for anonymous.
optional_security = HTTPBearer(auto_error=False)


class TokenType(str, Enum):
    access = "access"
    refresh = "refresh"
    oauth_state = "oauth_state"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))


def validate_password_strength(password: str) -> None:
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    has_upper = any(c.isupper() for c in password)
    has_lower = any(c.islower() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not (has_upper and has_lower and has_digit):
        raise HTTPException(
            status_code=400, detail="Password must contain uppercase, lowercase, and a number"
        )


def _create_token(
    subject: str, token_type: TokenType, expires_delta: timedelta, **extra: Any
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": subject,
        "type": token_type.value,
        "iat": now,
        "exp": now + expires_delta,
        "jti": str(uuid.uuid4()),
    }
    payload.update(extra)
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_access_token(user_id: uuid.UUID) -> str:
    return _create_token(str(user_id), TokenType.access, timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))


def create_refresh_token(user_id: uuid.UUID) -> str:
    return _create_token(str(user_id), TokenType.refresh, timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))


class OAuthPurpose(str, Enum):
    """Which flow a Gmail consent was started for.

    Only one flow remains — alert mailboxes moved to IMAP — but the claim stays
    in the state so a second flow can never be added without deciding what it
    is, and so an old token minted for a different purpose can't be replayed.
    """

    user_inbox = "user_inbox"


def create_oauth_state_token(
    user_id: uuid.UUID, purpose: OAuthPurpose = OAuthPurpose.user_inbox, **claims: Any
) -> str:
    """Short-lived signed state for OAuth redirects — the callback is hit by the
    browser with no Authorization header, so this is how it recovers which
    user initiated the flow, and which flow it was, without trusting an
    unsigned query param.

    `claims` carries anything the caller chose before the consent screen and
    needs back afterwards (a mailbox's market, say). Signed, so the round trip
    through the user's browser can't rewrite it.
    """
    return _create_token(
        str(user_id), TokenType.oauth_state, timedelta(minutes=10), purpose=purpose.value, **claims
    )


def decode_token(token: str, expected_type: TokenType) -> dict:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    if payload.get("type") != expected_type.value:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong token type")
    return payload


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    payload = decode_token(credentials.credentials, TokenType.access)
    user_id = payload.get("sub")
    try:
        user = db.get(User, uuid.UUID(user_id))
    except (ValueError, TypeError):
        user = None

    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if user.is_suspended:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account suspended")
    # A thirty-day pass has to stop working the moment it runs out, not
    # whenever a nightly sweep next happens to run. Checking it here, where
    # every authenticated request already loads the row, means no endpoint
    # can read a stale tier by forgetting to ask.
    tier_passes.expire_if_due(db, user)
    # Same reason, same place: a lapsed balance has to stop being spendable
    # on the request that notices, not whenever a sweep next runs.
    credits.expire_if_due(db, user)
    return user


def get_current_user_optional(
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_security),
    db: Session = Depends(get_db),
) -> User | None:
    """The viewer if there is one, None if not — never a 401.

    For routes that are public but show more to a signed-in user. A bad or
    expired token is treated as anonymous rather than rejected: the page
    still works, it just shows the anonymous version.
    """
    if credentials is None:
        return None
    try:
        payload = decode_token(credentials.credentials, TokenType.access)
        user = db.get(User, uuid.UUID(payload.get("sub")))
    except (HTTPException, ValueError, TypeError):
        return None
    return None if user is None or user.is_suspended else user


def require_role(*roles: UserRole):
    def _check(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this action")
        return current_user

    return _check


require_admin = require_role(UserRole.admin)
require_employer = require_role(UserRole.employer)
require_job_seeker = require_role(UserRole.job_seeker)
