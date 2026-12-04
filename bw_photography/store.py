"""Storage inside the business mailbox (no SharePoint needed).

Leads are Outlook contacts in a "Leads" contact folder. Each lead's status is an Outlook
category ("Lead: New", "Lead: Booked", ...) so it can be changed by hand in Outlook.
Small state documents (e.g. which social posts went out) are kept as drafts in a
"BW Automation" mail folder.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .graph import GraphClient, GraphError

STATUSES = ["New", "Contacted", "Followed Up", "Booked", "Lost"]
SOURCES = ["Website", "Pixieset", "Instagram DM", "Facebook DM", "Booking Platform", "Email", "Manual"]
STATUS_PREFIX = "Lead: "
STATUS_COLORS = {"New": "preset7", "Contacted": "preset3", "Followed Up": "preset1",
                 "Booked": "preset4", "Lost": "preset0"}  # blue, yellow, orange, green, red
PROP_ID = "String {6f1d2c3a-8b4e-4f2a-9c7d-1e5b3a9d0c42} Name BWLead"
NOTES_MARKER = "--- Your notes (kept when the automation updates this contact) ---"
TEXT_BODY = {"Prefer": 'outlook.body-content-type="text"'}


@dataclass
class Lead:
    name: str
    source: str
    source_id: str
    email: str = ""
    phone: str = ""
    status: str = "New"
    session_type: str = ""
    event_date: str = ""
    message: str = ""
    last_contacted: datetime | None = None
    followups: int = 0
    notes: str = ""
    item_id: str = ""
    other_categories: list[str] = field(default_factory=list)

    def summary(self) -> str:
        facts = [f"Status: {self.status}", f"Source: {self.source}"]
        if self.session_type:
            facts.append(f"Session: {self.session_type}")
        if self.event_date:
            facts.append(f"Date: {self.event_date}")
        if self.last_contacted:
            facts.append(f"Last contacted: {self.last_contacted:%b %d, %Y}")
        if self.followups:
            facts.append(f"Follow-ups sent: {self.followups}")
        parts = ["\n".join(facts)]
        if self.message:
            parts.append("Their message:\n" + self.message)
        parts.append(NOTES_MARKER + ("\n" + self.notes if self.notes else ""))
        return "\n\n".join(parts) + "\n"

    def to_contact(self) -> dict[str, Any]:
        first, _, last = (self.name or "").partition(" ")
        data = {
            "source": self.source, "source_id": self.source_id, "status": self.status,
            "session_type": self.session_type, "event_date": self.event_date, "message": self.message[:8000],
            "followups": self.followups,
            "last_contacted": self.last_contacted.astimezone(timezone.utc).isoformat() if self.last_contacted else None,
        }
        return {
            "givenName": first,
            "surname": last,
            "displayName": self.name or self.email or "(no name)",
            "emailAddresses": [{"address": self.email, "name": self.name or self.email}] if self.email else [],
            "mobilePhone": self.phone or None,
            "categories": [STATUS_PREFIX + self.status] + self.other_categories,
            "personalNotes": self.summary(),
            "singleValueExtendedProperties": [{"id": PROP_ID, "value": json.dumps(data)}],
        }

    @classmethod
    def from_contact(cls, c: dict) -> "Lead":
        data: dict = {}
        for prop in c.get("singleValueExtendedProperties") or []:
            if prop.get("id", "").lower() == PROP_ID.lower():
                try:
                    data = json.loads(prop.get("value") or "{}")
                except ValueError:
                    data = {}
        cats = c.get("categories") or []
        status_cats = [x[len(STATUS_PREFIX):] for x in cats if x.startswith(STATUS_PREFIX)]
        status = next((s for s in status_cats if s in STATUSES), data.get("status") or "New")
        emails = c.get("emailAddresses") or []
        phones = [c.get("mobilePhone")] + (c.get("businessPhones") or []) + (c.get("homePhones") or [])
        notes_text = c.get("personalNotes") or ""
        notes = notes_text.split(NOTES_MARKER, 1)[1].strip() if NOTES_MARKER in notes_text else (
            notes_text.strip() if not data else "")
        last = data.get("last_contacted")
        return cls(
            name=c.get("displayName") or "",
            email=(emails[0].get("address") or "").lower() if emails else "",
            phone=next((p for p in phones if p), ""),
            source=data.get("source") or "Manual",
            source_id=data.get("source_id") or f"contact:{c.get('id')}",
            status=status,
            session_type=data.get("session_type") or "",
            event_date=data.get("event_date") or "",
            message=data.get("message") or "",
            last_contacted=datetime.fromisoformat(last) if last else None,
            followups=int(data.get("followups") or 0),
            notes=notes,
            item_id=str(c.get("id", "")),
            other_categories=[x for x in cats if not x.startswith(STATUS_PREFIX)],
        )


class LeadStore:
    def __init__(self, graph: GraphClient, folder_name: str = "Leads"):
        self.graph = graph
        self.folder_name = folder_name
        self._folder_id: str | None = None

    def _find_folder(self) -> str | None:
        folders = self.graph.get_all("/me/contactFolders", params={"$select": "id,displayName"})
        return next((f["id"] for f in folders if f.get("displayName") == self.folder_name), None)

    @property
    def folder_id(self) -> str:
        if self._folder_id is None:
            self._folder_id = self._find_folder()
            if not self._folder_id:
                raise GraphError(f"No '{self.folder_name}' contact folder yet. Run: bw setup leads")
        return self._folder_id

    def ensure(self) -> None:
        self._folder_id = self._find_folder()
        if not self._folder_id:
            self._folder_id = (self.graph.post("/me/contactFolders", {"displayName": self.folder_name}) or {}
                               ).get("id", "dry-run")
            print(f"Created the '{self.folder_name}' contact folder in Outlook.")
        existing = {c["displayName"] for c in self.graph.get_all("/me/outlook/masterCategories")}
        for status, color in STATUS_COLORS.items():
            name = STATUS_PREFIX + status
            if name not in existing:
                self.graph.post("/me/outlook/masterCategories", {"displayName": name, "color": color})
        print("Lead status categories are set up in Outlook.")

    def all(self) -> list[Lead]:
        contacts = self.graph.get_all(f"/me/contactFolders/{self.folder_id}/contacts", params={
            "$top": "100",
            "$select": "id,displayName,emailAddresses,mobilePhone,businessPhones,homePhones,categories,personalNotes",
            "$expand": f"singleValueExtendedProperties($filter=id eq '{PROP_ID}')",
        })
        return [Lead.from_contact(c) for c in contacts]

    def add(self, lead: Lead) -> str:
        created = self.graph.post(f"/me/contactFolders/{self.folder_id}/contacts", lead.to_contact()) or {}
        lead.item_id = str(created.get("id", ""))
        return lead.item_id

    def update(self, lead: Lead) -> None:
        self.graph.patch(f"/me/contacts/{lead.item_id}", lead.to_contact())


class StateStore:
    """JSON documents saved as drafts in a 'BW Automation' mail folder."""

    def __init__(self, graph: GraphClient, folder_name: str = "BW Automation"):
        self.graph = graph
        self.folder_name = folder_name
        self._folder_id: str | None = None

    def _folder(self) -> str:
        if self._folder_id:
            return self._folder_id
        folders = self.graph.get_all("/me/mailFolders", params={"$select": "id,displayName", "$top": "100"})
        found = next((f["id"] for f in folders if f.get("displayName") == self.folder_name), None)
        if not found:
            found = (self.graph.post("/me/mailFolders", {"displayName": self.folder_name}) or {}).get("id", "")
        self._folder_id = found
        return found

    def _find(self, name: str) -> dict | None:
        folder = self._folder()
        if not folder:
            return None
        msgs = self.graph.get_all(f"/me/mailFolders/{folder}/messages", params={
            "$filter": f"subject eq 'bw-state: {name}'", "$select": "id,body"}, headers=TEXT_BODY)
        return msgs[0] if msgs else None

    def load(self, name: str) -> dict:
        msg = self._find(name)
        if not msg:
            return {}
        return json.loads((msg.get("body") or {}).get("content") or "{}")

    def save(self, name: str, data: dict) -> None:
        body = {"contentType": "Text", "content": json.dumps(data, indent=1, default=str)}
        msg = self._find(name)
        if msg:
            self.graph.patch(f"/me/messages/{msg['id']}", {"body": body})
        else:
            self.graph.post(f"/me/mailFolders/{self._folder()}/messages",
                            {"subject": f"bw-state: {name}", "body": body})
