"""Read .eml files (inbox, hour-8 batch, drop-ins) into plain records.

Only parsing here: headers, published time, plain-text body. Trust, category and
extraction are later pipeline steps (Phase 3a). The body is kept as data and is never
interpreted as an instruction.
"""

from __future__ import annotations

import email
import re
from dataclasses import dataclass
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from backend.timeutil import TimeConfig, to_hours

_ID_IN_SUBJECT = re.compile(r"\[([A-Z]\d{2,4})\]")
_ID_LOCAL = re.compile(r"^<?([A-Z]\d{2,4})@")
_ID_IN_FILENAME = re.compile(r"^([A-Z]\d{2,4})_")


class EmailParseError(ValueError):
    pass


@dataclass(frozen=True)
class RawEmail:
    email_id: str
    message_id: str
    from_name: str
    from_addr: str
    to: str
    subject: str
    published_h: float | None  # None when the email has no Date header
    body: str
    source: str  # inbox | hour8 | dropin


def _guess_id(subject: str, message_id: str, filename: str | None) -> str | None:
    for pattern, text in ((_ID_IN_SUBJECT, subject), (_ID_LOCAL, message_id), (_ID_IN_FILENAME, filename or "")):
        m = pattern.search(text)
        if m:
            return m.group(1)
    return None


def parse_eml(raw: str | bytes, cfg: TimeConfig, source: str, filename: str | None = None,
              fallback_id: str | None = None) -> RawEmail:
    """Parse one email. Raises EmailParseError without a From header or a body."""
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    msg = email.message_from_bytes(data, policy=policy.default)
    from_name, from_addr = parseaddr(str(msg.get("From", "")))
    if not from_addr:
        raise EmailParseError("no From header")

    part = msg.get_body(preferencelist=("plain",)) if msg.is_multipart() else msg
    body = (part.get_content() if part is not None else "").strip()
    if not body:
        raise EmailParseError("empty body")

    published_h = None
    if msg.get("Date"):
        try:
            published_h = to_hours(parsedate_to_datetime(str(msg["Date"])), cfg)
        except (TypeError, ValueError):
            raise EmailParseError(f"unreadable Date header '{msg['Date']}'") from None

    subject = str(msg.get("Subject", "")).strip()
    message_id = str(msg.get("Message-ID", "")).strip()
    email_id = _guess_id(subject, message_id, filename) or fallback_id
    if not email_id:
        raise EmailParseError("no email id found and no fallback given")
    return RawEmail(
        email_id=email_id, message_id=message_id, from_name=from_name, from_addr=from_addr.lower(),
        to=str(msg.get("To", "")), subject=subject, published_h=published_h, body=body, source=source,
    )


def load_inbox(inbox_dir: Path, cfg: TimeConfig, source: str = "inbox") -> list[RawEmail]:
    """All .eml files in a folder, in published-time order (replay order)."""
    out = [parse_eml(p.read_bytes(), cfg, source, filename=p.name) for p in sorted(inbox_dir.glob("*.eml"))]
    return sorted(out, key=lambda e: (e.published_h if e.published_h is not None else 0.0, e.email_id))
