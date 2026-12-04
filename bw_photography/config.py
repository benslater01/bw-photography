"""Loads settings: secrets from the environment (or a .env file), everything else from config.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml


def load_dotenv(path: Path) -> None:
    """Minimal .env loader. Existing environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class SessionType:
    name: str
    duration_minutes: int
    buffer_minutes: int = 0
    location: str = ""
    description: str = ""


@dataclass
class Config:
    business_name: str
    owner_name: str
    owner_email: str
    mailbox: str
    timezone: ZoneInfo
    site_id: str
    leads_list_name: str = "Photography Leads"
    state_folder: str = "bw-automation"
    booking_link: str = ""
    signature: str = ""
    templates_dir: Path = Path("templates")
    form_senders: list[str] = field(default_factory=list)
    pixieset_senders: list[str] = field(default_factory=list)
    form_lookback_days: int = 7
    auto_reply_new_leads: bool = True
    auto_reply_pixieset: bool = False
    followup_after_days: int = 3
    max_followups: int = 2
    business_hours: dict = field(default_factory=dict)
    session_types: dict[str, SessionType] = field(default_factory=dict)
    reminder_hours_ahead: int = 48
    meta_page_id: str = ""
    meta_ig_user_id: str = ""
    meta_api_version: str = "v23.0"
    social_queue: Path = Path("posts/queue.yaml")
    booking_csv_columns: dict = field(default_factory=dict)

    # secrets
    azure_tenant_id: str = ""
    azure_client_id: str = ""
    azure_client_secret: str = ""
    meta_page_access_token: str = ""

    @property
    def inquiry_senders(self) -> list[str]:
        return self.form_senders + self.pixieset_senders

    def template_vars(self) -> dict[str, str]:
        return {
            "business_name": self.business_name,
            "owner_name": self.owner_name,
            "booking_link": self.booking_link,
            "signature": self.signature,
        }


def load_config(path: str | Path = "config.yaml") -> Config:
    path = Path(path)
    load_dotenv(path.parent / ".env")
    raw = yaml.safe_load(path.read_text()) or {}
    base = path.parent

    biz = raw.get("business", {})
    ms = raw.get("microsoft", {})
    leads = raw.get("leads", {})
    sched = raw.get("scheduling", {})
    social = raw.get("social", {})

    session_types = {
        key: SessionType(name=v.get("name", key), duration_minutes=int(v["duration_minutes"]),
                         buffer_minutes=int(v.get("buffer_minutes", 0)),
                         location=v.get("location", ""), description=v.get("description", ""))
        for key, v in (sched.get("session_types") or {}).items()
    }

    return Config(
        business_name=biz["name"],
        owner_name=biz.get("owner_name", ""),
        owner_email=biz["owner_email"],
        booking_link=biz.get("booking_link", ""),
        signature=biz.get("signature", ""),
        timezone=ZoneInfo(biz.get("timezone", "America/New_York")),
        mailbox=ms["mailbox"],
        site_id=str(ms.get("sharepoint_site") or ms.get("sharepoint_site_id") or ""),
        leads_list_name=ms.get("leads_list_name", "Photography Leads"),
        state_folder=ms.get("state_folder", "bw-automation"),
        templates_dir=base / raw.get("templates_dir", "templates"),
        form_senders=[s.lower() for s in leads.get("website_form_senders", [])],
        pixieset_senders=[s.lower() for s in leads.get("pixieset_senders", [])],
        form_lookback_days=int(leads.get("form_lookback_days", 7)),
        auto_reply_new_leads=bool(leads.get("auto_reply_new_leads", True)),
        auto_reply_pixieset=bool(leads.get("auto_reply_pixieset", False)),
        followup_after_days=int(leads.get("followup_after_days", 3)),
        max_followups=int(leads.get("max_followups", 2)),
        booking_csv_columns=leads.get("booking_csv_columns", {}),
        business_hours=sched.get("business_hours", {}),
        session_types=session_types,
        reminder_hours_ahead=int(sched.get("reminder_hours_ahead", 48)),
        meta_page_id=str(social.get("facebook_page_id", "")),
        meta_ig_user_id=str(social.get("instagram_user_id", "")),
        meta_api_version=social.get("api_version", "v23.0"),
        social_queue=base / social.get("queue_file", "posts/queue.yaml"),
        azure_tenant_id=os.environ.get("AZURE_TENANT_ID", ""),
        azure_client_id=os.environ.get("AZURE_CLIENT_ID", ""),
        azure_client_secret=os.environ.get("AZURE_CLIENT_SECRET", ""),
        meta_page_access_token=os.environ.get("META_PAGE_ACCESS_TOKEN", ""),
    )
