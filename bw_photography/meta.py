"""Meta Graph API client for a Facebook Page and its linked Instagram Business account."""
from __future__ import annotations

import time
from typing import Any

import requests


class MetaError(RuntimeError):
    pass


class MetaClient:
    def __init__(self, page_access_token: str, page_id: str, ig_user_id: str = "",
                 version: str = "v23.0", dry_run: bool = False, session: requests.Session | None = None):
        if not page_access_token:
            raise MetaError("META_PAGE_ACCESS_TOKEN must be set")
        self.token = page_access_token
        self.page_id = page_id
        self.ig_user_id = ig_user_id
        self.base = f"https://graph.facebook.com/{version}"
        self.dry_run = dry_run
        self._session = session or requests.Session()

    def _call(self, method: str, path: str, params: dict | None = None) -> Any:
        url = path if path.startswith("http") else f"{self.base}{path}"
        if self.dry_run and method != "GET":
            print(f"[dry-run] {method} {url} {params}")
            return {"id": "dry-run"}
        params = dict(params or {})
        if "access_token=" not in url:
            params["access_token"] = self.token
        if method == "GET":
            resp = self._session.get(url, params=params, timeout=60)
        else:
            resp = self._session.post(url, data=params, timeout=60)
        body = resp.json() if resp.content else {}
        if resp.status_code >= 400 or "error" in body:
            err = body.get("error", {})
            raise MetaError(f"{method} {path} -> {resp.status_code}: {err.get('message', resp.text[:500])}")
        return body

    def get_all(self, path: str, params: dict | None = None, limit_pages: int = 10) -> list[dict]:
        data = self._call("GET", path, params)
        items = list(data.get("data", []))
        pages = 1
        while data.get("paging", {}).get("next") and pages < limit_pages:
            data = self._call("GET", data["paging"]["next"])
            items.extend(data.get("data", []))
            pages += 1
        return items

    # --- inbox (DMs) --------------------------------------------------
    def conversations(self, platform: str) -> list[dict]:
        """platform: 'messenger' or 'instagram'."""
        return self.get_all(f"/{self.page_id}/conversations", {
            "platform": platform,
            "fields": "id,updated_time,participants,messages.limit(5){message,from,created_time}",
        }, limit_pages=3)

    # --- publishing ---------------------------------------------------
    def publish_instagram(self, image_url: str, caption: str) -> str:
        if not self.ig_user_id:
            raise MetaError("social.instagram_user_id is not set in config.yaml")
        container = self._call("POST", f"/{self.ig_user_id}/media",
                               {"image_url": image_url, "caption": caption})
        creation_id = container["id"]
        if not self.dry_run:
            for _ in range(10):
                status = self._call("GET", f"/{creation_id}", {"fields": "status_code"}).get("status_code")
                if status == "FINISHED":
                    break
                if status == "ERROR":
                    raise MetaError(f"Instagram rejected media for {image_url}")
                time.sleep(3)
        return self._call("POST", f"/{self.ig_user_id}/media_publish", {"creation_id": creation_id})["id"]

    def publish_facebook(self, caption: str, image_url: str = "", link: str = "") -> str:
        if image_url:
            return self._call("POST", f"/{self.page_id}/photos", {"url": image_url, "caption": caption})["id"]
        params = {"message": caption}
        if link:
            params["link"] = link
        return self._call("POST", f"/{self.page_id}/feed", params)["id"]
