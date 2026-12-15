"""Email adapters: IMAP, Gmail's read API, and Microsoft Graph."""

from __future__ import annotations

import email
import imaplib
import re
from datetime import datetime, timedelta
from email.header import decode_header
from email.utils import parsedate_to_datetime
from urllib.parse import quote

from morning_brief.errors import BriefError
from morning_brief.sources.http import request_json

_TAG = re.compile(r"<[^>]+>")


def gather_email(settings: dict, cfg: dict, now: datetime, secret) -> dict:
    kind = (settings.get("type") or "imap").lower()
    minimal = bool(cfg.get("minimal_data"))
    lookback = int(cfg.get("lookback_hours") or 24)
    limit = int(settings.get("max_messages") or 60)
    if kind == "imap":
        return gather_imap(settings, now, secret, minimal=minimal, lookback=lookback, limit=limit)
    if kind == "gmail":
        token = secret(settings.get("token_env") or "BRIEF_GOOGLE_TOKEN")
        if not token:
            raise BriefError("The Gmail token is missing. Paste a read-only token in the wizard.")
        return fetch_gmail(token, now, lookback, limit, minimal)
    if kind in {"graph", "microsoft"}:
        token = secret(settings.get("token_env") or "BRIEF_MICROSOFT_TOKEN")
        if not token:
            raise BriefError("The Microsoft mail token is missing. Paste a read-only token in the wizard.")
        return fetch_graph_mail(token, now, lookback, limit, minimal)
    raise BriefError("Unknown email type. Use imap, gmail, or graph.")


def test_email(settings: dict, cfg: dict, now: datetime, secret) -> str:
    kind = (settings.get("type") or "imap").lower()
    if kind == "imap":
        client = _connect_imap(settings, secret)
        try:
            status, _ = client.select("INBOX", readonly=True)
            if status != "OK":
                raise BriefError("IMAP connected, but INBOX could not be opened read-only.")
        finally:
            try:
                client.logout()
            except Exception:
                pass
        return "IMAP accepted the login and opened INBOX read-only."
    result = gather_email(settings, cfg, now, secret)
    count = len(result["yesterday"])
    return f"Mail responded with {count} recent messages."


def gather_imap(settings, now, secret, *, minimal: bool, lookback: int, limit: int) -> dict:
    client = _connect_imap(settings, secret)
    messages = []
    try:
        since = (now - timedelta(hours=lookback)).strftime("%d-%b-%Y")
        for folder in settings.get("folders") or ["INBOX"]:
            status, _ = client.select(folder, readonly=True)
            if status != "OK":
                continue
            status, data = client.search(None, "SINCE", since)
            if status != "OK" or not data or not data[0]:
                continue
            ids = data[0].split()[-limit:]
            for number in ids:
                item = _fetch_imap_message(client, number, folder, minimal)
                if item and _within_lookback(item.get("date"), now, lookback):
                    messages.append(item)
    finally:
        try:
            client.logout()
        except Exception:
            pass
    return {"yesterday": messages, "today": []}


def _connect_imap(settings: dict, secret):
    host = (settings.get("host") or "").strip()
    port = int(settings.get("port") or 993)
    user = secret(settings.get("user_env") or "BRIEF_IMAP_USER")
    password = secret(settings.get("password_env") or "BRIEF_IMAP_PASSWORD")
    if not host or not user or not password:
        raise BriefError(
            "IMAP needs a host, a user, and a password. "
            "Type the user and password into the wizard. Use an app password if your provider asks for one."
        )
    try:
        if settings.get("ssl", port == 993):
            client = imaplib.IMAP4_SSL(host, port, timeout=20)
        else:
            client = imaplib.IMAP4(host, port, timeout=20)
            if settings.get("starttls", True):
                client.starttls()
        client.login(user, password)
    except BriefError:
        raise
    except imaplib.IMAP4.error as exc:
        raise BriefError(
            "IMAP refused the login. Check the host, the user, and the app password. "
            "The password stays in the keychain."
        ) from exc
    except OSError as exc:
        raise BriefError("The IMAP server could not be reached. Check the host and port.") from exc
    return client


def _fetch_imap_message(client, number, folder: str, minimal: bool) -> dict | None:
    try:
        status, data = client.fetch(number, "(BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])")
    except Exception:
        return None
    if status != "OK" or not data or not isinstance(data[0], tuple):
        return None
    header = email.message_from_bytes(data[0][1])
    item = {
        "folder": folder,
        "from": _header(header.get("From")),
        "to": _header(header.get("To")),
        "subject": _header(header.get("Subject")),
        "date": _header(header.get("Date")),
    }
    if not minimal:
        snippet = _peek_snippet(client, number)
        if snippet:
            item["snippet"] = snippet
    return item


def _peek_snippet(client, number) -> str:
    try:
        status, data = client.fetch(number, "(BODY.PEEK[TEXT]<400>)")
    except Exception:
        return ""
    if status != "OK" or not data:
        return ""
    raw = b""
    for part in data:
        if isinstance(part, tuple) and len(part) > 1:
            raw += part[1]
    text = raw.decode("utf-8", errors="replace")
    text = _TAG.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:240]


def fetch_gmail(token: str, now: datetime, lookback: int, limit: int, minimal: bool) -> dict:
    listing = request_json(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages"
        f"?maxResults={limit}&q={quote('newer_than:2d')}",
        headers={"Authorization": f"Bearer {token}"},
    )
    messages = []
    for row in (listing.get("messages") or [])[:limit]:
        detail = request_json(
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{row['id']}?format=metadata"
            "&metadataHeaders=From&metadataHeaders=To&metadataHeaders=Subject&metadataHeaders=Date",
            headers={"Authorization": f"Bearer {token}"},
        )
        headers = {h.get("name", "").lower(): h.get("value", "") for h in (detail.get("payload") or {}).get("headers") or []}
        item = {
            "folder": "INBOX",
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "subject": headers.get("subject", ""),
            "date": headers.get("date", ""),
        }
        if not minimal and detail.get("snippet"):
            item["snippet"] = str(detail["snippet"])[:240]
        if _within_lookback(item["date"], now, lookback):
            messages.append(item)
    return {"yesterday": messages, "today": []}


def fetch_graph_mail(token: str, now: datetime, lookback: int, limit: int, minimal: bool) -> dict:
    messages = []
    for folder, label in (("inbox", "INBOX"), ("sentitems", "Sent")):
        payload = request_json(
            "https://graph.microsoft.com/v1.0/me/mailFolders/"
            f"{folder}/messages?$top={limit}&$select=from,toRecipients,subject,bodyPreview,receivedDateTime"
            "&$orderby=receivedDateTime%20desc",
            headers={"Authorization": f"Bearer {token}"},
        )
        for row in payload.get("value") or []:
            sender = ((row.get("from") or {}).get("emailAddress") or {}).get("address", "")
            recipients = [
                ((person.get("emailAddress") or {}).get("address") or "")
                for person in (row.get("toRecipients") or [])
            ]
            item = {
                "folder": label,
                "from": sender,
                "to": ", ".join(address for address in recipients if address),
                "subject": row.get("subject") or "",
                "date": row.get("receivedDateTime") or "",
            }
            if not minimal and row.get("bodyPreview"):
                item["snippet"] = str(row["bodyPreview"])[:240]
            if _within_lookback(item["date"], now, lookback):
                messages.append(item)
    return {"yesterday": messages, "today": []}


def _header(value) -> str:
    if not value:
        return ""
    parts = []
    for text, charset in decode_header(value):
        if isinstance(text, bytes):
            parts.append(text.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(text)
    return "".join(parts).strip()


def _within_lookback(value: str | None, now: datetime, lookback: int) -> bool:
    if not value:
        return True
    try:
        if "T" in value:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=now.tzinfo)
    start = now - timedelta(hours=lookback)
    return start - timedelta(days=1) <= parsed.astimezone(now.tzinfo) <= now + timedelta(hours=2)
