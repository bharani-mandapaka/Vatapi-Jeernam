"""Read-only Gmail access via the official API.

The OAuth consent flow runs in the user's own browser on first use and caches a
refresh token in token.json. Neither file is ever committed -- both are in
.gitignore.

This is the layer that keeps running costs at zero: email bodies are parsed
locally and never routed through a model.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterator

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

SWIGGY_QUERY = "from:swiggy.in"
# HDFC moved sending domains around February 2026. Querying only the current
# one silently drops every alert before that -- more than a year of history.
HDFC_QUERY = "from:alerts@hdfcbank.net OR from:alerts@hdfcbank.bank.in"


@dataclass
class RawEmail:
    id: str
    subject: str
    sender: str
    date: datetime
    html: str


def build_service(credentials_path: Path | str = "credentials.json",
                  token_path: Path | str = "token.json"):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    token_path, credentials_path = Path(token_path), Path(credentials_path)
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not credentials_path.exists():
                raise FileNotFoundError(
                    f"{credentials_path} not found. Create an OAuth client (Desktop app) "
                    "in Google Cloud Console with the Gmail API enabled, download the "
                    "JSON, and save it there. See README.md."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", errors="replace")


def _extract_body(payload: dict) -> str:
    """Depth-first search for an HTML body, falling back to plain text."""
    html, plain = "", ""
    stack = [payload]
    while stack:
        part = stack.pop()
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data:
            if mime == "text/html" and not html:
                html = _decode(data)
            elif mime == "text/plain" and not plain:
                plain = _decode(data)
        stack.extend(part.get("parts", []) or [])
    return html or plain


def _header(headers: list[dict], name: str) -> str:
    lowered = name.lower()
    for h in headers:
        if h.get("name", "").lower() == lowered:
            return h.get("value", "")
    return ""


def fetch(service, query: str, since: str | None = None,
          skip_ids: set[str] | None = None, max_results: int = 2000) -> Iterator[RawEmail]:
    """Yield emails matching `query`.

    `since` is a Gmail-syntax date (YYYY/MM/DD) used to make refreshes
    incremental; `skip_ids` avoids re-downloading anything already stored.
    """
    skip_ids = skip_ids or set()
    full_query = f"{query} after:{since}" if since else query

    fetched = 0
    page_token = None
    while fetched < max_results:
        resp = (
            service.users()
            .messages()
            .list(userId="me", q=full_query, pageToken=page_token, maxResults=100)
            .execute()
        )
        for meta in resp.get("messages", []) or []:
            if meta["id"] in skip_ids:
                continue
            msg = (
                service.users()
                .messages()
                .get(userId="me", id=meta["id"], format="full")
                .execute()
            )
            payload = msg.get("payload", {})
            headers = payload.get("headers", []) or []
            raw_date = _header(headers, "Date")
            try:
                when = parsedate_to_datetime(raw_date)
                if when.tzinfo:
                    when = when.astimezone(timezone.utc).replace(tzinfo=None)
            except (TypeError, ValueError):
                when = datetime.fromtimestamp(int(msg.get("internalDate", 0)) / 1000)

            yield RawEmail(
                id=msg["id"],
                subject=_header(headers, "Subject"),
                sender=_header(headers, "From"),
                date=when,
                html=_extract_body(payload),
            )
            fetched += 1
            if fetched >= max_results:
                break

        page_token = resp.get("nextPageToken")
        if not page_token:
            break
