"""Scheduling manager: open slots, booking sessions on the business calendar, and client reminders."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from .config import Config, SessionType
from .email_manager import send_template
from .graph import GraphClient
from .leads import first_name
from .store import LeadStore

SESSION_CATEGORY = "BW Session"
REMINDED_CATEGORY = "BW Reminder Sent"
UTC_TZ = {"Prefer": 'outlook.timezone="UTC"'}
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_graph_dt(value: str) -> datetime:
    """Graph returns e.g. '2026-12-04T15:00:00.0000000' (UTC when asked). Trim to microseconds."""
    main, _, frac = value.partition(".")
    dt = datetime.fromisoformat(main + (f".{frac[:6]}" if frac else ""))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def hours_for(cfg: Config, day: date) -> tuple[datetime, datetime] | None:
    """Business hours for a day as aware datetimes, or None if closed.
    config: business_hours: {mon: "09:00-17:00", sat: "10:00-15:00", sun: closed}"""
    spec = cfg.business_hours.get(DAY_KEYS[day.weekday()])
    if not spec or str(spec).lower() == "closed":
        return None
    start_s, end_s = str(spec).split("-")
    start = datetime.combine(day, time.fromisoformat(start_s.strip()), cfg.timezone)
    end = datetime.combine(day, time.fromisoformat(end_s.strip()), cfg.timezone)
    return start, end


def free_slots(busy: list[tuple[datetime, datetime]], open_at: datetime, close_at: datetime,
               duration: timedelta, buffer: timedelta, step: timedelta = timedelta(minutes=30)
               ) -> list[datetime]:
    """Start times where a session plus buffer on both sides fits between busy blocks."""
    slots = []
    t = open_at
    while t + duration <= close_at:
        lo, hi = t - buffer, t + duration + buffer
        if all(hi <= b_start or lo >= b_end for b_start, b_end in busy):
            slots.append(t)
        t += step
    return slots


def busy_blocks(graph: GraphClient, cfg: Config, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    events = graph.get_all(f"/users/{cfg.mailbox}/calendarView", params={
        "startDateTime": start.astimezone(timezone.utc).isoformat(),
        "endDateTime": end.astimezone(timezone.utc).isoformat(),
        "$select": "start,end,showAs,isCancelled",
        "$top": "200",
    }, headers=UTC_TZ)
    return [(parse_graph_dt(e["start"]["dateTime"]), parse_graph_dt(e["end"]["dateTime"]))
            for e in events if not e.get("isCancelled") and e.get("showAs") not in ("free",)]


def get_session_type(cfg: Config, key: str) -> SessionType:
    if key not in cfg.session_types:
        raise SystemExit(f"Unknown session type '{key}'. Options: {', '.join(cfg.session_types)}")
    return cfg.session_types[key]


def availability(graph: GraphClient, cfg: Config, start_day: date, days: int, type_key: str) -> None:
    st = get_session_type(cfg, type_key)
    for offset in range(days):
        day = start_day + timedelta(days=offset)
        hours = hours_for(cfg, day)
        if not hours:
            continue
        busy = busy_blocks(graph, cfg, *hours)
        slots = free_slots(busy, *hours, timedelta(minutes=st.duration_minutes),
                           timedelta(minutes=st.buffer_minutes))
        label = day.strftime("%a %b %d")
        print(f"{label}: " + (", ".join(s.strftime("%-I:%M%p").lower() for s in slots) or "fully booked"))


def book(graph: GraphClient, cfg: Config, type_key: str, start: datetime, client_name: str,
         client_email: str, notes: str = "", force: bool = False) -> None:
    st = get_session_type(cfg, type_key)
    start = start if start.tzinfo else start.replace(tzinfo=cfg.timezone)
    end = start + timedelta(minutes=st.duration_minutes)
    buffer = timedelta(minutes=st.buffer_minutes)

    if not force:
        clashes = [b for b in busy_blocks(graph, cfg, start - buffer, end + buffer)]
        if clashes:
            raise SystemExit("That time overlaps another event (including buffer). Use --force to book anyway.")

    body = "\n".join(filter(None, [st.description, notes, f"Client: {client_name} <{client_email}>"]))
    graph.post(f"/users/{cfg.mailbox}/events", {
        "subject": f"{st.name}: {client_name}",
        "body": {"contentType": "Text", "content": body},
        "start": {"dateTime": start.astimezone(cfg.timezone).replace(tzinfo=None).isoformat(),
                  "timeZone": cfg.timezone.key},
        "end": {"dateTime": end.astimezone(cfg.timezone).replace(tzinfo=None).isoformat(),
                "timeZone": cfg.timezone.key},
        "location": {"displayName": st.location},
        "attendees": [{"emailAddress": {"address": client_email, "name": client_name}, "type": "required"}],
        "categories": [SESSION_CATEGORY],
        "isReminderOn": True,
        "reminderMinutesBeforeStart": 60,
    })
    print(f"Booked {st.name} for {client_name} on {start.astimezone(cfg.timezone):%a %b %d at %-I:%M%p}. "
          f"Outlook sends the invite to {client_email}.")

    store = LeadStore(graph, cfg.site_id, cfg.leads_list_name)
    for lead in store.all():
        if lead.email and lead.email == client_email.lower() and lead.status != "Booked":
            lead.status = "Booked"
            lead.session_type = lead.session_type or st.name
            store.update(lead)
            print(f"Lead {lead.name or lead.email} marked Booked.")


def reminders(graph: GraphClient, cfg: Config, hours_ahead: int | None = None) -> None:
    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=hours_ahead or cfg.reminder_hours_ahead)
    events = graph.get_all(f"/users/{cfg.mailbox}/calendarView", params={
        "startDateTime": now.isoformat(), "endDateTime": end.isoformat(),
        "$select": "id,subject,start,location,attendees,categories,isCancelled", "$top": "200",
    }, headers=UTC_TZ)
    sent = 0
    for e in events:
        cats = e.get("categories") or []
        if e.get("isCancelled") or SESSION_CATEGORY not in cats or REMINDED_CATEGORY in cats:
            continue
        start = parse_graph_dt(e["start"]["dateTime"]).astimezone(cfg.timezone)
        session_name = (e.get("subject") or "session").split(":")[0]
        for a in e.get("attendees") or []:
            addr = a.get("emailAddress", {})
            if not addr.get("address") or addr["address"].lower() == cfg.mailbox.lower():
                continue
            send_template(graph, cfg, "session_reminder", addr["address"], {
                "first_name": first_name(addr.get("name", "")),
                "session_type": session_name,
                "session_date": start.strftime("%A, %B %-d"),
                "session_time": start.strftime("%-I:%M %p"),
                "location": (e.get("location") or {}).get("displayName") or "the location we discussed",
            })
            sent += 1
        graph.patch(f"/users/{cfg.mailbox}/events/{e['id']}", {"categories": cats + [REMINDED_CATEGORY]})
    print(f"Reminders: {sent} sent.")
