import enum


class UserRole(str, enum.Enum):
    job_seeker = "job_seeker"
    employer = "employer"
    admin = "admin"


class SubscriptionTier(str, enum.Enum):
    free = "free"
    pro = "pro"
    elite = "elite"


class JobStatus(str, enum.Enum):
    pending = "pending"
    active = "active"
    rejected = "rejected"
    closed = "closed"


class JobType(str, enum.Enum):
    full_time = "full_time"
    part_time = "part_time"
    contract = "contract"
    internship = "internship"


class ExperienceLevel(str, enum.Enum):
    entry = "entry"
    mid = "mid"
    senior = "senior"
    lead = "lead"
    executive = "executive"


class JobLane(str, enum.Enum):
    """Broad functional category, inferred from title/description at ingest time.

    Job Engine's original taxonomy (GTM/RevOps/Automation/WordPress/BDM/
    Leadership/Operations/Marketing) was tuned for one RevOps/GTM persona and
    dropped anything that didn't match. A general marketplace can't drop most
    of its supply, so this is broadened with engineering/product/design/etc.
    and unmatched jobs fall through to `other` instead of being discarded.
    """

    engineering = "engineering"
    product = "product"
    design = "design"
    gtm = "gtm"
    revops = "revops"
    marketing = "marketing"
    sales = "sales"
    automation = "automation"
    operations = "operations"
    leadership = "leadership"
    customer_success = "customer_success"
    finance = "finance"
    hr = "hr"
    other = "other"


class ApplicationStatus(str, enum.Enum):
    pending = "pending"
    reviewed = "reviewed"
    interviewing = "interviewing"
    offered = "offered"
    rejected = "rejected"
    withdrawn = "withdrawn"


class ConciergeStatus(str, enum.Enum):
    """How far JobQuick AI has got with submitting this one on the user's behalf.

    Deliberately separate from ApplicationStatus, which is what the *employer*
    has done. The two move independently: an application can be submitted by
    us and still be pending with them, and collapsing both into one field
    would make "pending" mean two different things to two different readers.
    """

    queued = "queued"        # the user asked; nobody has submitted it yet
    submitted = "submitted"  # filed on the external site
    blocked = "blocked"      # could not be filed — listing gone, account wall, etc.


class InterviewStatus(str, enum.Enum):
    in_progress = "in_progress"
    completed = "completed"


class OutreachStatus(str, enum.Enum):
    sent = "sent"
    draft_no_contact = "draft_no_contact"  # drafted, but no recruiter email was found to send to
    failed = "failed"


class FilingChannel(str, enum.Enum):
    """How a concierge application was actually submitted.

    Recorded so the question "is this worth automating" has an answer drawn
    from the real queue instead of a guess. The channels differ enormously in
    how automatable they are: an email application is a message we could send
    ourselves, a public ATS form is a form we could post, and a portal or
    LinkedIn login is neither — those sites forbid automated access, so no
    amount of engineering makes them safe to script.

    Until a few hundred of these are recorded, any decision about building an
    agent is a decision about a distribution nobody has measured.
    """

    email = "email"            # sent the CV to an address in the listing
    ats_form = "ats_form"      # a public form: Greenhouse, Lever, Workable
    portal_login = "portal_login"  # had to sign in to the employer's own site
    job_board = "job_board"    # applied through Indeed, Jobberman, LinkedIn
    direct_outreach = "direct_outreach"  # messaged someone at the company
    other = "other"
