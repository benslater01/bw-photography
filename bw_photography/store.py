"""Storage in the business SharePoint site: a Microsoft List for leads, JSON files for state."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .graph import GraphClient, GraphError

STATUSES = ["New", "Contacted", "Followed Up", "Booked", "Lost"]
SOURCES = ["Website", "Pixieset", "Instagram DM", "Facebook DM", "Booking Platform", "Email", "Manual"]

LEAD_COLUMNS = [
    {"name": "Email", "text": {}},
    {"name": "Phone", "text": {}},
    {"name": "Source", "choice": {"choices": SOURCES}},
    {"name": "SourceId", "text": {}},
    {"name": "Status", "choice": {"choices": STATUSES}},
    {"name": "SessionType", "text": {}},
    {"name": "EventDate", "text": {}},
    {"name": "Message", "text": {"allowMultipleLines": True}},
    {"name": "LastContacted", "dateTime": {}},
    {"name": "FollowUps", "number": {}},
    {"name": "Notes", "text": {"allowMultipleLines": True}},
]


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
    extra: dict = field(default_factory=dict)

    def to_fields(self) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "Title": self.name or "(no name)",
            "Email": self.email,
            "Phone": self.phone,
            "Source": self.source,
            "SourceId": self.source_id,
            "Status": self.status,
            "SessionType": self.session_type,
            "EventDate": self.event_date,
            "Message": self.message[:5000],
            "FollowUps": self.followups,
            "Notes": self.notes,
        }
        if self.last_contacted:
            fields["LastContacted"] = self.last_contacted.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return fields

    @classmethod
    def from_item(cls, item: dict) -> "Lead":
        f = item.get("fields", {})
        last = f.get("LastContacted")
        return cls(
            name=f.get("Title", ""),
            email=(f.get("Email") or "").lower(),
            phone=f.get("Phone") or "",
            source=f.get("Source") or "",
            source_id=f.get("SourceId") or "",
            status=f.get("Status") or "New",
            session_type=f.get("SessionType") or "",
            event_date=f.get("EventDate") or "",
            message=f.get("Message") or "",
            last_contacted=datetime.fromisoformat(last.replace("Z", "+00:00")) if last else None,
            followups=int(f.get("FollowUps") or 0),
            notes=f.get("Notes") or "",
            item_id=str(item.get("id", "")),
        )


class LeadStore:
    def __init__(self, graph: GraphClient, site_id: str, list_name: str):
        self.graph = graph
        self.site_id = site_id
        self.list_name = list_name
        self._list_id: str | None = None

    def _find_list(self) -> str | None:
        lists = self.graph.get_all(f"/sites/{self.site_id}/lists",
                                   params={"$select": "id,displayName"})
        for lst in lists:
            if lst.get("displayName") == self.list_name:
                return lst["id"]
        return None

    @property
    def list_id(self) -> str:
        if self._list_id is None:
            self._list_id = self._find_list()
            if not self._list_id:
                raise GraphError(f"List '{self.list_name}' not found. Run: bw setup leads-list")
        return self._list_id

    def ensure_list(self) -> str:
        existing = self._find_list()
        if existing:
            self._list_id = existing
            return existing
        created = self.graph.post(f"/sites/{self.site_id}/lists", {
            "displayName": self.list_name,
            "columns": LEAD_COLUMNS,
            "list": {"template": "genericList"},
        })
        self._list_id = created.get("id", "dry-run")
        return self._list_id

    def all(self) -> list[Lead]:
        items = self.graph.get_all(f"/sites/{self.site_id}/lists/{self.list_id}/items",
                                   params={"$expand": "fields", "$top": "500"})
        return [Lead.from_item(i) for i in items]

    def add(self, lead: Lead) -> str:
        item = self.graph.post(f"/sites/{self.site_id}/lists/{self.list_id}/items",
                               {"fields": lead.to_fields()}) or {}
        lead.item_id = str(item.get("id", ""))
        return lead.item_id

    def update(self, lead: Lead) -> None:
        self.graph.patch(f"/sites/{self.site_id}/lists/{self.list_id}/items/{lead.item_id}/fields",
                         lead.to_fields())


class StateStore:
    """Small JSON documents kept in the site's document library (e.g. which posts were published)."""

    def __init__(self, graph: GraphClient, site_id: str, folder: str):
        self.graph = graph
        self.site_id = site_id
        self.folder = folder.strip("/")

    def _path(self, name: str) -> str:
        return f"/sites/{self.site_id}/drive/root:/{self.folder}/{name}:/content"

    def load(self, name: str) -> dict:
        try:
            content = self.graph.get(self._path(name), raw=True)
        except GraphError as e:
            if e.status == 404:
                return {}
            raise
        return json.loads(content or b"{}")

    def save(self, name: str, data: dict) -> None:
        self.graph.request("PUT", self._path(name),
                           data=json.dumps(data, indent=2, default=str).encode(),
                           headers={"Content-Type": "application/json"})
