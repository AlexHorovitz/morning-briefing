"""Send the brief only to the owner's own address."""

from __future__ import annotations

import base64
import json
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage

from morning_brief.errors import BriefError
from morning_brief.oauth import prepare_send, reconnect_message, reconnect_send_message
from morning_brief.secrets import get_secret


def sending_identity(cfg: dict) -> str:
    method = ((cfg.get("delivery") or {}).get("method") or "smtp").lower()
    accounts = cfg.get("accounts") or {}
    if method == "google":
        return str((accounts.get("google") or {}).get("email") or "").strip()
    if method == "microsoft":
        return str((accounts.get("microsoft") or {}).get("email") or "").strip()
    return str((cfg.get("smtp") or {}).get("from_address") or "").strip()


def assert_self_only(cfg: dict) -> None:
    recipient = str(cfg.get("recipient") or "").strip()
    sender = sending_identity(cfg)
    method = ((cfg.get("delivery") or {}).get("method") or "smtp").lower()
    if not recipient or "@" not in recipient:
        raise BriefError("Set your own email address as the recipient before sending.")
    if any(mark in recipient for mark in (",", ";")):
        raise BriefError("Refusing to send: the recipient must be a single address, your own.")
    if method in {"google", "microsoft"} and "@" not in sender:
        raise BriefError(reconnect_message(method))
    if not sender or "@" not in sender:
        raise BriefError("Set the from address to your own email before sending.")
    extras = {
        str(item).strip().lower()
        for item in (cfg.get("own_addresses") or [])
        if str(item).strip()
    }
    if recipient.lower() != sender.lower() and recipient.lower() not in extras:
        raise BriefError(
            "Refusing to send: recipient must match the from address, "
            "or be listed under own_addresses. The brief is only for you."
        )


def send_message(cfg: dict, subject: str, html: str, text: str, secret=get_secret) -> None:
    assert_self_only(cfg)
    method = ((cfg.get("delivery") or {}).get("method") or "smtp").lower()
    if method == "http":
        _send_http(cfg, subject, html, text, secret)
        return
    if method in {"google", "microsoft"}:
        _send_account(cfg, method, subject, html, text, secret)
        return
    _send_smtp(cfg, subject, html, text, secret)


def test_smtp(cfg: dict, secret=get_secret) -> str:
    """Connect and log in, without sending a message."""
    smtp_cfg = cfg.get("smtp") or {}
    host = (smtp_cfg.get("host") or "").strip()
    if not host:
        raise BriefError("Set the SMTP host.")
    port = int(smtp_cfg.get("port") or 587)
    user = secret(smtp_cfg.get("user_env") or "BRIEF_SMTP_USER")
    password = secret(smtp_cfg.get("password_env") or "BRIEF_SMTP_PASSWORD")
    try:
        client = _open_smtp(smtp_cfg, host, port)
        try:
            if user or password:
                if not user or not password:
                    raise BriefError("SMTP needs both a user and a password, saved in the wizard.")
                client.login(user, password)
        finally:
            try:
                client.quit()
            except Exception:
                pass
    except BriefError:
        raise
    except smtplib.SMTPAuthenticationError as exc:
        raise BriefError(
            "SMTP refused the login. Use an app password if your provider requires one, "
            "and check port 587 with STARTTLS or port 465 with SSL."
        ) from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise BriefError("The SMTP server could not be reached. Check the host and port.") from exc
    return "SMTP accepted the connection."


def _send_account(cfg: dict, method: str, subject: str, html: str, text: str, secret) -> None:
    from morning_brief.sources.http import request_bytes, request_json

    token = prepare_send(cfg, secret, method)
    sender = sending_identity(cfg)
    recipient = str(cfg.get("recipient") or "").strip()
    try:
        if method == "google":
            message = build_email(subject, sender, recipient, html, text)
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
            request_json(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                method="POST",
                data=json.dumps({"raw": raw}).encode(),
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
            return
        payload = {
            "message": {
                "subject": subject,
                "body": {"contentType": "HTML", "content": html},
                "toRecipients": [{"emailAddress": {"address": recipient}}],
            },
            "saveToSentItems": True,
        }
        request_bytes(
            "https://graph.microsoft.com/v1.0/me/sendMail",
            method="POST",
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
    except BriefError as exc:
        if "HTTP 401" in str(exc) or "HTTP 403" in str(exc):
            raise BriefError(reconnect_send_message(method)) from exc
        raise


def _send_smtp(cfg: dict, subject: str, html: str, text: str, secret) -> None:
    smtp_cfg = cfg.get("smtp") or {}
    host = (smtp_cfg.get("host") or "").strip()
    port = int(smtp_cfg.get("port") or 587)
    sender = (smtp_cfg.get("from_address") or "").strip()
    recipient = str(cfg.get("recipient") or "").strip()
    user = secret(smtp_cfg.get("user_env") or "BRIEF_SMTP_USER")
    password = secret(smtp_cfg.get("password_env") or "BRIEF_SMTP_PASSWORD")
    if not host or not sender:
        raise BriefError("Set the SMTP host and your from address before sending.")
    message = build_email(subject, sender, recipient, html, text)
    try:
        client = _open_smtp(smtp_cfg, host, port)
        try:
            if user or password:
                if not user or not password:
                    raise BriefError("SMTP needs both a user and a password, saved in the wizard.")
                client.login(user, password)
            client.send_message(message)
        finally:
            try:
                client.quit()
            except Exception:
                pass
    except BriefError:
        raise
    except smtplib.SMTPAuthenticationError as exc:
        raise BriefError(
            "SMTP refused the login. Use an app password, and check the port and encryption."
        ) from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise BriefError("The message could not be sent. The HTML copy is still on disk.") from exc


def build_email(subject: str, sender: str, recipient: str, html: str, text: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    return message


def _open_smtp(smtp_cfg: dict, host: str, port: int):
    context = ssl.create_default_context()
    if smtp_cfg.get("ssl") or port == 465:
        return smtplib.SMTP_SSL(host, port, timeout=30, context=context)
    client = smtplib.SMTP(host, port, timeout=30)
    if smtp_cfg.get("starttls", True):
        client.starttls(context=context)
    return client


def _send_http(cfg: dict, subject: str, html: str, text: str, secret) -> None:
    http_cfg = ((cfg.get("delivery") or {}).get("http") or {})
    url = (http_cfg.get("url") or "").strip()
    if not url:
        raise BriefError("Set the mail API URL, or switch delivery to SMTP.")
    token_name = http_cfg.get("token_env") or "BRIEF_MAIL_API_TOKEN"
    token = secret(token_name)
    sender = str((cfg.get("smtp") or {}).get("from_address") or "").strip()
    payload = {
        "to": cfg.get("recipient"),
        "from": sender,
        "subject": subject,
        "html": html,
        "text": text,
    }
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status >= 300:
                raise BriefError(f"The mail API returned HTTP {response.status}.")
    except BriefError:
        raise
    except urllib.error.HTTPError as exc:
        raise BriefError(f"The mail API returned HTTP {exc.code}. The HTML copy is still on disk.") from exc
    except urllib.error.URLError as exc:
        raise BriefError("The mail API could not be reached. The HTML copy is still on disk.") from exc
