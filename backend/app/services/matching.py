from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.resume import Resume
from app.models.user import User
from app.schemas.ai import JobFitScore, validate_or_raise
from app.services import ai_client, geo

settings = get_settings()

SYSTEM_PROMPT = "You are an expert job matching AI. Provide detailed, objective assessments."
MIN_SCORE_THRESHOLD = 50


def _build_prompt(resume: Resume, jobs: list[Job], home_market: str | None) -> str:
    jobs_summary = "\n".join(
        f"{i}. {job.title} | Location: {job.location} | Remote: {job.is_remote} | "
        f"Restricted to: {job.restricted_to or 'none'} | "
        f"Requirements: {', '.join(job.requirements[:5])} | "
        f"{job.description[:200]}"
        for i, job in enumerate(jobs)
    )

    geo_note = (
        f"\nThe candidate is based in {home_market}. Treat a job as a strong geographic fit if it is "
        f"remote with no restriction, or if its 'Restricted to' matches the candidate's location. "
        f"Score location_score low if the job is restricted to a different country/region."
        if home_market
        else ""
    )

    return f"""Candidate Profile:
Skills: {', '.join(resume.parsed_skills)}
Experience: {resume.experience_years or 0} years
Education: {resume.education or 'Not specified'}
{geo_note}

Available Jobs:
{jobs_summary}

For each job, provide:
1. Overall match score (0-100)
2. Skills match score (0-100)
3. Experience match score (0-100)
4. Location/remote fit (0-100)
5. Brief reason — at most 15 words

Respond ONLY with a valid JSON array, one object per job, in this exact format:
[
  {{
    "job_index": 0,
    "overall_score": 85,
    "skills_score": 90,
    "experience_score": 80,
    "location_score": 85,
    "reason": "Strong technical match with relevant experience"
  }}
]"""


# One scored job is five numbers and a short sentence — about 80 tokens of
# JSON. 120 leaves room for a wordier model without being wasteful, since
# max_tokens is a ceiling and unused budget costs nothing.
TOKENS_PER_SCORED_JOB = 120
SCORING_TOKEN_FLOOR = 1000


def _scoring_budget(job_count: int) -> int:
    """Room for every job to be scored.

    This was a flat 2000 while MAX_MATCH_CANDIDATES is 40, so a full
    candidate set needed roughly 3000 and the reply was cut off mid-array.
    Truncated JSON does not parse, and the error said only "AI response was
    not valid JSON" — so every match run failed, and the page reported it as
    having found nothing.
    """
    return max(SCORING_TOKEN_FLOOR, job_count * TOKENS_PER_SCORED_JOB)


def score_jobs(resume: Resume, jobs: list[Job], home_market: str | None) -> list[tuple[Job, JobFitScore, bool]]:
    """Returns (job, score, geo_boost_applied) tuples, geo-boosted and sorted best-first."""
    if not jobs:
        return []

    raw = ai_client.complete_json(
        feature="scoring",
        system=SYSTEM_PROMPT,
        prompt=_build_prompt(resume, jobs, home_market),
        model=settings.ANTHROPIC_SCORING_MODEL,
        max_tokens=_scoring_budget(len(jobs)),
    )
    scores: list[JobFitScore] = validate_or_raise(JobFitScore, raw)

    results = []
    for score in scores:
        if score.job_index >= len(jobs):
            continue
        job = jobs[score.job_index]

        # `geo.admits` rather than an equality test: restrictions are no longer
        # only country names. A remote role advertised for EMEA is open to
        # somebody whose home market is Nigeria, and string equality called
        # that ineligible and withheld the boost from exactly the listings
        # this boost exists to surface.
        geo_eligible = job.is_remote and bool(home_market) and geo.admits(job.restricted_to, home_market)
        boost_applied = bool(home_market and geo_eligible)
        if boost_applied:
            score.overall_score = min(100, score.overall_score + settings.GEO_MATCH_BOOST)

        results.append((job, score, boost_applied))

    results.sort(key=lambda r: r[1].overall_score, reverse=True)
    return results


def unscored_for(db: Session, user: User, query, limit: int, *, ai_only: bool = False) -> list[Job]:
    """The newest jobs from `query` that this user has no score for yet.

    Scoring used to take the newest N from the feed and send all of them. A
    job sits in that window for days, so the same job was scored for the same
    person again every morning — and because a rejected job left no trace, it
    was rejected again, and again, at full price. In a steady state this is
    the difference between paying for forty jobs a day and paying for the few
    that actually arrived.
    """
    return (
        _unscored_query(db, user, query, ai_only=ai_only)
        .order_by(desc(Job.created_at))
        .limit(limit)
        .all()
    )


def _unscored_query(db: Session, user: User, query, *, ai_only: bool = False):
    """`query`, minus every job this user already has a score for.

    Excluded in SQL rather than by walking a page of results. The walk took
    the newest `limit * 4` rows and then dropped the scored ones, which works
    until those rows are all scored — and then it returns nothing, for ever,
    while hundreds of older jobs that match the user's filters sit unscored
    and unreachable. Pressing Refresh did nothing and said nothing.

    NOT EXISTS rather than NOT IN: a user with thousands of scores would
    otherwise inline thousands of ids into every query, and NOT IN against a
    nullable column has the wrong semantics if a null ever appears.
    """
    conditions = [JobMatch.user_id == user.id, JobMatch.job_id == Job.id]
    if ai_only:
        # A heuristic score counts as unscored to the model, so the rows it
        # has never read are the ones it picks up when credit returns — and
        # the ones it has read are never paid for twice.
        conditions.append(JobMatch.scored_by == "ai")
    scored = db.query(JobMatch.id).filter(*conditions).exists()
    return query.filter(~scored)


def count_unscored(db: Session, user: User, query) -> int:
    """How many jobs match this user's filters and have never been scored.

    The number behind "why is it only showing one". A page that says
    "1 of 1" when 300 eligible jobs are waiting is telling the truth about
    the wrong thing.
    """
    return _unscored_query(db, user, query).count()


def persist_matches(
    db: Session,
    user: User,
    scored: list[tuple[Job, JobFitScore, bool]],
    min_score: float = MIN_SCORE_THRESHOLD,
    *,
    scored_by: str = "ai",
) -> list[tuple[JobMatch, Job]]:
    """Record every score, and return the ones that cleared the threshold.

    Everything is written, including the scores that did not make the cut.
    That row is the only memory the system has that this job was already
    considered for this person; without it the job comes back through the
    candidate list tomorrow and is paid for again. Readers that mean "good
    matches" — the digest, the matches list, the momentum count — apply the
    threshold themselves.

    Shared by the interactive /api/ai/match-jobs endpoint and the scheduled
    daily digest, so both write through the exact same rule instead of two
    copies drifting apart.
    """
    persisted = []
    for job, score, geo_boost_applied in scored:
        match = db.query(JobMatch).filter(JobMatch.user_id == user.id, JobMatch.job_id == job.id).first()
        if match is None:
            match = JobMatch(user_id=user.id, job_id=job.id, fit_score=0)
            db.add(match)

        match.fit_score = score.overall_score
        match.skills_score = score.skills_score
        match.experience_score = score.experience_score
        match.geo_score = score.location_score
        match.geo_boost_applied = geo_boost_applied
        match.reason = score.reason
        match.scored_by = scored_by
        if score.overall_score >= min_score:
            persisted.append((match, job))

    return persisted
