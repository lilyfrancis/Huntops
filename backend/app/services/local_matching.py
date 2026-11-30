"""Scoring a CV against a job without calling a model.

The model scorer is better and this does not pretend otherwise. What it is
for is the case where there is no model: a provider account out of credit,
or an outage. Without it a new user signs up, uploads a CV and sees an empty
Matches page, which is the moment they decide the product does not work —
and they are the person whose payment buys the credit back.

Two things this deliberately is not:

It is not another user's scores copied across. A score is a claim about one
person's CV against one job, and lending it to somebody else makes it false;
the reason text would describe skills the reader does not have, which is
both a lie and immediately obvious.

It is not a random number dressed up as a match. Every score here is
computed from the words in the user's own CV against the words in the
listing, and the reason names the overlap it found, so a reader can check
it. It scores lower and flatter than the model does, because term overlap
genuinely knows less than reading does.

Matches made this way are marked `scored_by="heuristic"`, which is what lets
the model re-score exactly these — and only these — once credit is back,
without paying twice for the ones it has already read.
"""

import re

from app.models.enums import ExperienceLevel
from app.models.job import Job
from app.models.resume import Resume
from app.schemas.ai import JobFitScore
from app.services import geo

# Words that appear in every CV and every listing, so their overlap says
# nothing. Kept short on purpose: a long stop list starts removing real
# signal ("lead", "support", "design" are all job families here).
_STOPWORDS = frozenset("""
a an and are as at be been by for from has have in is it its of on or our that the their them they
this to was were will with you your we us able about across all also any been both can could do does
each etc from how into more most must new not now off other over own same should so some such than
then there these those through too under up very via what when where which while who why would year
years experience work working role team company business strong excellent good great strong ability
responsibilities requirements including plus candidate candidates job position opportunity
""".split())

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9+#.\-]{1,}")
# \b at the front matters: without it "2019 years" matches the trailing
# "19", and a CV that mentions a date reads as nineteen years of experience.
_YEARS_RE = re.compile(r"\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b", re.I)

_SENIORITY_WORDS: dict[ExperienceLevel, tuple[str, ...]] = {
    ExperienceLevel.entry: ("intern", "graduate", "junior", "trainee", "entry"),
    ExperienceLevel.mid: ("engineer", "analyst", "specialist", "associate", "officer"),
    ExperienceLevel.senior: ("senior", "sr", "lead"),
    ExperienceLevel.lead: ("lead", "principal", "staff", "head"),
    ExperienceLevel.executive: ("director", "vp", "chief", "ceo", "cto", "coo", "founder"),
}

# Roughly what each level expects, for comparing against "N years" in a CV.
_LEVEL_YEARS = {
    ExperienceLevel.entry: 0,
    ExperienceLevel.mid: 3,
    ExperienceLevel.senior: 6,
    ExperienceLevel.lead: 8,
    ExperienceLevel.executive: 12,
}


def terms(text: str | None) -> set[str]:
    """The words worth comparing, lowercased and de-duplicated."""
    if not text:
        return set()
    return {w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS and len(w) > 2}


def years_in(text: str | None) -> int | None:
    """The largest "N years" a CV claims, or None.

    Largest rather than first: a CV lists several spans and the total is the
    one that matters, while the first is usually the most recent job alone.
    Anything over 50 is a date range misread as a duration.
    """
    found = [int(m) for m in _YEARS_RE.findall(text or "")]
    plausible = [y for y in found if y <= 50]
    return max(plausible) if plausible else None


def _skills_score(cv_terms: set[str], job: Job) -> tuple[float, list[str]]:
    """Overlap between the CV and what the listing asks for.

    Requirements are weighted far above the description: a requirements list
    is the employer naming what they want, while a description is mostly
    prose about the company, and matching on it rewards CVs for containing
    the word "innovative".
    """
    required = set()
    for item in job.requirements or []:
        required |= terms(item)
    title_terms = terms(job.title)

    hit_required = sorted(required & cv_terms)
    hit_title = sorted(title_terms & cv_terms)

    if required:
        covered = len(hit_required) / len(required)
    else:
        # Nothing stated to match against. Fall back to the title and start
        # from the middle rather than from zero — absence of a requirements
        # list is not evidence that the person is a bad fit.
        covered = (len(hit_title) / len(title_terms)) if title_terms else 0.0
        covered = 0.5 + covered / 2

    title_bonus = min(len(hit_title), 3) / 3 * 0.2
    score = min(1.0, covered * 0.8 + title_bonus) * 100
    return score, (hit_required or hit_title)[:6]


def _experience_score(cv_text: str, cv_years: int | None, job: Job) -> float:
    """How close the CV's seniority looks to the listing's.

    Years when the CV states them, the seniority words in it otherwise.
    Over-qualified costs less than under-qualified, because a senior person
    can take a mid role and the reverse does not happen.
    """
    wanted = _LEVEL_YEARS.get(job.experience_level, 3)
    if cv_years is not None:
        gap = cv_years - wanted
        if gap >= 0:
            return 100.0 if gap <= 4 else 80.0
        return max(25.0, 100.0 + gap * 12)

    lowered = cv_text.lower()
    if any(w in lowered for w in _SENIORITY_WORDS.get(job.experience_level, ())):
        return 75.0
    # Nothing to go on. The middle, not zero: an unreadable CV is not a bad one.
    return 55.0


def _location_score(job: Job, eligibility: list[str], home_market: str | None) -> tuple[float, bool]:
    """Whether this person can actually take the job, and the geo boost.

    The same rule the feed's eligibility filter uses, so a job that survives
    the filter is never then marked down here for the same reason.
    """
    places = [p for p in (eligibility or []) if p] or ([home_market] if home_market else [])
    if not places:
        return 60.0, False

    for place in places:
        canonical = geo.canonical(place)
        if canonical is None:
            continue
        if geo.admits(job.restricted_to, canonical):
            boost = bool(job.is_remote and home_market and geo.admits(job.restricted_to, home_market))
            return (95.0 if job.is_remote else 85.0), boost
        if canonical.lower() in (job.location or "").lower():
            return 85.0, False
    return 30.0, False


def score_job(
    resume: Resume, job: Job, *, eligibility: list[str] | None = None, home_market: str | None = None
) -> tuple[JobFitScore, bool]:
    """One job, scored from the CV's own words. Returns (score, geo_boost)."""
    cv_text = resume.raw_text or ""
    # Parsed skills when the model has read the CV, the raw text when it has
    # not — which is the whole point: a CV accepted during an outage has no
    # parsed skills and still has to be scoreable.
    cv_terms = terms(cv_text) | {t for s in (resume.parsed_skills or []) for t in terms(s)}
    cv_years = resume.experience_years or years_in(cv_text)

    skills, matched = _skills_score(cv_terms, job)
    experience = _experience_score(cv_text, cv_years, job)
    location, boost = _location_score(job, eligibility or [], home_market)

    overall = skills * 0.55 + experience * 0.25 + location * 0.20

    if matched:
        reason = f"Your CV covers {', '.join(matched)}."
    else:
        reason = "No overlapping skills found between your CV and this listing."
    if cv_years is not None:
        reason += f" {cv_years} years against a {job.experience_level.value}-level role."
    if location <= 30:
        reason += " May not be open to applicants where you are."

    return (
        JobFitScore(
            job_index=0,
            overall_score=round(min(100.0, max(0.0, overall)), 1),
            skills_score=round(skills, 1),
            experience_score=round(experience, 1),
            location_score=round(location, 1),
            reason=reason,
        ),
        boost,
    )


def score_jobs(
    resume: Resume, jobs: list[Job], *, eligibility: list[str] | None = None, home_market: str | None = None
) -> list[tuple[Job, JobFitScore, bool]]:
    """The same shape matching.score_jobs returns, so persist_matches and
    every reader downstream cannot tell the two apart — except by the
    `scored_by` column, which is exactly where the difference belongs."""
    scored = [
        (job, *score_job(resume, job, eligibility=eligibility, home_market=home_market))
        for job in jobs
    ]
    scored.sort(key=lambda row: row[1].overall_score, reverse=True)
    return scored
