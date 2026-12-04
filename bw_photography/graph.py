"""Microsoft Graph client that signs in as the business mailbox user (delegated access).

No admin approval or app registration is needed: you sign in once with a code
(`bw login`), and the saved sign-in is refreshed automatically after that.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import requests

GRAPH = "https://graph.microsoft.com/v1.0"
# Microsoft's own public client for Graph scripts ("Microsoft Graph Command Line Tools").
DEFAULT_CLIENT_ID = "14d82eec-204b-4c2f-b7e8-296a70dab67e"
SCOPES = ["Mail.ReadWrite", "Mail.Send", "Calendars.ReadWrite", "Contacts.ReadWrite",
          "MailboxSettings.ReadWrite", "User.Read"]
NEEDS_LOGIN = ("Not signed in to Microsoft, or the sign-in expired. "
               "Run the 'Sign in to Microsoft' workflow in GitHub Actions (or `bw login` locally).")


class GraphError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GraphClient:
    def __init__(self, cache_path: Path, client_id: str = DEFAULT_CLIENT_ID,
                 dry_run: bool = False, session: requests.Session | None = None):
        import msal  # imported here so tests don't need it

        self.cache_path = Path(cache_path)
        self.cache = msal.SerializableTokenCache()
        if self.cache_path.exists():
            self.cache.deserialize(self.cache_path.read_text())
        self._app = msal.PublicClientApplication(
            client_id, authority="https://login.microsoftonline.com/organizations", token_cache=self.cache)
        self._session = session or requests.Session()
        self.dry_run = dry_run

    def _save_cache(self) -> None:
        if self.cache.has_state_changed:
            self.cache_path.write_text(self.cache.serialize())
            os.chmod(self.cache_path, 0o600)

    def login(self) -> str:
        flow = self._app.initiate_device_flow(scopes=SCOPES)
        if "user_code" not in flow:
            raise GraphError(f"Could not start sign-in: {flow.get('error_description')}")
        print("\n" + "=" * 60)
        print(f"  Go to:      {flow['verification_uri']}")
        print(f"  Enter code: {flow['user_code']}")
        print("  Sign in with the BUSINESS email and accept. You have 15 minutes.")
        print("=" * 60 + "\n", flush=True)
        result = self._app.acquire_token_by_device_flow(flow)
        if "access_token" not in result:
            raise GraphError(f"Sign-in failed: {result.get('error')}: {result.get('error_description')}")
        self._save_cache()
        return result.get("id_token_claims", {}).get("preferred_username", "")

    def _token(self) -> str:
        accounts = self._app.get_accounts()
        if not accounts:
            raise GraphError(NEEDS_LOGIN)
        result = self._app.acquire_token_silent(SCOPES, account=accounts[0])
        if not result or "access_token" not in result:
            raise GraphError(NEEDS_LOGIN)
        self._save_cache()
        return result["access_token"]

    def request(self, method: str, path: str, *, params: dict | None = None, json_body: Any = None,
                headers: dict | None = None) -> Any:
        url = path if path.startswith("http") else GRAPH + path
        if self.dry_run and method.upper() != "GET":
            preview = json.dumps(json_body, indent=2, default=str)[:1500] if json_body is not None else ""
            print(f"[dry-run] {method} {url}\n{preview}")
            return {}
        for attempt in range(5):
            hdrs = {"Authorization": f"Bearer {self._token()}"}
            hdrs.update(headers or {})
            resp = self._session.request(method, url, params=params, json=json_body, headers=hdrs, timeout=60)
            if resp.status_code in (429, 503, 504) and attempt < 4:
                time.sleep(int(resp.headers.get("Retry-After", 2 ** attempt)))
                continue
            if resp.status_code >= 400:
                raise GraphError(f"{method} {url} -> {resp.status_code}: {resp.text[:800]}", resp.status_code)
            if resp.content and "json" in resp.headers.get("Content-Type", ""):
                return resp.json()
            return None
        raise GraphError(f"{method} {url} kept being throttled")

    def get(self, path: str, **kw) -> Any:
        return self.request("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw) -> Any:
        return self.request("POST", path, json_body=body, **kw)

    def patch(self, path: str, body: Any, **kw) -> Any:
        return self.request("PATCH", path, json_body=body, **kw)

    def get_all(self, path: str, params: dict | None = None, headers: dict | None = None) -> list[dict]:
        data = self.get(path, params=params, headers=headers) or {}
        items = list(data.get("value", []))
        while data.get("@odata.nextLink"):
            data = self.get(data["@odata.nextLink"], headers=headers) or {}
            items.extend(data.get("value", []))
        return items

    def send_mail(self, to: list[str], subject: str, body: str, cc: list[str] | None = None) -> None:
        message: dict[str, Any] = {
            "subject": subject,
            "body": {"contentType": "Text", "content": body},
            "toRecipients": [{"emailAddress": {"address": a}} for a in to],
        }
        if cc:
            message["ccRecipients"] = [{"emailAddress": {"address": a}} for a in cc]
        self.post("/me/sendMail", {"message": message, "saveToSentItems": True})
