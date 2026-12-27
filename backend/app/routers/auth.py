import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.limiter import limiter
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    hash_password,
    validate_password_strength,
    verify_password,
    TokenType,
)
from app.db.base import get_db
from app.models.enums import UserRole
from app.models.user import User
from app.models.user_preference import UserPreference
from app.schemas.user import AccessTokenOut, RefreshRequest, SignupAttribution, TokenPair, UserCreate, UserLogin, UserOut
from app.services import credits as credits_service
from app.services.credits import adjust_credits

router = APIRouter(prefix="/api/auth", tags=["auth"])
settings = get_settings()


def _touch(db: Session, user: User) -> None:
    """Record that this account is in use.

    Written at most once a day. Every refresh writing a row would turn a
    read-mostly table into a write on every page load, for a field whose
    whole job is answering "has this person been here in the last three
    weeks".
    """
    now = datetime.now(timezone.utc)
    last = user.last_seen_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if last is None or (now - last) > timedelta(hours=20):
        user.last_seen_at = now
        db.commit()


def _issue_tokens(user: User) -> TokenPair:
    return TokenPair(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id),
        user=UserOut.model_validate(user),
    )


@router.post("/register", response_model=TokenPair, status_code=201)
@limiter.limit("10/hour")
def register(request: Request, payload: UserCreate, db: Session = Depends(get_db)) -> TokenPair:
    if not settings.ENABLE_SIGNUP:
        raise HTTPException(status_code=403, detail="Signups are currently disabled")

    if db.query(User).filter(User.email == payload.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    validate_password_strength(payload.password)

    # An unattributed signup is the normal case, not an error: somebody who
    # typed the address in has no campaign. Defaulting to an empty record
    # keeps that out of the four assignments below.
    attribution = payload.attribution or SignupAttribution()

    is_approved = True
    if payload.role == UserRole.employer:
        is_approved = settings.AUTO_APPROVE_EMPLOYERS

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        role=payload.role,
        company_name=payload.company_name if payload.role == UserRole.employer else None,
        is_approved=is_approved,
        ai_credits=0,
        marketing_opt_in=payload.marketing_opt_in,
        # Stamped only when they actually agreed. The question a complaint
        # asks is "when did they agree", and a bare true is not an answer.
        marketing_opt_in_at=datetime.now(timezone.utc) if payload.marketing_opt_in else None,
        # created_at is the signup date, so nothing else records it. These
        # four say which ad produced that date.
        utm_source=attribution.source,
        utm_medium=attribution.medium,
        utm_campaign=attribution.campaign,
        utm_content=attribution.content,
    )
    db.add(user)
    db.flush()  # assigns user.id without committing yet

    if payload.role == UserRole.job_seeker:
        # Written in the same transaction as the user: a signup that created an
        # account but lost the market they chose would drop them into an
        # unfiltered feed with no sign anything went wrong.
        prefs = UserPreference(user_id=user.id)
        if payload.preferences is not None:
            for field, value in payload.preferences.model_dump(exclude_unset=True).items():
                setattr(prefs, field, value)
            prefs.onboarded_at = datetime.now(timezone.utc)
        db.add(prefs)

    adjust_credits(
        db, user, action="signup_bonus", amount=settings.FREE_TIER_CREDITS,
        valid_days=credits_service.validity_for(settings.FREE_TIER_CREDITS),
    )

    db.commit()
    db.refresh(user)

    return _issue_tokens(user)


@router.post("/login", response_model=TokenPair)
@limiter.limit("5/minute")
def login(request: Request, payload: UserLogin, db: Session = Depends(get_db)) -> TokenPair:
    user = db.query(User).filter(User.email == payload.email).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if user.is_suspended:
        raise HTTPException(status_code=403, detail="Account suspended")

    _touch(db, user)
    return _issue_tokens(user)


@router.post("/refresh", response_model=AccessTokenOut)
def refresh(payload: RefreshRequest, db: Session = Depends(get_db)) -> AccessTokenOut:
    token_payload = decode_token(payload.refresh_token, TokenType.refresh)
    try:
        user = db.get(User, uuid.UUID(token_payload["sub"]))
    except (ValueError, TypeError):
        user = None
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    if user.is_suspended:
        raise HTTPException(status_code=403, detail="Account suspended")

    # Stamped on refresh as well as login: somebody who keeps the app open for
    # weeks signs in once, and counting only logins would call them dormant
    # while they are using it daily.
    _touch(db, user)
    return AccessTokenOut(access_token=create_access_token(user.id))


@router.get("/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user
