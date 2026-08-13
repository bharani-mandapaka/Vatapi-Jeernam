"""Read-only Gmail access over IMAP, using a Google app password.

This is the low-friction alternative to the Gmail API: no Google Cloud project,
no OAuth client, no consent screen. Generate an app password once and the whole
mailbox is readable locally.

Unlike an assistant's mail-search connector, this returns **complete message
bodies**, so Swiggy's bill tables survive -- itemisation, coupons and order
times all come from here. Connector search results only carry snippets, which
truncate before the bill.

The password is never passed as an argument or stored by this module: it is
read from VATAPI_GMAIL_APP_PASSWORD, or prompted for interactively so it never
lands in shell history.
"""

from __future__ import annotations

import email
import imaplib
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from typing import Iterator

IMAP_HOST = "imap.gmail.com"

# IMAP has no OR across headers in a single term, so senders are fetched
# separately and merged. FROM matches on substring, so domains are used rather
# than exact addresses -- Swiggy and HDFC both send from several local parts.
# HDFC changed sending domain in early 2026; both are needed or a year of
# history silently disappears.
SENDERS = [
    "swiggy.in",
    "hdfcbank.net",
    "hdfcbank.bank.in",
]


@dataclass
class RawEmail:
    id: str
    subject: str
    sender: str
    date: datetime
    html: str


def _password() -> str:
    pw = os.environ.get("VATAPI_GMAIL_APP_PASSWORD")
    if pw:
        return pw.replace(" ", "")  # Google displays app passwords in groups of 4
    import getpass

    pw = getpass.getpass("Gmail app password (input hidden): ").replace(" ", "")
    # Echo only the length. In cmd.exe Ctrl+V frequently does not paste, so an
    # empty or truncated entry is common -- and indistinguishable from a wrong
    # password in Gmail's error. The count tells the two apart without
    # revealing anything.
    print(f"  (read {len(pw)} characters; an app password is 16)", flush=True)
    return pw


def _all_mail_folder(conn: imaplib.IMAP4_SSL) -> str:
    """Find the archive folder.

    "[Gmail]/All Mail" is only correct for English accounts -- it is localised
    ("[Gmail]/Alle Nachrichten", "[Google Mail]/..."). The `\\All` special-use
    flag identifies it in any language, so that is tried first.
    """
    status, folders = conn.list()
    if status == "OK":
        for raw in folders or []:
            line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
            if "\\All" in line:
                # Trailing quoted name, e.g. ... "/" "[Gmail]/All Mail"
                if '"' in line:
                    return '"' + line.rsplit('"', 2)[-2] + '"'
                return line.rsplit(" ", 1)[-1]
    return '"[Gmail]/All Mail"'


def connect(user: str, password: str | None = None, attempts: int = 3) -> imaplib.IMAP4_SSL:
    conn = imaplib.IMAP4_SSL(IMAP_HOST)
    for remaining in range(attempts - 1, -1, -1):
        try:
            conn.login(user, password or _password())
            break
        except imaplib.IMAP4.error as exc:
            if password is not None or remaining == 0:
                raise SystemExit(
                    f"Gmail rejected the login ({exc}).\n"
                    "  - Use the 16-character App Password, not your account password.\n"
                    "  - In cmd.exe use RIGHT-CLICK to paste; Ctrl+V often does nothing,\n"
                    "    which submits an empty password and looks identical to this error.\n"
                    "  - Check the App Password belongs to this same Gmail account.\n"
                    "  - Confirm IMAP is on: Gmail > Settings > Forwarding and POP/IMAP."
                ) from None
            print(f"  rejected -- {remaining} attempt(s) left. "
                  "Right-click to paste in cmd.exe.\n", flush=True)
    # readonly=True: this tool must never mark mail as read or alter it.
    folder = _all_mail_folder(conn)
    status, _ = conn.select(folder, readonly=True)
    if status != "OK":
        conn.select("INBOX", readonly=True)
    return conn


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _body(msg: Message) -> str:
    """Prefer HTML; fall back to plain text."""
    html, plain = "", ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            if part.get_filename():
                continue  # skip attachments; the HTML body has every field
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                text = payload.decode(charset, errors="replace")
            except LookupError:
                text = payload.decode("utf-8", errors="replace")
            if part.get_content_type() == "text/html" and not html:
                html = text
            elif part.get_content_type() == "text/plain" and not plain:
                plain = text
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            html = payload.decode(charset, errors="replace")
    return html or plain


def fetch(user: str, since: str | None = None, skip_ids: set[str] | None = None,
          password: str | None = None) -> Iterator[RawEmail]:
    """Yield every message from the known senders.

    `since` is an IMAP date (e.g. "01-Jan-2024"); `skip_ids` avoids
    re-downloading anything already stored.
    """
    skip_ids = skip_ids or set()
    conn = connect(user, password)
    try:
        seen: set[bytes] = set()
        for sender in SENDERS:
            criteria = ["FROM", f'"{sender}"']
            if since:
                criteria += ["SINCE", since]
            status, data = conn.search(None, *criteria)
            if status != "OK":
                continue
            uids = [u for u in data[0].split() if u not in seen]
            seen.update(uids)
            # Downloading full bodies takes minutes for a mailbox this size;
            # without progress it looks like a hang.
            print(f"  {sender}: {len(uids)} messages", flush=True)
            done = 0

            # Batch the fetches; one round trip per message is painfully slow
            # over IMAP for a mailbox this size.
            for chunk in (uids[i:i + 200] for i in range(0, len(uids), 200)):
                if not chunk:
                    continue
                status, chunk_data = conn.fetch(b",".join(chunk), "(RFC822)")
                if status != "OK":
                    continue
                for item in chunk_data:
                    if not isinstance(item, tuple):
                        continue
                    msg = email.message_from_bytes(item[1])
                    msg_id = (msg.get("Message-ID") or "").strip("<> ")
                    if not msg_id or msg_id in skip_ids:
                        continue
                    try:
                        when = parsedate_to_datetime(msg.get("Date"))
                        if when and when.tzinfo:
                            when = when.astimezone(timezone.utc).replace(tzinfo=None)
                    except (TypeError, ValueError):
                        when = datetime.now()
                    yield RawEmail(
                        id=msg_id,
                        subject=_decode(msg.get("Subject")),
                        sender=_decode(msg.get("From")),
                        date=when or datetime.now(),
                        html=_body(msg),
                    )
                done += len(chunk)
                print(f"    fetched {done}/{len(uids)}", flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass
        conn.logout()
