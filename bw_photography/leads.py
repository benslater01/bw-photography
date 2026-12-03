"""Leads manager: pulls inquiries from the website form inbox, Facebook/Instagram DMs and
booking platform exports into one Microsoft List, then handles replies and follow-ups."""
from __future__ import annotations

import csv
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Config
from .email_manager import TEXT_BODY, send_template
from .graph import GraphClient
from .meta import MetaClient
from .store import STATUSES, Lead, LeadStore

CAPTURED_CATEGORY = "BW Lead Captured"

# Label -> lead field. Matched case-insensitively at the start of a line, e.g. "Name: Jane Doe".
FORM_LABELS = {
    "name": "name", "full name": "name", "your name": "name", "first name": "first_name",
    "last name": "last_name",
    "email": "email", "email address": "email", "your email": "email",
    "phone": "phone", "phone number": "phone",
    "session type": "session_type", "service": "session_type", "type of session": "session_type",
    "what are you interested in": "session_type",
    "date": "event_date", "event date": "event_date", "wedding date": "event_date",
    "preferred date": "event_date",
    "message": "message", "comments": "message", "tell me more": "message",
    "how can i help": "message", "details": "message",
}
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def parse_form_email(text: str) -> dict[str, str]:
    """Parse 'Label: value' lines from a website form notification. Continuation lines
    after a label (until the next label) are appended to that field."""
    result: dict[str, str] = {}
    current = None
    label_re = re.compile(r"^\s*\**\s*([A-Za-z ?']{2,40}?)\s*\**\s*[:\-]\s*(.*)$")
    for line in text.splitlines():
        m = label_re.match(line)
        key = FORM_LABELS.get(m.group(1).strip().lower().rstrip("?")) if m else None
        if key:
            current = key
            value = m.group(2).strip()
            result[key] = (result.get(key, "") + " " + value).strip() if value else result.get(key, "")
        elif current == "message" and line.strip():
            result["message"] = (result.get("message", "") + "\n" + line.strip()).strip()
        elif not line.strip():
            current = current if current == "message" else None
    if "name" not in result and ("first_name" in result or "last_name" in result):
        result["name"] = f"{result.pop('first_name', '')} {result.pop('last_name', '')}".strip()
    if "email" in result:
        found = EMAIL_RE.search(result["email"])
        result["email"] = found.group(0).lower() if found else ""
    return result


# ---------------------------------------------------------------- sources
def from_form_emails(graph: GraphClient, cfg: Config) -> list[tuple[Lead, str]]:
    """Returns (lead, message_id) pairs for form notifications not yet captured."""
    if not cfg.form_senders:
        return []
    since = (datetime.now(timezone.utc) - timedelta(days=cfg.form_lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    messages = graph.get_all(f"/users/{cfg.mailbox}/mailFolders/inbox/messages", params={
        "$filter": f"receivedDateTime ge {since}",
        "$select": "id,subject,from,body,receivedDateTime,categories",
        "$top": "100",
    }, headers=TEXT_BODY)
    found = []
    for m in messages:
        sender = (m.get("from", {}).get("emailAddress", {}).get("address") or "").lower()
        if sender not in cfg.form_senders or CAPTURED_CATEGORY in (m.get("categories") or []):
            continue
        fields = parse_form_email(m.get("body", {}).get("content", ""))
        if not fields.get("email") and not fields.get("name"):
            print(f"  ! Could not parse form email '{m.get('subject')}'. Check the labels in leads.py FORM_LABELS.")
            continue
        found.append((Lead(
            name=fields.get("name", ""), email=fields.get("email", ""), phone=fields.get("phone", ""),
            session_type=fields.get("session_type", ""), event_date=fields.get("event_date", ""),
            message=fields.get("message", ""), source="Website", source_id=f"email:{m['id']}",
        ), m["id"]))
    return found


def from_social_dms(meta: MetaClient) -> list[Lead]:
    leads = []
    for platform, source in (("instagram", "Instagram DM"), ("messenger", "Facebook DM")):
        try:
            convos = meta.conversations(platform)
        except Exception as e:  # one platform failing shouldn't stop the other
            print(f"  ! Could not read {source}s: {e}")
            continue
        for c in convos:
            people = c.get("participants", {}).get("data", [])
            them = next((p for p in people if str(p.get("id")) not in (meta.page_id, meta.ig_user_id)), None)
            if not them:
                continue
            msgs = [m for m in c.get("messages", {}).get("data", [])
                    if str(m.get("from", {}).get("id")) == str(them.get("id"))]
            text = "\n".join(m.get("message", "") for m in reversed(msgs) if m.get("message"))
            email = EMAIL_RE.search(text)
            leads.append(Lead(
                name=them.get("name") or them.get("username") or "", email=email.group(0).lower() if email else "",
                source=source, source_id=f"meta:{c['id']}", message=text,
                notes=f"@{them['username']}" if them.get("username") else "",
            ))
    return leads


def from_booking_csv(path: Path, columns: dict[str, str]) -> list[Lead]:
    """columns maps lead fields (name, email, phone, session_type, event_date, message, id)
    to the column headers in your booking platform's export."""
    defaults = {"name": "Name", "email": "Email", "phone": "Phone", "session_type": "Project Type",
                "event_date": "Event Date", "message": "Notes", "id": "Id"}
    cols = {**defaults, **(columns or {})}
    leads = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            get = lambda k: (row.get(cols[k]) or "").strip()  # noqa: E731
            email = get("email").lower()
            if not (email or get("name")):
                continue
            leads.append(Lead(
                name=get("name"), email=email, phone=get("phone"), session_type=get("session_type"),
                event_date=get("event_date"), message=get("message"), source="Booking Platform",
                source_id=f"booking:{get('id') or email}",
            ))
    return leads


# ---------------------------------------------------------------- pipeline
def merge(existing: list[Lead], incoming: list[Lead]) -> tuple[list[Lead], list[Lead]]:
    """Split incoming leads into (new, updates). A lead matches on SourceId, or on email."""
    by_source = {l.source_id: l for l in existing if l.source_id}
    by_email = {l.email: l for l in existing if l.email}
    new, updates = [], []
    for lead in incoming:
        match = by_source.get(lead.source_id) or (by_email.get(lead.email) if lead.email else None)
        if not match:
            new.append(lead)
            by_source[lead.source_id] = lead
            if lead.email:
                by_email[lead.email] = lead
            continue
        changed = False
        if match.source_id == lead.source_id:
            # Same conversation seen again (DMs): keep the latest messages rather than appending.
            if lead.message and lead.message != match.message:
                match.message = lead.message
                changed = True
            lead.message = ""
        for attr in ("email", "phone", "session_type", "event_date"):
            if getattr(lead, attr) and not getattr(match, attr):
                setattr(match, attr, getattr(lead, attr))
                changed = True
        if lead.message and lead.message not in match.message:
            match.message = (match.message + "\n---\n" + lead.message).strip()
            changed = True
        if changed and match.item_id and match not in updates:
            updates.append(match)
    return new, updates


def first_name(name: str) -> str:
    return (name or "there").split()[0]


def sync(graph: GraphClient, cfg: Config, meta: MetaClient | None, auto_reply: bool) -> None:
    store = LeadStore(graph, cfg.site_id, cfg.leads_list_name)
    existing = store.all()

    form = from_form_emails(graph, cfg)
    message_ids = {lead.source_id: mid for lead, mid in form}
    incoming = [lead for lead, _ in form]
    if meta:
        incoming += from_social_dms(meta)

    new, updates = merge(existing, incoming)
    now = datetime.now(timezone.utc)
    for lead in new:
        store.add(lead)  # record first, so a failed send never causes a duplicate reply later
        if auto_reply and lead.email:
            send_template(graph, cfg, "inquiry_reply", lead.email, {
                "first_name": first_name(lead.name), "session_type": lead.session_type or "session"})
            lead.status, lead.last_contacted = "Contacted", now
            if lead.item_id:
                store.update(lead)
        print(f"  + {lead.source}: {lead.name or lead.email} ({lead.status})")
    for lead in updates:
        store.update(lead)
        print(f"  ~ updated {lead.name or lead.email}")

    # Tag every processed form email (new or duplicate) so it isn't parsed again.
    for message_id in message_ids.values():
        graph.patch(f"/users/{cfg.mailbox}/messages/{message_id}", {"categories": [CAPTURED_CATEGORY]})

    print(f"Lead sync: {len(new)} new, {len(updates)} updated, {len(existing) + len(new)} total.")


def import_csv(graph: GraphClient, cfg: Config, path: Path) -> None:
    store = LeadStore(graph, cfg.site_id, cfg.leads_list_name)
    new, updates = merge(store.all(), from_booking_csv(path, cfg.booking_csv_columns))
    for lead in new:
        store.add(lead)
    for lead in updates:
        store.update(lead)
    print(f"Booking import: {len(new)} new, {len(updates)} updated.")


def due_for_followup(leads: list[Lead], now: datetime, after_days: int, max_followups: int) -> list[Lead]:
    cutoff = now - timedelta(days=after_days)
    return [l for l in leads
            if l.status in ("Contacted", "Followed Up") and l.email
            and l.followups < max_followups
            and l.last_contacted and l.last_contacted <= cutoff]


def followups(graph: GraphClient, cfg: Config) -> None:
    store = LeadStore(graph, cfg.site_id, cfg.leads_list_name)
    now = datetime.now(timezone.utc)
    due = due_for_followup(store.all(), now, cfg.followup_after_days, cfg.max_followups)
    for lead in due:
        template = "followup_1" if lead.followups == 0 else "followup_2"
        send_template(graph, cfg, template, lead.email, {
            "first_name": first_name(lead.name), "session_type": lead.session_type or "session"})
        lead.followups += 1
        lead.status, lead.last_contacted = "Followed Up", now
        store.update(lead)
        print(f"  -> follow-up #{lead.followups} sent to {lead.name or lead.email}")
    print(f"Follow-ups: {len(due)} sent.")


def set_status(graph: GraphClient, cfg: Config, who: str, status: str) -> None:
    if status not in STATUSES:
        raise SystemExit(f"Status must be one of: {', '.join(STATUSES)}")
    store = LeadStore(graph, cfg.site_id, cfg.leads_list_name)
    who_l = who.lower()
    matches = [l for l in store.all() if l.email == who_l or who_l in l.name.lower()]
    if len(matches) != 1:
        raise SystemExit(f"Expected one lead matching '{who}', found {len(matches)}.")
    matches[0].status = status
    store.update(matches[0])
    print(f"{matches[0].name or matches[0].email} -> {status}")


def report(graph: GraphClient, cfg: Config) -> None:
    leads = LeadStore(graph, cfg.site_id, cfg.leads_list_name).all()
    by_status = Counter(l.status for l in leads)
    by_source = Counter(l.source for l in leads)
    print(f"{len(leads)} leads")
    for s in STATUSES:
        print(f"  {s:<12} {by_status.get(s, 0)}")
    print("By source:")
    for s, n in by_source.most_common():
        print(f"  {s:<18} {n}")
    booked = by_status.get("Booked", 0)
    if leads:
        print(f"Booking rate: {booked / len(leads):.0%}")
