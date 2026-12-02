"""Validate the supplied hour-8 ZIP and derive its policy override from the memo.

No archive member is executed. The original ZIP stays in releases/ for provenance;
runtime CSV/Markdown files live only in a temporary work directory.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

from backend.rules import Rules, RulesError


class ReleaseError(ValueError):
    pass


@dataclass(frozen=True)
class ReleaseBundle:
    emails: tuple[tuple[str, bytes], ...]
    shipments_csv: bytes
    memo: str
    ba_note: str
    overrides: dict[str, dict]


def _one(pattern: str, text: str, label: str) -> int:
    hit = re.search(pattern, text, re.IGNORECASE)
    if not hit:
        raise ReleaseError(f"PUM-4: cannot read {label}")
    return int(hit.group(1))


def read_release(raw: bytes, base: Rules) -> ReleaseBundle:
    """Read all members, reject ambiguous/malformed archives, and source every changed value."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ReleaseError("not a readable ZIP archive") from exc
    members: dict[str, bytes] = {}
    with archive:
        for item in archive.infolist():
            if item.is_dir():
                continue
            path = PurePosixPath(item.filename.replace("\\", "/"))
            if path.is_absolute() or ".." in path.parts or item.file_size > 5_000_000:
                raise ReleaseError(f"unsafe archive member: {item.filename}")
            key = "/".join(path.parts[-2:]) if len(path.parts) >= 2 else path.name
            if key in members:
                raise ReleaseError(f"duplicate archive member: {key}")
            members[key] = archive.read(item)
    emails = tuple(sorted(((name.split("/")[-1], body) for name, body in members.items()
                           if name.startswith("inbox_batch2/") and name.endswith(".eml"))))
    if not emails:
        raise ReleaseError("inbox_batch2 contains no .eml messages")
    for name in ("network/shipments_update.csv", "knowledge_base/10_policy_update_memo_v4.md"):
        if name not in members:
            raise ReleaseError(f"missing {name}")
    note = next((body for name, body in members.items() if name.endswith("BA_Note_Hour8.md")), None)
    if note is None:
        raise ReleaseError("missing BA_Note_Hour8.md")
    memo = members["knowledge_base/10_policy_update_memo_v4.md"].decode("utf-8")
    if not re.search(r"Document ID:\s*PUM-4\b", memo) or not re.search(
            r"Effective\s+2026-12-01\s+08:00\s+MYT", memo):
        raise ReleaseError("memo must identify PUM-4 and its 2026-12-01 08:00 MYT effective time")
    ban = _one(r"banned from road departures between\s+(\d{1,2}):00", memo, "DG road ban")
    spoil = _one(r"delivered more than\s+(\d+)\s+hours", memo, "spoilage limit")
    free_approval = _one(r"free approvals per event are\s+(\d+)", memo, "free approvals")
    free_storage = _one(r"free storage window is\s+(\d+)\s+hours", memo, "free storage")
    values = {
        "dg.road_ban_start_local_h": (ban, "§1"),
        "perishable.spoilage_limit_h": (spoil, "§2"),
        "approvals.free_per_event": (free_approval, "§3"),
        "storage.free_h": (free_storage, "§4"),
    }
    if any(key not in base for key in values):
        raise RulesError("PUM-4 references a rule missing from the base rule set")
    rows = list(csv.DictReader(io.StringIO(members["network/shipments_update.csv"].decode("utf-8-sig"))))
    if not rows or "shipment_id" not in rows[0] or "updated" not in rows[0]:
        raise ReleaseError("shipments_update.csv has no shipment rows or required columns")
    overrides = {key: {"value": value, "source": f"PUM-4 {section}"}
                 for key, (value, section) in values.items()}
    return ReleaseBundle(emails, members["network/shipments_update.csv"], memo,
                         note.decode("utf-8"), overrides)
