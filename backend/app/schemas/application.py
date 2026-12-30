import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ApplicationStatus, ConciergeStatus, FilingChannel


class ApplicationCreate(BaseModel):
    job_id: uuid.UUID
    cover_letter: str | None = None
    tailored_bullets: list[str] = Field(default_factory=list)
    # Take the saved draft for this job when the client sends no text of its
    # own. Applying should not silently drop a letter the user has already
    # written and paid for just because a button posted the bare job id.
    use_draft: bool = True

    # Which kind of application this is, for an external listing.
    #
    # True, the default, is the paid one: we file it on the employer's site.
    # False records that the user applied themselves, which costs nothing
    # and is the only way a free account can finish what it started — it
    # unlocked the listing, went to the employer, and had nowhere to say so.
    #
    # Defaulted to True because that is what this endpoint did before the
    # field existed, and a client that does not know about it must not have
    # its paid apply silently become a note.
    is_concierge: bool = True


class ApplicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    candidate_email: str
    cover_letter: str | None
    tailored_bullets: list[str]

    status: ApplicationStatus
    is_concierge: bool
    concierge_status: ConciergeStatus | None
    concierge_note: str | None
    submitted_at: datetime | None
    ai_match_score: float | None
    created_at: datetime


class ApplicationStatusUpdate(BaseModel):
    status: ApplicationStatus


class ApplicationDraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_id: uuid.UUID
    cover_letter: str
    bullets: list[str]
    edited: bool
    created_at: datetime
    updated_at: datetime


class ApplicationDraftEdit(BaseModel):
    cover_letter: str = Field(max_length=20000)
    bullets: list[str] = Field(default_factory=list, max_length=12)


class ConciergeAllowanceOut(BaseModel):
    """What this user may still ask for, so the UI can say so before they
    click rather than after."""

    remaining: int | None          # None = unlimited (Elite)
    allowance: int
    credit_cost: int
    # What a look costs, as opposed to an application. Sent from here so the
    # UI never hardcodes a price — a stale number in the client is a promise
    # broken at the moment somebody clicks.
    unlock_credit_cost: int
    credits: int


class ConciergeQueueItem(BaseModel):
    """One job waiting to be filed, with everything the admin needs in front
    of them — chasing the CV and the letter across three pages is how a
    queue stops getting worked."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    concierge_status: ConciergeStatus | None
    concierge_note: str | None
    submitted_at: datetime | None
    filed_via: FilingChannel | None

    # Who is on it, if anyone. A name rather than an id: the point of showing
    # it is that a second person reads it and moves to another row.
    claimed_by: str | None = None
    claimed_by_me: bool = False

    candidate_id: uuid.UUID
    candidate_name: str
    candidate_email: str
    # The address to apply under. Null until an admin has set one up.
    concierge_email: str | None
    suggested_concierge_email: str

    job_id: uuid.UUID
    job_title: str
    company_name: str | None
    job_location: str
    source: str
    source_url: str | None
    # The employer's application, when it has been found. Without it,
    # whoever files this starts on a page about the job and has to find the
    # real form themselves — every time.
    apply_url: str | None = None

    cover_letter: str | None
    tailored_bullets: list[str]

    # The CV, which the queue did not hand over at all. Somebody was being
    # asked to apply on another person's behalf without the document the
    # application is made of.
    cv_file_name: str | None = None
    has_cv_file: bool = False
    # The extracted text as well as the file: plenty of forms want it pasted
    # into a box rather than uploaded, and retyping it from a PDF is how an
    # application acquires typos that are not the candidate's.
    cv_text: str | None = None


class ConciergeUpdate(BaseModel):
    concierge_status: ConciergeStatus
    note: str | None = Field(default=None, max_length=2000)
    # Recorded here because setting it is part of filing the first one.
    concierge_email: str | None = None
    # Asked for at the moment the agent knows the answer, which is the only
    # moment anyone does. Optional, so a hurried mark is never blocked on it:
    # a queue that refuses finished work in order to collect a statistic
    # stops being worked.
    filed_via: FilingChannel | None = None


class ApplicationStatusAdminUpdate(BaseModel):
    """Employer-side progress, which only the admin hears about for a
    concierge application — the replies go to the address we applied under."""

    status: ApplicationStatus
    note: str | None = Field(default=None, max_length=2000)
