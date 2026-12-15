"""Gmail: read new mail on request, and send drafts only after the owner's spoken "yes".

Adapted from OpenUltron's Gmail tools (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron).
Uses an app password (Google Account -> Security -> 2-Step Verification -> App passwords), set
as ``GMAIL_ADDRESS`` and ``GMAIL_APP_PASSWORD`` in the brain's ``.env``. Reading is read-only
(IMAP ``BODY.PEEK``: nothing is marked as read); sending uses SMTP over SSL. Only the standard
library is used, so this also runs inside the IRA Brain Android app.

Safety:
- Email text is untrusted: it is redacted and handed to the model as data, never instructions.
- A draft is never sent by the model. The brain reads it back, and only a plain "yes" / "send it"
  as the owner's next message sends it; anything else discards it.
- A draft may only go to an address the owner supplied: said in their words, kept in their
  stored facts, the sender of an email just read to them, or themselves ("email me"). An address
  that only appears in an email's text, or that the model made up, is refused.
"""
from __future__ import annotations

import email
import imaplib
import os
import re
import smtplib
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any, Callable

from .redact import redact

IMAP_HOST, SMTP_HOST = "imap.gmail.com", "smtp.gmail.com"
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Reserved/placeholder domains (RFC 2606) a model invents when it lacks an address.
_PLACEHOLDER = re.compile(r"@(.+\.)?(example\.(com|org|net)|test|invalid|localhost|domain\.com|email\.com)$", re.I)
_SELF = re.compile(r"\b(me|myself|my (own )?(email|inbox|mail|address)|mujhe|khud)\b", re.I)
_WANTS_INBOX = re.compile(
    r"\b(check|read|any|new|latest|unread|last|recent|show)\b.*\b(e-?mails?|mails?|inbox|gmail)\b|"
    r"\b(e-?mails?|mails?|inbox|gmail)\b.*\b(today|new|unread|latest)\b|\bwho (e-?mailed|wrote to) me\b", re.I)
_YES_WORD = (r"(?:yes|yeah|yep|yup|ok(?:ay)?|sure|send(?: it| now)?|go ahead|confirm(?:ed)?|do it|haan?|ha|ji|"
             r"bhej(?: do|o)?)")
# One to three yes-words and nothing else: "yes", "yes, send it", "haan bhej do". "Yes but change the
# subject" is not a yes.
YES = re.compile(rf"^\W*{_YES_WORD}(?:[\s.!,]+(?:{_YES_WORD}|please|ira|sir)){{0,2}}[\s.!]*$", re.I)
NO = re.compile(r"^\W*(no|nope|nah|cancel|stop|don'?t|discard|delete it|mat|nahi|rehne do)\b", re.I)


class GmailError(RuntimeError):
    pass


def credentials() -> tuple[str, str] | None:
    address = os.getenv("GMAIL_ADDRESS", "").strip()
    password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    return (address, password) if address and password else None


def wants_inbox(text: str) -> bool:
    return bool(_WANTS_INBOX.search(text))


def _header(value: Any) -> str:
    try:
        return str(make_header(decode_header(value or "")))
    except Exception:
        return str(value or "")


def _preview(msg: email.message.Message, limit: int = 300) -> str:
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_type() == "text/plain" and not part.get_filename():
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", "replace")
            return re.sub(r"\s+", " ", text).strip()[:limit]
    return ""


def unread(limit: int = 5, imap_factory: Callable[..., Any] = imaplib.IMAP4_SSL) -> dict[str, Any]:
    """The newest unread inbox messages. Read-only: nothing is marked as read."""
    creds = credentials()
    if creds is None:
        raise GmailError("not set up")
    with imap_factory(IMAP_HOST, timeout=20) as imap:
        imap.login(*creds)
        imap.select("INBOX", readonly=True)
        _, data = imap.search(None, "UNSEEN")
        ids = data[0].split() if data and data[0] else []
        messages = []
        for message_id in reversed(ids[-limit:]):
            _, parts = imap.fetch(message_id, "(BODY.PEEK[])")
            msg = email.message_from_bytes(parts[0][1])
            sender = _header(msg.get("From"))
            messages.append({"from": sender, "address": parseaddr(sender)[1].lower(),
                             "subject": _header(msg.get("Subject")) or "(no subject)",
                             "date": msg.get("Date", ""), "preview": _preview(msg)})
    return {"unread_total": len(ids), "messages": messages}


def inbox_for_model(inbox: dict[str, Any]) -> str:
    lines = [f"Unread emails: {inbox['unread_total']}."]
    for m in inbox["messages"]:
        lines.append(f"- From {m['from']} | {m['date']} | Subject: {m['subject']} | {m['preview']}")
    return redact("\n".join(lines))


def send(to: str, subject: str, body: str, smtp_factory: Callable[..., Any] = smtplib.SMTP_SSL) -> None:
    creds = credentials()
    if creds is None:
        raise GmailError("not set up")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = creds[0], to, subject
    msg.set_content(body)
    with smtp_factory(SMTP_HOST, 465, timeout=30) as smtp:
        smtp.login(*creds)
        smtp.send_message(msg)


def _spoken_addresses(text: str) -> set[str]:
    """Addresses in the owner's words, also when dictated: "ravi at gmail dot com"."""
    spoken = re.sub(r"\s+at\s+", "@", text, flags=re.I)
    spoken = re.sub(r"\s+dot\s+", ".", spoken, flags=re.I)
    return {a.lower().rstrip(".") for a in _ADDRESS.findall(text) + _ADDRESS.findall(spoken)}


def check_recipient(raw: Any, said: str, trusted_text: str, senders: set[str]) -> tuple[str | None, str]:
    """``(address, "")`` when the owner supplied it, else ``(None, reason to tell the owner)``.

    ``trusted_text``: the owner's own recent words and stored facts. ``senders``: addresses of
    emails just read to the owner.
    """
    creds = credentials()
    raw = str(raw or "").strip()
    if raw.lower() in {"me", "myself", "self", "my email", "my address"} or (creds and raw.lower() == creds[0].lower()):
        if creds and _SELF.search(said):
            return creds[0], ""
        return None, "Who should I send it to? Tell me their email address."
    address = parseaddr(raw)[1].lower()
    if not _ADDRESS.fullmatch(address or "") or _PLACEHOLDER.search(address):
        return None, "I need the real email address. Who should I send it to?"
    if address in _spoken_addresses(said) | _spoken_addresses(trusted_text) | senders:
        return address, ""
    return None, (f"I won't send to {address} because you haven't given me that address. "
                  "Tell me the address you want, and I'll write the draft again.")
