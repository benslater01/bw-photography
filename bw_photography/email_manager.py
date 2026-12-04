"""Email manager: templated sends and a daily inbox digest for the owner."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .config import Config
from .graph import GraphClient
from . import templates

TEXT_BODY = {"Prefer": 'outlook.body-content-type="text"'}


def send_template(graph: GraphClient, cfg: Config, template: str, to: str,
                  variables: dict[str, str] | None = None) -> str:
    merged = {**cfg.template_vars(), **(variables or {})}
    subject, body = templates.render(cfg.templates_dir, template, merged)
    graph.send_mail(cfg.mailbox, [to], subject, body)
    return subject


def recent_inbox(graph: GraphClient, cfg: Config, hours: int = 24, unread_only: bool = True) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    flt = f"receivedDateTime ge {since}"
    if unread_only:
        flt += " and isRead eq false"
    return graph.get_all(f"/users/{cfg.mailbox}/mailFolders/inbox/messages", params={
        "$filter": flt,
        "$select": "id,subject,from,receivedDateTime,bodyPreview,categories,isRead",
        "$top": "100",
    })


def build_digest(messages: list[dict], cfg: Config, lead_emails: set[str]) -> str:
    groups: dict[str, list[str]] = {"New inquiries": [], "Existing leads and clients": [], "Everything else": []}
    for m in messages:
        sender = (m.get("from", {}).get("emailAddress", {}).get("address") or "").lower()
        name = m.get("from", {}).get("emailAddress", {}).get("name") or sender
        line = f"- {name}: {m.get('subject') or '(no subject)'}\n    {(m.get('bodyPreview') or '')[:160]}"
        if sender in cfg.inquiry_senders:
            groups["New inquiries"].append(line)
        elif sender in lead_emails:
            groups["Existing leads and clients"].append(line)
        else:
            groups["Everything else"].append(line)
    parts = [f"Unread in {cfg.mailbox} over the last day: {len(messages)} message(s).", ""]
    for title, lines in groups.items():
        if lines:
            parts += [f"{title} ({len(lines)})", *lines, ""]
    return "\n".join(parts)


def send_digest(graph: GraphClient, cfg: Config, lead_emails: set[str]) -> int:
    messages = recent_inbox(graph, cfg)
    if not messages:
        print("Inbox digest: nothing unread, no email sent.")
        return 0
    body = build_digest(messages, cfg, lead_emails)
    today = datetime.now(cfg.timezone).strftime("%a %b %d")
    graph.send_mail(cfg.mailbox, [cfg.owner_email], f"Inbox digest for {today}", body)
    print(f"Inbox digest sent to {cfg.owner_email} ({len(messages)} messages).")
    return len(messages)
