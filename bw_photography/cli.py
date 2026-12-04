"""Command line entry point: `bw <area> <action>`. Add --dry-run to any command to preview writes."""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

from .config import Config, load_config
from .graph import GraphClient
from .meta import MetaClient
from . import email_manager, leads, scheduling, social, templates
from .store import STATUSES, LeadStore, StateStore


def graph_client(cfg: Config, dry_run: bool) -> GraphClient:
    return GraphClient(cfg.azure_tenant_id, cfg.azure_client_id, cfg.azure_client_secret, dry_run=dry_run)


def resolve_site_id(graph: GraphClient, site: str) -> str:
    """Accept either a SharePoint site address (https://x.sharepoint.com/sites/Studio) or a site ID."""
    if not site:
        raise SystemExit("Set microsoft.sharepoint_site in config.yaml to your SharePoint site address.")
    if not site.startswith("http"):
        return site
    parsed = urlparse(site.rstrip("/"))
    path = parsed.path or "/"
    return graph.get(f"/sites/{parsed.netloc}:{path}", params={"$select": "id"})["id"]


def meta_client(cfg: Config, dry_run: bool) -> MetaClient | None:
    if not (cfg.meta_page_access_token and cfg.meta_page_id):
        return None
    return MetaClient(cfg.meta_page_access_token, cfg.meta_page_id, cfg.meta_ig_user_id,
                      cfg.meta_api_version, dry_run=dry_run)


def parse_vars(pairs: list[str]) -> dict[str, str]:
    out = {}
    for p in pairs or []:
        if "=" not in p:
            raise SystemExit(f"--var expects key=value, got '{p}'")
        k, v = p.split("=", 1)
        out[k] = v
    return out


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="bw", description=__doc__)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--dry-run", action="store_true", help="read real data but only print what would be written or sent")
    sub = ap.add_subparsers(dest="area", required=True)

    s = sub.add_parser("setup", help="check connections and create the leads list")
    ss = s.add_subparsers(dest="action", required=True)
    ss.add_parser("check")
    ss.add_parser("leads-list")

    l = sub.add_parser("leads", help="leads manager")
    ls = l.add_subparsers(dest="action", required=True)
    sync = ls.add_parser("sync", help="pull website form + social DM inquiries into the leads list")
    sync.add_argument("--no-auto-reply", action="store_true")
    imp = ls.add_parser("import-csv", help="import a booking platform export")
    imp.add_argument("path", type=Path)
    ls.add_parser("followups", help="email leads who haven't replied")
    st = ls.add_parser("set-status")
    st.add_argument("who", help="email or part of the name")
    st.add_argument("status", choices=STATUSES)
    ls.add_parser("report")

    e = sub.add_parser("email", help="email manager")
    es = e.add_subparsers(dest="action", required=True)
    send = es.add_parser("send", help="send a template")
    send.add_argument("template")
    send.add_argument("to")
    send.add_argument("--var", action="append", default=[], help="key=value, repeatable")
    es.add_parser("digest", help="email the owner a summary of unread mail")
    es.add_parser("templates")

    c = sub.add_parser("schedule", help="scheduling manager")
    cs = c.add_subparsers(dest="action", required=True)
    av = cs.add_parser("availability")
    av.add_argument("type", help="session type key from config.yaml")
    av.add_argument("--from", dest="start", type=date.fromisoformat, default=date.today())
    av.add_argument("--days", type=int, default=7)
    bk = cs.add_parser("book")
    bk.add_argument("type")
    bk.add_argument("start", type=datetime.fromisoformat, help="e.g. 2026-12-12T10:00 (local time)")
    bk.add_argument("name")
    bk.add_argument("email")
    bk.add_argument("--notes", default="")
    bk.add_argument("--force", action="store_true")
    rm = cs.add_parser("reminders")
    rm.add_argument("--hours", type=int)

    so = sub.add_parser("social", help="social media manager")
    sos = so.add_subparsers(dest="action", required=True)
    sos.add_parser("validate")
    sos.add_parser("upcoming")
    sos.add_parser("publish-due")
    return ap


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    dry = args.dry_run

    if args.area == "social" and args.action == "validate":
        problems = social.validate(social.load_queue(cfg.social_queue), cfg)
        print("\n".join(problems) if problems else "Post queue looks good.")
        sys.exit(1 if problems else 0)
    if args.area == "email" and args.action == "templates":
        print("\n".join(templates.available(cfg.templates_dir)))
        return

    graph = graph_client(cfg, dry)
    cfg.site_id = resolve_site_id(graph, cfg.site_id)

    if args.area == "setup":
        if args.action == "check":
            inbox = graph.get(f"/users/{cfg.mailbox}/mailFolders/inbox", params={"$select": "totalItemCount"})
            print(f"Mailbox OK: {cfg.mailbox} ({inbox.get('totalItemCount')} items in inbox)")
            graph.get(f"/users/{cfg.mailbox}/calendar", params={"$select": "name"})
            print("Calendar OK")
            site = graph.get(f"/sites/{cfg.site_id}", params={"$select": "displayName,webUrl"})
            print(f"SharePoint site OK: {site.get('displayName')} ({site.get('webUrl')})")
            meta = meta_client(cfg, dry)
            if meta:
                page = meta._call("GET", f"/{cfg.meta_page_id}", {"fields": "name"})
                print(f"Facebook Page OK: {page.get('name')}")
            else:
                print("Meta not configured yet (social posting and DM capture are off).")
        else:
            list_id = LeadStore(graph, cfg.site_id, cfg.leads_list_name).ensure_list()
            print(f"Leads list ready: {cfg.leads_list_name} ({list_id})")

    elif args.area == "leads":
        if args.action == "sync":
            leads.sync(graph, cfg, meta_client(cfg, dry),
                       auto_reply=cfg.auto_reply_new_leads and not args.no_auto_reply)
        elif args.action == "import-csv":
            leads.import_csv(graph, cfg, args.path)
        elif args.action == "followups":
            leads.followups(graph, cfg)
        elif args.action == "set-status":
            leads.set_status(graph, cfg, args.who, args.status)
        else:
            leads.report(graph, cfg)

    elif args.area == "email":
        if args.action == "send":
            subject = email_manager.send_template(graph, cfg, args.template, args.to, parse_vars(args.var))
            print(f"Sent '{subject}' to {args.to}")
        else:
            lead_emails = {l.email for l in LeadStore(graph, cfg.site_id, cfg.leads_list_name).all() if l.email}
            email_manager.send_digest(graph, cfg, lead_emails)

    elif args.area == "schedule":
        if args.action == "availability":
            scheduling.availability(graph, cfg, args.start, args.days, args.type)
        elif args.action == "book":
            scheduling.book(graph, cfg, args.type, args.start, args.name, args.email, args.notes, args.force)
        else:
            scheduling.reminders(graph, cfg, args.hours)

    elif args.area == "social":
        state_store = StateStore(graph, cfg.site_id, cfg.state_folder)
        if args.action == "upcoming":
            social.upcoming(cfg, state_store.load(social.STATE_FILE))
        else:
            meta = meta_client(cfg, dry)
            if not meta:
                raise SystemExit("Set META_PAGE_ACCESS_TOKEN and social.facebook_page_id first.")
            social.publish_due(meta, state_store, cfg)


if __name__ == "__main__":
    main()
