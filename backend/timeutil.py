"""Timestamps → float hours from the window start (1 Dec 2026 00:00 MYT).

One internal time unit for the whole backend (CLAUDE.md "Data rules"). Every zone and
offset comes from config/rules.yaml, so nothing here is a hard-coded rule value.

Accepted formats (Team Handbook §5, NHT-1.4 §4):
- ISO 8601 with offset ``2026-12-01T02:00:00+08:00`` or ``Z`` (UTC)
- ISO 8601 without zone → default offset (MYT)
- day-first ``01/12/2026 18:00`` (= 1 Dec), optionally followed by a zone label ``SGT``
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from backend.rules import Rules

_DAY_FIRST = re.compile(
    r"^(?P<d>\d{1,2})/(?P<m>\d{1,2})/(?P<y>\d{4})\s+(?P<H>\d{1,2}):?(?P<M>\d{2})(?::(?P<S>\d{2}))?"
    r"(?:\s*(?P<label>[A-Za-z]{1,4}))?$"
)


@dataclass(frozen=True)
class TimeConfig:
    start: datetime  # aware, window start
    default_tz: timezone  # applied when a timestamp has no zone
    zones: dict[str, timezone]  # label -> offset, e.g. "SGT" -> UTC+8

    @classmethod
    def from_rules(cls, rules: Rules) -> TimeConfig:
        zones = {
            label.upper(): timezone(timedelta(hours=float(h)))
            for label, h in rules.get("time.zone_offsets_h").items()
        }
        return cls(
            start=datetime.fromisoformat(rules.get("time.window_start_iso")),
            default_tz=timezone(timedelta(hours=float(rules.get("time.default_utc_offset_h")))),
            zones=zones,
        )


def parse_timestamp(text: str, cfg: TimeConfig) -> datetime:
    """Parse one timestamp to an aware datetime. Raises ValueError on anything else."""
    s = text.strip()
    if not s:
        raise ValueError("empty timestamp")

    m = _DAY_FIRST.match(s)
    if m:
        tz = cfg.default_tz
        if m.group("label"):
            label = m.group("label").upper()
            if label not in cfg.zones:
                raise ValueError(f"unknown time zone label '{label}' in '{text}'")
            tz = cfg.zones[label]
        return datetime(
            int(m.group("y")), int(m.group("m")), int(m.group("d")),
            int(m.group("H")), int(m.group("M")), int(m.group("S") or 0), tzinfo=tz,
        )

    try:
        dt = datetime.fromisoformat(s)  # Python 3.12 accepts a trailing "Z"
    except ValueError:
        raise ValueError(f"unrecognised timestamp '{text}'") from None
    return dt if dt.tzinfo else dt.replace(tzinfo=cfg.default_tz)


def to_hours(dt: datetime, cfg: TimeConfig) -> float:
    """Hours since the window start. Full precision; round only when exporting."""
    return (dt - cfg.start).total_seconds() / 3600.0


def hours(text: str, cfg: TimeConfig) -> float:
    return to_hours(parse_timestamp(text, cfg), cfg)


def to_iso(h: float, cfg: TimeConfig) -> str:
    """Float hours → ISO string in MYT (the API sends both, contract §2)."""
    return (cfg.start + timedelta(hours=h)).astimezone(cfg.default_tz).isoformat(timespec="seconds")
