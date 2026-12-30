import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.models.enums import ExperienceLevel, JobLane, JobStatus, JobType
from app.services.ghost_detection import classify


class JobCreate(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    description: str = Field(min_length=20)
    requirements: list[str] = Field(default_factory=list)
    location: str
    salary_range: str | None = None
    job_type: JobType
    experience_level: ExperienceLevel


class JobUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    requirements: list[str] | None = None
    location: str | None = None
    salary_range: str | None = None
    job_type: JobType | None = None
    experience_level: ExperienceLevel | None = None


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    employer_id: uuid.UUID | None
    employer_name: str | None
    company_name: str | None
    title: str
    description: str
    requirements: list[str]
    location: str
    salary_range: str | None
    job_type: JobType
    experience_level: ExperienceLevel
    status: JobStatus
    rejection_reason: str | None
    is_featured: bool
    application_count: int
    source: str
    source_url: str | None
    # Where to apply, when we have found it. Null falls back to source_url:
    # a listing pointing somewhere beats one pointing nowhere.
    apply_url: str | None = None
    lane: JobLane | None
    is_remote: bool
    restricted_to: str | None
    market: str | None
    ghost_score: int | None
    ghost_flags: list[str]
    created_at: datetime
    # Whether what follows has been redacted for this viewer. The client
    # needs to know so it can offer the way out, not so it can do the
    # hiding — that already happened.
    locked: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ghost_band(self) -> str:
        return classify(self.ghost_score)


class JobRejectRequest(BaseModel):
    reason: str = Field(min_length=3)


class FeedItemOut(BaseModel):
    """A job as it appears in *this* user's feed.

    Everything the card needs to render and act comes in one payload: the
    listing, how it scored for this user, and whether they already acted on
    it. The alternative — the client fetching matches and applications
    separately and joining them — is three round trips and a race where an
    Apply button reappears on a job that was just applied to.
    """

    job: JobOut
    fit_score: float | None = None
    fit_reason: str | None = None
    applied: bool = False
    # How far we have got with filing it, for the ones a person files by
    # hand. The card said a flat "Applied" the moment the row existed, which
    # promised something that had not happened yet — the user's own
    # applications page said "queued" at the same moment.
    concierge_status: str | None = None
    outreach_sent: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def can_apply_directly(self) -> bool:
        """Internal listings accept an application here; external ones can't.

        An aggregated job lives on someone else's site behind their own form.
        We cannot submit it, so the honest affordance for those is outreach to
        a human plus a link out — never a button that pretends to apply.
        """
        return self.job.source == "internal"


def job_out_for(job, viewer=None, unlocked_job_ids=None, *, show_title=False) -> JobOut:
    """The one place a job becomes a payload for a user.

    Every route that returns a job to a person goes through here. A second
    path that forgot to redact would not fail any test — it would just
    quietly serve the company name — so there is deliberately only one.

    `show_title` leaves the title readable while still withholding the
    company and the apply link. It exists for the public landing page, where
    an advert has already named the role in public: bulleting it there would
    hide something the campaign itself published, and a page of half-dotted
    headlines reads as broken rather than as locked. What keeps a listing
    from being found is the company alongside the title, and that stays
    hidden. Everywhere else the default holds.
    """
    from app.services import visibility

    locked = visibility.is_locked(job, viewer, unlocked_job_ids)
    out = JobOut.model_validate(job)
    if not locked:
        return out
    redacted = visibility.redact(job)
    if show_title:
        redacted.pop("title", None)
    return out.model_copy(update={**redacted, "locked": True})
