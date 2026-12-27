import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.enums import SubscriptionTier, UserRole
from app.schemas.preference import PreferenceUpdate


class SignupAttribution(BaseModel):
    """Where the visitor came from, as their landing URL said.

    Every field optional, because a visitor who typed the address in has no
    campaign and that is a real answer, not a missing one.

    Capped at the width of the columns behind them and silently trimmed
    rather than rejected: these come from a query string anybody can write,
    and a long one is a mangled link or someone poking at the form — in
    neither case is refusing the registration the right response. Losing
    the tail of a campaign name costs a row in a report; refusing costs a
    customer.
    """

    source: str | None = Field(default=None, max_length=100)
    medium: str | None = Field(default=None, max_length=100)
    campaign: str | None = Field(default=None, max_length=100)
    content: str | None = Field(default=None, max_length=100)

    @field_validator("source", "medium", "campaign", "content", mode="before")
    @classmethod
    def trim_to_width(cls, v: object) -> object:
        if not isinstance(v, str):
            return v
        # Whitespace-only is absence, not a source called " ".
        trimmed = v.strip()[:100]
        return trimmed or None


class UserCreate(BaseModel):
    email: EmailStr
    password: str
    full_name: str
    role: UserRole
    company_name: str | None = None

    # Absent means no. Consent is something somebody does, not something a
    # missing field implies.
    marketing_opt_in: bool = False

    # Job seekers pick their market and job type during signup, so the feed is
    # already theirs the first time they see it. Optional so the API stays
    # usable without it, and so an employer registration doesn't carry a
    # meaningless field.
    preferences: PreferenceUpdate | None = None

    # Recorded once, here, and never updated. It answers which ad produced
    # this person, and an answer that changes later answers nothing.
    attribution: SignupAttribution | None = None

    @field_validator("role")
    @classmethod
    def role_must_be_self_registerable(cls, v: UserRole) -> UserRole:
        if v == UserRole.admin:
            raise ValueError("Admin accounts cannot be self-registered")
        return v


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: UserRole
    company_name: str | None
    home_market: str | None
    positioning_statement: str | None
    whatsapp_number: str | None
    subscription_tier: SubscriptionTier
    ai_credits: int
    # Served beside the balance, not on a separate call: the number and the
    # date it stops being worth anything are one fact, and a page that can
    # render the first without the second will.
    credits_expire_at: datetime | None = None
    # Shown so the UI can say "unlimited" rather than a number that never
    # moves, which otherwise reads as the balance being stuck.
    unlimited_credits: bool = False
    is_approved: bool
    # Served so the admin Users page can show which accounts the signup
    # counts are skipping. Without it the exclusion is invisible, and an
    # owner cannot tell a quiet week from a miscounted one.
    is_test: bool = False
    created_at: datetime


class UserProfileUpdate(BaseModel):
    full_name: str | None = None
    whatsapp_number: str | None = None
    company_name: str | None = None
    home_market: str | None = None
    positioning_statement: str | None = None


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserOut


class RefreshRequest(BaseModel):
    refresh_token: str


class AccessTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
