"""Loading a batch of listings from a spreadsheet.

Nineteen Nigerian jobs against nine thousand from the global boards is not a
filtering problem, and no filter fixes it. The mailboxes are a trickle by
construction — one model call per email, a few listings in each, arriving on
the boards' schedule. This is how a market gets stocked today.
"""

import io
import uuid

import pytest

from app.models.enums import ExperienceLevel, JobStatus, JobType, UserRole
from app.models.job import Job
from app.models.user import User
from app.services import job_import
from tests.conftest import register_user

CSV = (
    "Job Title,Company,Link,Location,Salary\n"
    "Backend Engineer,Paystack,https://jobberman.test/1,\"Lagos, Nigeria\",\"₦600000 - ₦900000 a month\"\n"
    "Sales Lead,Flutterwave,https://jobberman.test/2,\"Abuja, Nigeria\",\n"
)


def _admin_headers(client):
    from app.db.base import SessionLocal

    data = register_user(client, email=f"admin-{uuid.uuid4()}@example.com")
    session = SessionLocal()
    try:
        session.get(User, uuid.UUID(data["user"]["id"])).role = UserRole.admin
        session.commit()
    finally:
        session.close()
    token = client.post("/api/auth/login",
                        json={"email": data["user"]["email"], "password": "StrongPass1"}).json()
    return {"Authorization": f"Bearer {token['access_token']}"}


# ---------- reading the file ----------

def test_a_spreadsheet_header_does_not_have_to_be_exact():
    """"Job Title" and "Link" are what an export actually produces. Refusing
    them sends somebody back to reformat a file that was readable."""
    rows = job_import.parse_csv(CSV.encode())

    assert len(rows) == 2
    assert rows[0]["title"] == "Backend Engineer"
    assert rows[0]["url"] == "https://jobberman.test/1"
    assert rows[0]["company"] == "Paystack"


def test_a_file_missing_a_required_column_says_which():
    with pytest.raises(job_import.ImportError_) as e:
        job_import.parse_csv(b"Company,Location\nPaystack,Lagos\n")

    assert "title" in str(e.value) and "url" in str(e.value)


def test_a_file_with_no_header_is_refused():
    with pytest.raises(job_import.ImportError_):
        job_import.parse_csv(b"")


def test_a_spreadsheet_saved_by_excel_still_reads():
    """Excel writes a byte-order mark, which turns the first column name
    into something that matches nothing."""
    rows = job_import.parse_csv(b"\xef\xbb\xbftitle,url\nBackend Engineer,https://x.test/1\n")

    assert rows[0]["title"] == "Backend Engineer"


# ---------- what lands in the pool ----------

def test_imported_jobs_get_the_same_treatment_as_every_other_source(db_session):
    """Not a second kind of job with its own rules: the same salary parsing,
    lane inference and geography the eligibility filter reads."""
    summary = job_import.import_rows(db_session, job_import.parse_csv(CSV.encode()),
                                     default_market="Nigeria")

    assert summary["created"] == 2
    job = db_session.query(Job).filter(Job.title == "Backend Engineer").one()
    assert job.source == "import"
    assert job.status == JobStatus.active
    assert job.market == "Nigeria"
    # Parsed, annualised and in the right currency — so a salary filter works
    # on these the day they land.
    assert job.salary_currency == "NGN"
    assert job.salary_annual_min == 7_200_000
    # Geography derived, so a Nigerian user's eligibility filter admits it.
    assert job.restricted_to == "Nigeria"


def test_the_same_listing_twice_is_inserted_once(db_session):
    rows = job_import.parse_csv(CSV.encode())
    job_import.import_rows(db_session, rows)
    summary = job_import.import_rows(db_session, rows)

    assert summary["created"] == 0
    assert summary["duplicates"] == 2


def test_a_duplicate_inside_one_file_is_caught_too(db_session):
    raw = b"title,url\nA,https://x.test/1\nB,https://x.test/1\n"
    summary = job_import.import_rows(db_session, job_import.parse_csv(raw))

    assert summary["created"] == 1
    assert summary["duplicates"] == 1


def test_a_bad_row_is_reported_with_its_line_number(db_session):
    """Not dropped. "Imported 340 of 500" with no detail leaves somebody
    diffing two spreadsheets by hand."""
    raw = b"title,url\nGood Role,https://x.test/1\n,https://x.test/2\nNo URL,\nBad URL,not-a-url\n"
    summary = job_import.import_rows(db_session, job_import.parse_csv(raw))

    assert summary["created"] == 1
    assert summary["rejected"] == 3
    assert {r["row"] for r in summary["rejected_rows"]} == {3, 4, 5}
    assert any("not a URL" in r["reason"] for r in summary["rejected_rows"])


def test_an_imported_listing_is_locked_like_any_other_external_one(db_session):
    """It has a real URL somebody could use to apply around us, so it is
    behind the same unlock as every other external listing."""
    from app.services import visibility

    job_import.import_rows(db_session, job_import.parse_csv(CSV.encode()))
    job = db_session.query(Job).filter(Job.title == "Backend Engineer").one()
    seeker = User(email=f"{uuid.uuid4()}@example.com", password_hash="x",
                  full_name="Amara Obi", role=UserRole.job_seeker)

    assert visibility.is_locked(job, seeker, set()) is True


# ---------- through the API ----------

def test_an_admin_can_upload_a_file(client):
    headers = _admin_headers(client)

    resp = client.post(
        "/api/admin/jobs/import", headers=headers,
        files={"file": ("jobs.csv", io.BytesIO(CSV.encode()), "text/csv")},
        data={"market": "Nigeria"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 2


def test_an_unusable_file_is_a_bad_request_not_a_crash(client):
    headers = _admin_headers(client)

    resp = client.post(
        "/api/admin/jobs/import", headers=headers,
        files={"file": ("jobs.csv", io.BytesIO(b"nope,nothing\n1,2\n"), "text/csv")},
    )

    assert resp.status_code == 400
    assert "title" in resp.json()["detail"]


# ---------- the same import, without a browser ----------

def test_a_csv_on_disk_can_be_imported_from_the_command_line(db_session, tmp_path, capsys):
    """A second route to the same place. The admin form sent its request
    without the file attached and answered "file: Field required", and there
    was nothing to fall back on — so a frontend bug stopped the only way to
    get listings in."""
    from app.scripts.import_jobs import main

    path = tmp_path / "jobs.csv"
    path.write_text(CSV, encoding="utf-8")

    import sys
    argv = sys.argv
    sys.argv = ["import_jobs", str(path), "--market", "Nigeria"]
    try:
        assert main() == 0
    finally:
        sys.argv = argv

    assert "2 added" in capsys.readouterr().out
    assert db_session.query(Job).filter(Job.source == "import").count() == 2


def test_a_dry_run_from_the_command_line_writes_nothing(db_session, tmp_path, capsys):
    import sys

    from app.scripts.import_jobs import main

    path = tmp_path / "jobs.csv"
    path.write_text(CSV, encoding="utf-8")

    argv = sys.argv
    sys.argv = ["import_jobs", str(path), "--dry-run"]
    try:
        assert main() == 0
    finally:
        sys.argv = argv

    assert "Nothing was written" in capsys.readouterr().out
    assert db_session.query(Job).filter(Job.source == "import").count() == 0


# ---------- is what the advert points at actually here ----------

def _run_check(path):
    import sys

    from app.scripts import import_jobs

    argv = sys.argv
    sys.argv = ["import_jobs", str(path), "--check"]
    try:
        return import_jobs.main()
    finally:
        sys.argv = argv


def test_the_check_names_the_listings_that_are_missing(db_session, tmp_path, capsys):
    """An advert points at a slug. If the listing was never imported, the
    person who clicks is told the role has closed — a lie, and an expensive
    one when the click was paid for."""
    csv_file = tmp_path / "jobs.csv"
    csv_file.write_text(
        "title,company,url,location,slug,remote\n"
        "Here Already,Acme,https://acme.test/1,Remote,here-already,yes\n"
        "Never Imported,Beta,https://beta.test/2,Remote,never-imported,yes\n"
    )
    import sys

    from app.scripts import import_jobs

    argv = sys.argv
    sys.argv = ["import_jobs", str(csv_file)]
    try:
        import_jobs.main()
    finally:
        sys.argv = argv

    # Now one of them disappears, as if the import had been half-run.
    from app.models.job import Job

    db_session.query(Job).filter(Job.slug == "never-imported").delete()
    db_session.commit()

    exit_code = _run_check(csv_file)

    out = capsys.readouterr().out
    assert "MISSING  never-imported" in out
    assert "here     here-already" in out
    assert "would show as closed" in out
    assert exit_code == 1, "a missing listing has to fail, so a script can act on it"


def test_the_check_is_quiet_when_everything_is_there(db_session, tmp_path, capsys):
    csv_file = tmp_path / "jobs.csv"
    csv_file.write_text(
        "title,company,url,location,slug,remote\n"
        "All Good,Acme,https://acme.test/9,Remote,all-good,yes\n"
    )
    import sys

    from app.scripts import import_jobs

    argv = sys.argv
    sys.argv = ["import_jobs", str(csv_file)]
    try:
        import_jobs.main()
    finally:
        sys.argv = argv
    capsys.readouterr()

    assert _run_check(csv_file) == 0
    assert "Every advertised listing is here" in capsys.readouterr().out


def test_a_bare_name_finds_the_file_that_ships_with_the_application(db_session, capsys):
    """The container holds no copy of the repository, so a path that works
    on the host is simply absent inside it. Every attempt at this import
    ended in a traceback about a file the person could see in front of
    them."""
    import sys

    from app.scripts import import_jobs

    argv = sys.argv
    sys.argv = ["import_jobs", "landing-jobs.csv", "--check"]
    try:
        import_jobs.main()  # must not raise FileNotFoundError
    finally:
        sys.argv = argv

    out = capsys.readouterr().out
    assert "listing(s) are here" in out, out
