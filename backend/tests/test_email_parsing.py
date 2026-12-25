"""Reading alert emails without paying for it.

This was the last thing in the product costing money on a schedule: one
model call per alert email, every morning, whether or not anybody had signed
up. Scoring and CV parsing are behind payment now, so it was the entire
remaining recurring bill.

A model was also the wrong tool. These emails are generated from a template
— each listing is an anchor matching that board's job-URL shape, with the
title as its text — which is a parsing problem with a right answer. The
model was being paid daily to re-derive a fixed template, and still returned
nothing on messages this reads fine.
"""

from app.schemas.ai import ExtractedJobPosting
from app.services import email_parsing

LINKEDIN = """<html><body>
<a href="https://www.linkedin.com/comm/jobs/view/3912345678/?trk=eml-jobs&trackingId=aB9%3D">
  Senior Backend Engineer</a>
<div>Paystack · Lagos, Nigeria</div>
<a href="https://www.linkedin.com/comm/jobs/view/3912999111/?trk=eml-jobs&trackingId=zZ1">
  Growth Marketer</a>
<div>Flutterwave · Abuja, Nigeria · ₦600,000 - ₦900,000 a month</div>
<a href="https://www.linkedin.com/jobs/search/?keywords=backend">See all 42 jobs</a>
<a href="https://www.linkedin.com/comm/unsubscribe?x=1">Unsubscribe</a>
</body></html>"""


def test_every_listing_is_read_and_nothing_else_is():
    """The footer, the "see all jobs" button and the unsubscribe link all sit
    on the same domain. Matching the job-URL shape rather than the domain is
    what keeps them out."""
    postings = email_parsing.extract(LINKEDIN)

    assert [p.title for p in postings] == ["Senior Backend Engineer", "Growth Marketer"]


def test_the_company_and_location_come_off_the_line_under_the_link():
    posting = email_parsing.extract(LINKEDIN)[0]

    assert posting.company == "Paystack"
    assert posting.location == "Lagos, Nigeria"


def test_the_pay_is_kept_and_kept_out_of_the_location():
    """Otherwise "Abuja, Nigeria ₦600,000 a month" becomes the location and
    no salary filter ever matches the row."""
    posting = email_parsing.extract(LINKEDIN)[1]

    assert posting.salary == "₦600,000 - ₦900,000 a month"
    assert posting.location == "Abuja, Nigeria"


def test_tracking_is_stripped_so_the_same_job_is_not_stored_daily():
    """Alert links carry per-send parameters, and source_url is the dedupe
    key — so the same listing arrived under a new URL every morning and was
    inserted again each time."""
    monday = email_parsing.extract(
        '<a href="https://www.linkedin.com/comm/jobs/view/3912345678/?trk=eml-a&trackingId=AAA">X Role</a>'
    )[0]
    tuesday = email_parsing.extract(
        '<a href="https://www.linkedin.com/comm/jobs/view/3912345678/?trk=eml-b&trackingId=BBB">X Role</a>'
    )[0]

    assert monday.url == tuesday.url == "https://www.linkedin.com/jobs/view/3912345678"


def test_an_indeed_link_keeps_only_the_part_that_identifies_the_job():
    posting = email_parsing.extract(
        '<a href="https://ng.indeed.com/rc/clk?jk=9f8e7d6c5b4a&fccid=zz&vjs=3&from=ja">Data Analyst</a>'
    )[0]

    assert posting.url == "https://www.indeed.com/viewjob?jk=9f8e7d6c5b4a"


def test_a_redirect_wrapper_is_unwrapped_to_the_real_posting():
    posting = email_parsing.extract(
        '<a href="https://click.example.test/x?url=https%3A%2F%2Fwww.jobberman.com%2Flistings%2F'
        'backend-engineer-7ab3c9">Backend Engineer</a>'
    )[0]

    assert posting.url == "https://www.jobberman.com/listings/backend-engineer-7ab3c9"


def test_a_link_whose_text_is_an_image_falls_back_to_the_slug():
    """A worse title than the anchor text, and a far better one than
    dropping the listing."""
    posting = email_parsing.extract(
        '<a href="https://www.jobberman.com/listings/senior-product-designer-7ab3c9"><img src="x"></a>'
    )[0]

    assert posting.title == "Senior Product Designer"


def test_the_same_job_linked_twice_in_one_email_is_one_posting():
    """Boards link the title and a "Apply" button to the same posting."""
    postings = email_parsing.extract(
        '<a href="https://www.jobberman.com/listings/a-role-1">A Role</a>'
        '<a href="https://www.jobberman.com/listings/a-role-1">Apply now</a>'
    )

    assert len(postings) == 1


def test_an_email_with_nothing_in_it_returns_nothing_rather_than_guessing():
    assert email_parsing.extract("<html><body><p>Your weekly roundup.</p></body></html>") == []
    assert email_parsing.extract("") == []


def test_broken_markup_does_not_stop_the_read():
    """Bulk mail is full of unclosed tags; a parser error must not cost the
    whole message."""
    postings = email_parsing.extract(
        '<div><a href="https://www.jobberman.com/listings/a-role-1">A Role<div>Acme'
    )

    assert postings and postings[0].title == "A Role"


# ---------- the plain-text shape ----------

def test_a_plain_text_alert_is_read_line_by_line():
    postings = email_parsing.extract(
        "8 new jobs\n"
        "Growth Marketer at Shopify - Toronto, ON\n"
        "Head of Growth at Paystack, Lagos\n"
        "Unsubscribe\n"
    )

    assert [(p.title, p.company, p.location) for p in postings] == [
        ("Growth Marketer", "Shopify", "Toronto, ON"),
        ("Head of Growth", "Paystack", "Lagos"),
    ]


def test_a_legal_suffix_is_not_mistaken_for_a_city():
    posting = email_parsing.extract("Engineer at Acme, Inc.")[0]

    assert posting.company == "Acme, Inc."
    assert posting.location is None


# ---------- what the caller gets ----------

def test_the_result_is_the_same_shape_the_model_returned():
    """So nothing downstream can tell which path produced it — the ingest
    code should not have two kinds of posting to reason about."""
    posting = email_parsing.extract(LINKEDIN)[0]

    assert isinstance(posting, ExtractedJobPosting)


def test_the_model_is_not_called_for_an_email_that_parses(monkeypatch):
    from app.services import email_extraction

    def explode(*a, **k):
        raise AssertionError("paid for an email the parser could read")

    monkeypatch.setattr(email_extraction.ai_client, "complete_json", explode)
    postings = email_extraction.extract_jobs_from_email("", raw_body=LINKEDIN)

    assert len(postings) == 2


def test_an_unreadable_email_costs_nothing_unless_the_fallback_is_on(monkeypatch):
    from app.core.config import get_settings
    from app.services import email_extraction

    monkeypatch.setattr(get_settings(), "EMAIL_EXTRACTION_USE_AI", False)

    def explode(*a, **k):
        raise AssertionError("called the model with the fallback off")

    monkeypatch.setattr(email_extraction.ai_client, "complete_json", explode)

    assert email_extraction.extract_jobs_from_email("A roundup with no listings in it.") == []


# ---------- the half of the email the parser needs ----------

MULTIPART_ALERT = """\
From: LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>
To: alerts@huntops.site
Subject: 3 new jobs for "head of sales"
Content-Type: multipart/alternative; boundary="b1"

--b1
Content-Type: text/plain; charset="utf-8"

3 new jobs for "head of sales"
Head of Sales
Paystack
Lagos, Nigeria
View job
--b1
Content-Type: text/html; charset="utf-8"

<html><body>
<a href="https://www.linkedin.com/comm/jobs/view/4011223344/?trk=eml">Head of Sales</a>
<div>Paystack &middot; Lagos, Nigeria</div>
</body></html>
--b1--
"""


def test_the_html_part_is_kept_alongside_the_plain_one():
    """718 messages read and nothing extracted, on live mailboxes. `body`
    prefers text/plain — the right call when a model read it, same content
    for a fraction of the tokens — and exactly wrong for a parser that finds
    listings by their links, because the plain part has none."""
    from email import message_from_string

    from app.services.imap_client import extract_sender_and_body, html_part

    msg = message_from_string(MULTIPART_ALERT)
    _sender, body = extract_sender_and_body(msg)

    assert "<a href" not in body          # the plain part, as before
    assert "<a href" in html_part(msg)    # and the markup, kept


def test_an_alert_that_was_extracting_nothing_now_reads():
    from email import message_from_string

    from app.services.imap_client import html_part

    postings = email_parsing.extract(html_part(message_from_string(MULTIPART_ALERT)))

    assert len(postings) == 1
    assert postings[0].title == "Head of Sales"
    assert postings[0].company == "Paystack"
    assert postings[0].url == "https://www.linkedin.com/jobs/view/4011223344"


def test_a_plain_only_alert_still_falls_back_to_the_text():
    """Not every board sends HTML, and html_part returns "" for those — the
    caller has to keep using the plain body rather than nothing."""
    from email import message_from_string

    from app.services.imap_client import extract_sender_and_body, html_part

    msg = message_from_string(
        "From: LinkedIn <jobalerts-noreply@linkedin.com>\n"
        "Subject: jobs\n"
        'Content-Type: text/plain; charset="utf-8"\n\n'
        "Growth Marketer at Shopify - Toronto, ON\n"
    )
    _sender, body = extract_sender_and_body(msg)

    assert html_part(msg) == ""
    assert email_parsing.extract(html_part(msg) or body)[0].title == "Growth Marketer"


def test_the_mailbox_passes_the_markup_through(db_session):
    """End to end over the real sync path: the message carries both parts and
    the listing comes out."""
    from unittest.mock import patch

    from app.core.crypto import encrypt
    from app.models.alert_mailbox import AlertMailbox
    from app.models.job import Job
    from app.services import alert_mailboxes, imap_client

    box = AlertMailbox(
        email_address="alerts@huntops.test", label="NG", market="Nigeria",
        imap_host="imap.test", imap_username="alerts@huntops.test",
        imap_password_encrypted=encrypt("x"), imap_folder="INBOX",
    )
    db_session.add(box)
    db_session.commit()

    message = imap_client.FetchedMessage(
        uid=1,
        sender="LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
        body="Head of Sales\nPaystack\nLagos, Nigeria\n",
        html='<a href="https://www.linkedin.com/comm/jobs/view/4011223344/?trk=eml">'
             "Head of Sales</a><div>Paystack · Lagos, Nigeria</div>",
    )
    with patch.object(imap_client, "fetch_messages", return_value=([message], 1)):
        summary = alert_mailboxes.sync_mailbox(db_session, box)

    assert summary["extracted"] == 1
    assert summary["inserted"] == 1
    assert db_session.query(Job).filter(Job.title == "Head of Sales").count() == 1


# ---------- reading the mail that arrived while this was broken ----------

def test_a_backfill_walks_forward_through_history_in_batches(db_session):
    """718 messages sat in a live mailbox, read and producing nothing,
    because the parser was handed the half of each email without the links.
    Those messages are still in the inbox — so the largest piece of supply
    available is mail already received.

    The ordinary sync takes the NEWEST page and advances the cursor past
    everything, which would skip the history entirely. Oldest-first steps
    forward instead.
    """
    from unittest.mock import patch

    from app.core.crypto import encrypt
    from app.models.alert_mailbox import AlertMailbox
    from app.services import alert_mailboxes, imap_client
    from app.scripts.reread_mailboxes import reread

    box = AlertMailbox(
        email_address="alerts@backfill.test", label="NG", market="Nigeria",
        imap_host="imap.test", imap_username="alerts@backfill.test",
        imap_password_encrypted=encrypt("x"), imap_folder="INBOX",
        last_seen_uid=900, uid_validity=1,
    )
    db_session.add(box)
    db_session.commit()

    history = [
        imap_client.FetchedMessage(
            uid=uid,
            sender="LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
            body="plain text with no links",
            html=f'<a href="https://www.linkedin.com/comm/jobs/view/{4000 + uid}/?trk=e">'
                 f"Role {uid}</a><div>Paystack · Lagos, Nigeria</div>",
        )
        for uid in range(1, 4)
    ]
    served: list[int] = []

    def fake_fetch(creds, *, since_uid, uid_validity, lookback_days, oldest_first=False):
        # Only what the cursor has not reached, oldest first — the real
        # client's behaviour, which is what makes the walk terminate.
        assert oldest_first is True
        batch = [m for m in history if m.uid > (since_uid or 0)][:2]
        served.extend(m.uid for m in batch)
        return batch, 1

    with patch.object(imap_client, "fetch_messages", side_effect=fake_fetch):
        with patch.object(alert_mailboxes.imap_client, "fetch_messages", side_effect=fake_fetch):
            totals = reread(address="alerts@backfill.test")

    # Every message reached, none twice, and the cursor rewound past 900.
    assert served == [1, 2, 3]
    assert totals["added"] == 3


def test_a_dry_run_rewinds_nothing(db_session):
    from app.core.crypto import encrypt
    from app.models.alert_mailbox import AlertMailbox
    from app.scripts.reread_mailboxes import reread

    box = AlertMailbox(
        email_address="alerts@untouched.test", label="NG", market="Nigeria",
        imap_host="imap.test", imap_username="alerts@untouched.test",
        imap_password_encrypted=encrypt("x"), imap_folder="INBOX", last_seen_uid=900,
    )
    db_session.add(box)
    db_session.commit()

    reread(address="alerts@untouched.test", dry_run=True)
    db_session.refresh(box)

    assert box.last_seen_uid == 900


# ---------- the same listing in two emails ----------

def _box(db, address="dupes@example.test"):
    from app.core.crypto import encrypt
    from app.models.alert_mailbox import AlertMailbox

    box = AlertMailbox(
        email_address=address, label="NG", market="Nigeria",
        imap_host="imap.test", imap_username=address,
        imap_password_encrypted=encrypt("x"), imap_folder="INBOX",
    )
    db.add(box)
    db.commit()
    return box


def _alert(uid, job_id):
    from app.services import imap_client

    return imap_client.FetchedMessage(
        uid=uid,
        sender="LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
        body="plain",
        html=f'<a href="https://www.linkedin.com/comm/jobs/view/{job_id}/?trk=eml-{uid}">'
             f"Head of Sales</a><div>Paystack · Lagos, Nigeria</div>",
    )


def test_the_same_job_in_two_emails_is_stored_once(db_session):
    """The session is autoflush=False, so a pending add is invisible to the
    duplicate check: both emails passed it, both were added, and the commit
    died on the unique index. A daily sync handles a few new messages and
    never hit it. A backfill reads two hundred digests at a time, where the
    same listing appears constantly — which is exactly where it did."""
    from unittest.mock import patch

    from app.models.job import Job
    from app.services import alert_mailboxes, imap_client

    box = _box(db_session)
    # Same posting, two different mornings, different tracking on each.
    batch = [_alert(1, 5550001), _alert(2, 5550001), _alert(3, 5550002)]

    with patch.object(imap_client, "fetch_messages", return_value=(batch, 1)):
        result = alert_mailboxes.sync_mailbox(db_session, box)

    assert result["status"] == "success", result.get("error")
    assert result["inserted"] == 2
    assert db_session.query(Job).filter(Job.source.like("email-%")).count() == 2


def test_a_batch_that_cannot_be_written_is_recorded_not_fatal(db_session):
    """This commit sat outside the error handling, so one bad batch killed
    the caller. A backfill walking months of mail cannot be stopped by a
    single collision."""
    from unittest.mock import patch

    from app.models.email_sync_run import EmailSyncRun
    from app.services import alert_mailboxes, imap_client

    box = _box(db_session, address="failing@example.test")
    calls = {"n": 0}
    real_commit = db_session.commit

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("unique constraint")
        return real_commit()

    with patch.object(imap_client, "fetch_messages", return_value=([_alert(7, 5550003)], 1)):
        with patch.object(db_session, "commit", side_effect=flaky):
            result = alert_mailboxes.sync_mailbox(db_session, box)

    assert result["status"] == "error"
    assert result["inserted"] == 0
    # Recorded rather than lost, and the cursor moved so the next pass does
    # not read the same batch again.
    assert db_session.query(EmailSyncRun).filter(EmailSyncRun.mailbox_id == box.id).count() == 1
    assert box.last_seen_uid == 7
