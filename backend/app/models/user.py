import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Enum, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.db.base import Base
from app.models.enums import SubscriptionTier, UserRole


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(Enum(UserRole, name="user_role"), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # The address an admin uses to apply on this person's behalf, e.g.
    # jennifer@jobquick.site. Recorded rather than derived: the mailbox has to
    # be created by hand, two users can share a first name, and the account
    # registered on a job board must match whatever was actually used.
    concierge_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Free-text home market for geo-eligibility boosting (e.g. "Nigeria",
    # "Philippines"). Null means no boost is applied — scoring degrades
    # gracefully to skills/experience fit only.
    home_market: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Optional free-text steer for outreach drafting, e.g. "pivoting from
    # sales into RevOps" — never fabricated content, just tone/emphasis.
    positioning_statement: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # E.164, e.g. "+2348031234567". Normalised before storage — the WhatsApp
    # API silently fails on anything else, so a number that cannot be made
    # valid is refused at entry rather than found broken at 07:30.
    whatsapp_number: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # When this person first messaged the business number.
    #
    # Meta drops a marketing template to anyone who has never engaged with the
    # business: the send is accepted with a 200 and the message never arrives,
    # with no error anywhere the sender can see. The daily digest is
    # classified as marketing — Meta refused Utility for it, because a digest
    # of new matches reads as re-engagement rather than a transaction — so
    # until somebody has messaged us once, WhatsApp cannot reach them at all.
    # Set by the inbound webhook, which is the only honest source: a click on
    # our own button proves nothing about whether the message was sent.
    whatsapp_opted_in_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    subscription_tier: Mapped[SubscriptionTier] = mapped_column(
        Enum(SubscriptionTier, name="subscription_tier"), nullable=False, default=SubscriptionTier.free
    )
    ai_credits: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Exempt from charging entirely: every action is allowed and nothing is
    # debited. For the operator's own accounts, which have to be able to use
    # the product without buying from themselves. Deliberately a flag rather
    # than a very large balance — a balance runs out eventually, at the worst
    # possible moment, and reads in the ledger as though somebody paid.
    unlimited_credits: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # When this account last signed in or refreshed a session.
    #
    # The morning run used to score for every job seeker who had ever
    # registered. A dormant account costs exactly as much as the best
    # customer and reads nothing, so this is what lets the scheduler leave it
    # alone. Null means "never recorded" — those are treated as active, so
    # nobody is skipped because this column arrived after they signed up.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Consent to marketing email, given at signup and never assumed.
    #
    # Default false, and the box is unticked: a pre-ticked box is not
    # consent under the NDPR or the GDPR, and a list built on one is a list
    # that cannot be used. Stored with the moment it was given, because the
    # question a complaint asks is "when did they agree", and "true" is not
    # an answer to it.
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    marketing_opt_in_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    is_approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    paystack_customer_code: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    # When a tier was bought as a one-off pass rather than a subscription,
    # this is when it lapses. Null means the tier does not expire on its own:
    # free accounts, and real Paystack subscriptions, which end by webhook.
    #
    # Passes exist because card payments are not live on every Paystack
    # account, and a subscription needs a card (or a direct-debit mandate,
    # which asks for a BVN). A one-off charge takes a bank transfer or USSD,
    # which work, so a plan can be sold as thirty days at a time.
    tier_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # When this account's credits stop being usable. Every grant pushes it
    # out, so the balance has one validity date rather than a date per
    # batch — simple to state on a page and simple to reason about when
    # somebody asks why a number changed.
    #
    # Null means this balance does not expire: accounts credited before
    # expiry existed, who were told it never would.
    credits_expire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    paystack_subscription_code: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Paystack hands out this token exactly once, on the subscription.create
    # webhook, and cancelling a subscription requires it alongside the code.
    # It is not re-fetchable, so losing it means a user who cannot cancel
    # without someone opening the Paystack dashboard for them.
    paystack_email_token: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Where this account came from, as the landing URL said. Written once at
    # registration and never updated: it answers "which ad produced this
    # person", and an answer that changes later answers nothing.
    #
    # Indexed on source because every report groups by it. The rest are read
    # only alongside it, so they ride the same rows.
    #
    # Short columns on purpose. These arrive from a query string, which
    # anybody can write, so the width is the limit rather than a promise
    # about what fits.
    utm_source: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    utm_medium: Mapped[str | None] = mapped_column(String(100), nullable=True)
    utm_campaign: Mapped[str | None] = mapped_column(String(100), nullable=True)
    utm_content: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Kept out of every count: the accounts made while testing the product.
    # Without it the first week of an ad campaign is measured against a
    # signup number the owner produced themselves, which is the one figure
    # that must not be flattering by accident.
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
