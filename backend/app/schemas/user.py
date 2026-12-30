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


class UserAdminOut(UserOut):
    """A user plus what they have bought.

    Only the admin list serves this. Buying history is not on UserOut
    because every signed-in user reads that for themselves, and their own
    spend is not something the account page should be carrying around.
    """

    # How many purchases, ever — tier passes, subscriptions and top-ups.
    purchases: int = 0
    # Formatted for reading; the minor units are beside it for sorting,
    # because a UI that sorts "NGN 1,000.00" as text puts it before
    # "NGN 900.00".
    spend: str | None = None
    spend_minor: int = 0
    # What they last bought. Empty for a purchase made before this was
    # recorded, rather than guessed at from the credit count.
    last_item: str | None = None
    last_purchase_at: datetime | None = None


class ManualGrantIn(BaseModel):
    """Put right a payment that never reached us.

    Paystack's reference is required, not optional. It is what makes this
    safe to use while a webhook is still being retried: the grant is keyed
    on it, so the retry finds the row and stops rather than paying out a
    second time. It is also the only thing that ties the account change
    back to a real transaction when someone asks later why this user is on
    Pro.
    """

    tier: SubscriptionTier
    reference: str = Field(min_length=3, max_length=100)
    days: int = Field(default=30, ge=1, le=366)
    # What they actually paid, in minor units, so the sale is reported at
    # the price charged rather than at today's.
    amount: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=3)
