from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from bw_photography.config import Config, load_config
from bw_photography.leads import due_for_followup, from_booking_csv, merge, parse_form_email
from bw_photography.scheduling import free_slots, hours_for, parse_graph_dt
from bw_photography.social import due_posts, full_caption, validate
from bw_photography.store import Lead
from bw_photography import templates

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("America/New_York")


@pytest.fixture
def cfg():
    return load_config(ROOT / "config.example.yaml")


def test_parse_squarespace_style_form():
    body = """Form Submission - Contact

Name: Jane Doe
Email: Jane.Doe@Example.com
Phone: (555) 123-4567
Session Type: Family
Preferred Date: Dec 14
Message: Hi! We'd love family photos
in the park if possible.

(Sent via BW Photography)"""
    got = parse_form_email(body)
    assert got["name"] == "Jane Doe"
    assert got["email"] == "jane.doe@example.com"
    assert got["session_type"] == "Family"
    assert got["event_date"] == "Dec 14"
    assert "in the park" in got["message"]


def test_parse_first_last_name():
    got = parse_form_email("First Name: Sam\nLast Name: Lee\nEmail: sam@x.co")
    assert got["name"] == "Sam Lee"


def test_merge_dedupes_by_email_and_source():
    existing = [Lead(name="Jane", email="jane@x.com", source="Website", source_id="email:1", item_id="10")]
    incoming = [
        Lead(name="Jane", email="jane@x.com", phone="555", source="Booking Platform", source_id="booking:9"),
        Lead(name="Max", email="max@x.com", source="Website", source_id="email:2"),
        Lead(name="Max", email="max@x.com", source="Website", source_id="email:3"),
    ]
    new, updates = merge(existing, incoming)
    assert [l.name for l in new] == ["Max"]
    assert updates[0].phone == "555"


def test_merge_replaces_dm_messages():
    existing = [Lead(name="A", source="Instagram DM", source_id="meta:1", message="hi", item_id="1")]
    new, updates = merge(existing, [Lead(name="A", source="Instagram DM", source_id="meta:1", message="hi\nprices?")])
    assert not new and updates[0].message == "hi\nprices?"


def test_followup_selection():
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    leads = [
        Lead(name="due", email="a@x", source="W", source_id="1", status="Contacted", last_contacted=now - timedelta(days=4)),
        Lead(name="recent", email="b@x", source="W", source_id="2", status="Contacted", last_contacted=now - timedelta(days=1)),
        Lead(name="booked", email="c@x", source="W", source_id="3", status="Booked", last_contacted=now - timedelta(days=9)),
        Lead(name="maxed", email="d@x", source="W", source_id="4", status="Followed Up", followups=2, last_contacted=now - timedelta(days=9)),
    ]
    assert [l.name for l in due_for_followup(leads, now, 3, 2)] == ["due"]


def test_booking_csv(tmp_path):
    p = tmp_path / "export.csv"
    p.write_text("Id,Name,Email,Project Type\n7,Ann Smith,ANN@x.com,Wedding\n8,,,\n")
    got = from_booking_csv(p, {})
    assert len(got) == 1 and got[0].email == "ann@x.com" and got[0].source_id == "booking:7"


def test_free_slots_respects_busy_and_buffer():
    day = datetime(2026, 12, 7, 9, tzinfo=TZ)
    busy = [(day.replace(hour=11), day.replace(hour=12))]
    slots = free_slots(busy, day, day.replace(hour=14), timedelta(minutes=60), timedelta(minutes=30))
    hours = [s.strftime("%H:%M") for s in slots]
    assert hours == ["09:00", "09:30", "12:30", "13:00"]


def test_hours_for(cfg):
    assert hours_for(cfg, date(2026, 12, 6)) is None  # Sunday closed
    start, end = hours_for(cfg, date(2026, 12, 7))
    assert start.hour == 9 and end.hour == 18


def test_parse_graph_dt():
    assert parse_graph_dt("2026-12-04T15:00:00.0000000") == datetime(2026, 12, 4, 15, tzinfo=timezone.utc)


def test_social_queue(cfg):
    posts = [
        {"id": "a", "publish_at": "2026-12-01T10:00", "platforms": ["instagram", "facebook"],
         "image_url": "https://x/img.jpg", "caption": "Hello", "hashtags": ["one", "#two"]},
        {"id": "b", "publish_at": "2027-01-01T10:00", "platforms": ["facebook"], "caption": "Later"},
    ]
    assert validate(posts, cfg) == []
    assert full_caption(posts[0]).endswith("#one #two")
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    state = {"published": {"a": {"facebook": {"id": "1"}}}}
    assert [(p["id"], pl) for p, pl in due_posts(posts, state, now, cfg)] == [("a", "instagram")]


def test_social_validation_catches_problems(cfg):
    problems = validate([{"id": "x", "publish_at": "soon", "platforms": ["tiktok"]}], cfg)
    assert len(problems) >= 2


def test_all_templates_render(cfg):
    for name in templates.available(cfg.templates_dir):
        subject, body = templates.render(cfg.templates_dir, name, {**cfg.template_vars(), "first_name": "Jo"})
        assert subject and body


def test_parse_label_then_value_lines():
    # How an HTML notification (like Pixieset's) reads once converted to text.
    body = """You have a new inquiry!

First Name

Jane

Last Name
Doe

Email
jane@example.com

Phone
555-0100

Event Type
Newborn

Event Date
January 9, 2027

Message
Hi! Our baby is due Jan 2.
We'd love an in-home session.

View inquiry
Pixieset Studio Manager"""
    got = parse_form_email(body)
    assert got["name"] == "Jane Doe"
    assert got["email"] == "jane@example.com"
    assert got["phone"] == "555-0100"
    assert got["session_type"] == "Newborn"
    assert got["event_date"] == "January 9, 2027"
    assert got["message"] == "Hi! Our baby is due Jan 2.\nWe'd love an in-home session."


def test_unknown_questions_dont_break_parsing():
    got = parse_form_email("Name: Al\nHow did you hear about us: Instagram\nEmail: al@x.com")
    assert got["name"] == "Al" and got["email"] == "al@x.com"


def test_parse_pixieset_inquiry_layout():
    # Same layout as a real Pixieset "New inquiry form submission!" email, fake details.
    body = """Name:
Alex Rivera

Email address:
alex.rivera@example.com

Phone Number:
5550101234

Session Type:
Wedding

Date (if applicable):
6/12/2027

Comments:


Submitted via your website BW Photography"""
    got = parse_form_email(body)
    assert got == {"name": "Alex Rivera", "email": "alex.rivera@example.com", "phone": "5550101234",
                   "session_type": "Wedding", "event_date": "6/12/2027"}


def test_lead_roundtrips_through_outlook_contact():
    from bw_photography.store import Lead as L
    lead = L(name="Alex Rivera", email="alex@example.com", phone="555", source="Pixieset",
             source_id="email:abc", status="Contacted", session_type="Wedding", event_date="6/12/2027",
             message="Hi there", followups=1, notes="Loves golden hour",
             last_contacted=datetime(2026, 12, 1, tzinfo=timezone.utc))
    contact = lead.to_contact()
    assert contact["categories"] == ["Lead: Contacted"]
    assert "Wedding" in contact["personalNotes"]
    contact["id"] = "C1"
    back = L.from_contact(contact)
    for attr in ("name", "email", "phone", "source", "source_id", "status", "session_type",
                 "event_date", "message", "followups", "notes", "last_contacted"):
        assert getattr(back, attr) == getattr(lead, attr), attr
    assert back.item_id == "C1"


def test_status_changed_by_hand_in_outlook_wins():
    from bw_photography.store import Lead as L
    contact = L(name="A", source="Website", source_id="x", status="Contacted").to_contact()
    contact["categories"] = ["Lead: Booked", "VIP"]
    back = L.from_contact(contact)
    assert back.status == "Booked" and back.other_categories == ["VIP"]
    assert L.from_contact({**back.to_contact(), "id": "1"}).other_categories == ["VIP"]


def test_contact_added_by_hand_becomes_manual_lead():
    from bw_photography.store import Lead as L
    back = L.from_contact({"id": "9", "displayName": "Pat", "emailAddresses": [{"address": "PAT@x.com"}],
                           "personalNotes": "met at expo"})
    assert (back.source, back.status, back.email, back.notes) == ("Manual", "New", "pat@x.com", "met at expo")


class FakeGraph:
    """In-memory stand-in for the mailbox: contact folders, contacts, inbox, sent mail."""

    def __init__(self, inbox):
        self.inbox, self.contacts, self.sent, self.folders, self.patched = inbox, {}, [], [], {}

    def get_all(self, path, params=None, headers=None):
        if path == "/me/contactFolders":
            return self.folders
        if path.startswith("/me/contactFolders/"):
            return list(self.contacts.values())
        if path == "/me/mailFolders/inbox/messages":
            return self.inbox
        if path == "/me/outlook/masterCategories":
            return []
        raise AssertionError(path)

    def post(self, path, body=None, **kw):
        if path == "/me/contactFolders":
            self.folders.append({"id": "F1", "displayName": body["displayName"]})
            return {"id": "F1"}
        if path.endswith("/contacts"):
            cid = f"C{len(self.contacts) + 1}"
            self.contacts[cid] = {**body, "id": cid}
            return {"id": cid}
        return {}

    def patch(self, path, body, **kw):
        self.patched[path] = body
        if path.startswith("/me/contacts/"):
            cid = path.rsplit("/", 1)[1]
            self.contacts[cid] = {**self.contacts[cid], **body}

    def send_mail(self, to, subject, body, cc=None):
        self.sent.append((to, subject))


def test_sync_pixieset_email_end_to_end(cfg):
    from bw_photography import leads as leads_mod
    from bw_photography.store import LeadStore as LS
    cfg.pixieset_senders = ["notifications@pixiesetmail.com"]
    cfg.auto_reply_pixieset = True
    msg = {"id": "M1", "categories": [], "subject": "New inquiry form submission!",
           "from": {"emailAddress": {"address": "notifications@pixiesetmail.com"}},
           "body": {"content": "Name:\nAlex Rivera\n\nEmail address:\nalex@example.com\n\n"
                               "Session Type:\nWedding\n\nComments:\n\n\nSubmitted via your website"}}
    g = FakeGraph([msg])
    LS(g, "Leads").ensure()
    leads_mod.sync(g, cfg, meta=None, auto_reply=True)
    (contact,) = g.contacts.values()
    assert contact["displayName"] == "Alex Rivera"
    assert contact["categories"] == ["Lead: Contacted"]
    assert g.sent and g.sent[0][0] == ["alex@example.com"]
    assert g.patched["/me/messages/M1"] == {"categories": ["BW Lead Captured"]}

    # Second run: email is tagged now, so nothing new and no second reply.
    msg["categories"] = ["BW Lead Captured"]
    leads_mod.sync(g, cfg, meta=None, auto_reply=True)
    assert len(g.contacts) == 1 and len(g.sent) == 1
