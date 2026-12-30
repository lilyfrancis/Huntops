from pydantic import BaseModel

from app.schemas.job import JobOut


class ShowcaseCounts(BaseModel):
    open_jobs: int
    with_salary: int
    you_can_apply_to: int


class ShowcaseOut(BaseModel):
    """Everything the landing page renders, so no figure on it is typed by
    hand. A hardcoded job count is wrong the day after it is written, and
    wrong in the direction that makes the page a lie."""

    featured: JobOut | None
    # The advert pointed at a role that has since been taken down. Said out
    # loud rather than silently swapped for another job.
    featured_expired: bool
    jobs: list[JobOut]
    counts: ShowcaseCounts
    # Pro's credits divided by what an application costs. Derived, never
    # written down, so the page cannot promise a number the plan stops
    # covering the day somebody changes a price.
    applications_per_plan: int
    free_reveals: int
