"""Social media manager: publishes a queue of Instagram/Facebook posts when they come due."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import yaml

from .config import Config
from .meta import MetaClient
from .store import StateStore

STATE_FILE = "social-state.json"
PLATFORMS = {"instagram", "facebook"}


def load_queue(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text()) or {}
    return data.get("posts", []) if isinstance(data, dict) else data


def publish_time(post: dict, cfg: Config) -> datetime:
    value = post["publish_at"]
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return dt if dt.tzinfo else dt.replace(tzinfo=cfg.timezone)


def full_caption(post: dict) -> str:
    caption = (post.get("caption") or "").strip()
    tags = post.get("hashtags") or []
    if tags:
        caption += "\n\n" + " ".join(t if t.startswith("#") else f"#{t}" for t in tags)
    return caption


def validate(posts: list[dict], cfg: Config) -> list[str]:
    problems = []
    seen = set()
    for i, p in enumerate(posts):
        ref = p.get("id") or f"post #{i + 1}"
        if not p.get("id"):
            problems.append(f"{ref}: needs a unique 'id'")
        elif p["id"] in seen:
            problems.append(f"{ref}: duplicate id")
        seen.add(p.get("id"))
        try:
            publish_time(p, cfg)
        except (KeyError, ValueError):
            problems.append(f"{ref}: 'publish_at' missing or not like 2026-12-10T18:00")
        platforms = set(p.get("platforms") or [])
        if not platforms or platforms - PLATFORMS:
            problems.append(f"{ref}: 'platforms' must be a list of instagram/facebook")
        caption = full_caption(p)
        if "instagram" in platforms:
            if not str(p.get("image_url", "")).startswith("https://"):
                problems.append(f"{ref}: Instagram needs a public https image_url")
            if len(caption) > 2200:
                problems.append(f"{ref}: caption is {len(caption)} chars (Instagram max 2200)")
            if caption.count("#") > 30:
                problems.append(f"{ref}: more than 30 hashtags (Instagram limit)")
        if not caption and not p.get("image_url"):
            problems.append(f"{ref}: needs a caption or image")
    return problems


def due_posts(posts: list[dict], state: dict, now: datetime, cfg: Config) -> list[tuple[dict, str]]:
    published = state.get("published", {})
    due = []
    for p in posts:
        if publish_time(p, cfg) > now:
            continue
        for platform in p.get("platforms", []):
            if platform not in published.get(p["id"], {}):
                due.append((p, platform))
    return due


def publish_due(meta: MetaClient, state_store: StateStore, cfg: Config, now: datetime | None = None) -> None:
    posts = load_queue(cfg.social_queue)
    problems = validate(posts, cfg)
    if problems:
        raise SystemExit("Fix the post queue first:\n  " + "\n  ".join(problems))
    state = state_store.load(STATE_FILE)
    state.setdefault("published", {})
    now = now or datetime.now(timezone.utc)
    due = due_posts(posts, state, now, cfg)
    failures = 0
    for post, platform in due:
        caption = full_caption(post)
        try:
            if platform == "instagram":
                media_id = meta.publish_instagram(post["image_url"], caption)
            else:
                media_id = meta.publish_facebook(caption, post.get("image_url", ""), post.get("link", ""))
        except Exception as e:
            failures += 1
            print(f"  ! {post['id']} on {platform} failed: {e}")
            continue
        state["published"].setdefault(post["id"], {})[platform] = {
            "id": media_id, "at": now.isoformat()}
        state_store.save(STATE_FILE, state)  # save after each so a crash can't double-post
        print(f"  + {post['id']} published to {platform}")
    print(f"Social: {len(due) - failures} published, {failures} failed.")
    if failures:
        raise SystemExit(1)


def upcoming(cfg: Config, state: dict) -> None:
    posts = sorted(load_queue(cfg.social_queue), key=lambda p: publish_time(p, cfg))
    published = state.get("published", {})
    for p in posts:
        done = ", ".join(sorted(published.get(p["id"], {}))) or "-"
        when = publish_time(p, cfg).astimezone(cfg.timezone)
        print(f"{when:%a %b %d %-I:%M%p}  {p['id']:<28} {'/'.join(p['platforms']):<20} published: {done}")
