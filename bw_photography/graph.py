"""Microsoft Graph client using app-only (client credentials) auth.

It signs in as the Entra app registered in the business tenant, so it is
independent of any personal Microsoft account.
"""
from __future__ import annotations

import json
import time
from typing import Any

import requests

GRAPH = "https://graph.microsoft.com/v1.0"


class GraphError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GraphClient:
    def __init__(self, tenant_id: str, client_id: str, client_secret: str,
                 dry_run: bool = False, session: requests.Session | None = None):
        if not (tenant_id and client_id and client_secret):
            raise GraphError("AZURE_TENANT_ID, AZURE_CLIENT_ID and AZURE_CLIENT_SECRET must be set")
        import msal  # imported here so tests don't need it

        self._app = msal.ConfidentialClientApplication(
            client_id,
            authority=f"https://login.microsoftonline.com/{tenant_id}",
            client_credential=client_secret,
        )
        self._session = session or requests.Session()
        self.dry_run = dry_run

    def _token(self) -> str:
        result = self._app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
        if "access_token" not in result:
            raise GraphError(f"Sign-in failed: {result.get('error')}: {result.get('error_description')}")
        return result["access_token"]

    def request(self, method: str, path: str, *, params: dict | None = None, json_body: Any = None,
                data: bytes | None = None, headers: dict | None = None, raw: bool = False) -> Any:
        url = path if path.startswith("http") else GRAPH + path
        if self.dry_run and method.upper() != "GET":
            preview = json.dumps(json_body, indent=2, default=str)[:1500] if json_body is not None else ""
            print(f"[dry-run] {method} {url}\n{preview}")
            return {}
        for attempt in range(5):
            hdrs = {"Authorization": f"Bearer {self._token()}"}
            hdrs.update(headers or {})
            resp = self._session.request(method, url, params=params, json=json_body, data=data,
                                         headers=hdrs, timeout=60)
            if resp.status_code in (429, 503, 504) and attempt < 4:
                time.sleep(int(resp.headers.get("Retry-After", 2 ** attempt)))
                continue
            if resp.status_code >= 400:
                raise GraphError(f"{method} {url} -> {resp.status_code}: {resp.text[:800]}", resp.status_code)
            if raw:
                return resp.content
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

    # --- mail helpers -------------------------------------------------
    def send_mail(self, mailbox: str, to: list[str], subject: str, body: str,
                  cc: list[str] | None = None, reply_to: str | None = None) -> None:
        message: dict[str, Any] = {
            "subject": subject,
            "body": {"contentType": "Text", "content": body},
            "toRecipients": [{"emailAddress": {"address": a}} for a in to],
        }
        if cc:
            message["ccRecipients"] = [{"emailAddress": {"address": a}} for a in cc]
        if reply_to:
            message["replyTo"] = [{"emailAddress": {"address": reply_to}}]
        self.post(f"/users/{mailbox}/sendMail", {"message": message, "saveToSentItems": True})
