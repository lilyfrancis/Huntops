import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, field_validator

from app.models.enums import SubscriptionTier, UserRole
from app.schemas.preference import PreferenceUpdate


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
