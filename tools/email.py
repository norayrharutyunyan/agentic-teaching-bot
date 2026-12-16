"""Tool 3: email sending (SMTP, credentials from environment only).

The bot calls `build_email` to create a preview, shows it to the user, and only
calls `send_email` after the user explicitly approves. With EMAIL_DRY_RUN=true
(or no SMTP configured) messages are written to data/outbox/*.eml instead.

Note: this module is named email.py as the assignment suggests; it is imported as
`tools.email` so it does not shadow the standard-library `email` package.
"""
from __future__ import annotations

import re
import smtplib
import ssl
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from config import settings

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


class EmailError(Exception):
    pass


def is_valid_email(addr: str | None) -> bool:
    return bool(addr) and bool(EMAIL_RE.match(addr.strip()))


@dataclass
class EmailDraft:
    to: str
    subject: str
    body: str
    attachment_name: str | None = None
    attachment_text: str | None = None

    def preview(self, max_body: int = 1500) -> str:
        body = self.body if len(self.body) <= max_body else self.body[:max_body] + "\n…"
        att = f"\nAttachment: {self.attachment_name}" if self.attachment_name else ""
        return f"To: {self.to}\nFrom: {settings.smtp_from or '(dry-run)'}\nSubject: {self.subject}{att}\n\n{body}"


def build_email(to: str, subject: str, body: str, attachment_name: str | None = None,
                attachment_text: str | None = None) -> EmailDraft:
    if not is_valid_email(to):
        raise EmailError(f"'{to}' is not a valid email address.")
    return EmailDraft(to.strip(), subject.strip()[:200], body, attachment_name, attachment_text)


def _to_message(d: EmailDraft) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = settings.smtp_from or "teaching-bot@localhost"
    msg["To"] = d.to
    msg["Subject"] = d.subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    msg.set_content(d.body)
    if d.attachment_text and d.attachment_name:
        msg.add_attachment(d.attachment_text.encode("utf-8"), maintype="text", subtype="markdown",
                           filename=d.attachment_name)
    return msg


def send_email(d: EmailDraft) -> str:
    """Send (or dry-run) the email. Returns a human-readable result string. Raises EmailError."""
    msg = _to_message(d)
    if settings.email_dry_run or not settings.email_configured:
        outbox = settings.data_dir / "outbox"
        outbox.mkdir(parents=True, exist_ok=True)
        path = outbox / f"email_{int(time.time())}.eml"
        path.write_bytes(bytes(msg))
        return f"DRY RUN: SMTP not configured or EMAIL_DRY_RUN=true — saved to {path.relative_to(settings.data_dir.parent) if path.is_relative_to(settings.data_dir.parent) else path}"
    try:
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = ssl.create_default_context()
        if settings.smtp_use_ssl:
            server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ctx, timeout=30)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
            server.starttls(context=ctx)
        with server:
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise EmailError("SMTP login failed. Check SMTP_USER / SMTP_PASSWORD (Gmail needs an App Password).") from e
    except (smtplib.SMTPException, OSError) as e:
        raise EmailError(f"Could not send email: {type(e).__name__}: {e}") from e
    return f"Email sent to {d.to}"


def save_eml(d: EmailDraft, path: Path) -> Path:
    path.write_bytes(bytes(_to_message(d)))
    return path
