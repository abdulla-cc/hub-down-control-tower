"""Phase 3a: turn trusted notice extractions into the network events (NHT-1.4 §2, §5, §6).

``resolve`` replays every trusted extraction in published-time order, so the result is
the same whatever order emails arrived in (a dropped-in older notice slots into place).

- same hub, or same lane + mode, with an overlapping window = same event: the later
  notice replaces it completely (§2)
- "Disregard Nxxx" retracts what Nxxx created; "...the rest stands" only that part (§6)
- "Update to / Further to Nxxx ... until / extended by" changes the end time (§6)
- an all-clear for a hub ends its open-ended event at the all-clear's time (§5)
- open-ended = end of window (§5); events wholly outside h0-h96 are dropped (§8)

``export_events`` writes the graded events.json shape exactly (CLAUDE.md "Required export").
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.notices import Candidate, Extraction


@dataclass
class Event:
    event_id: str
    kind: str
    from_h: float
    to_h: float
    source_email_id: str
    hub: str | None = None
    origin: str | None = None
    dest: str | None = None
    mode: str | None = None
    factor: float | None = None
    status: str = "active"  # active | extended | replaced | retracted
    replaced_by: str | None = None
    open_ended: bool = False
    history: list[dict] = field(default_factory=list)  # {email_id, change, at_h, note}
    stated_to_h: float | None = None  # end as the source notice stated it, before extensions

    def __post_init__(self) -> None:
        if self.stated_to_h is None:
            self.stated_to_h = self.to_h

    @property
    def key(self) -> tuple:
        return ("hub", self.hub) if self.kind == "hub_loss" else ("lane", self.origin, self.dest, self.mode)

    @property
    def live(self) -> bool:
        return self.status in ("active", "extended")

    def overlaps(self, c: Candidate) -> bool:
        return c.from_h < self.to_h and self.from_h < c.to_h


@dataclass
class Resolution:
    events: list[Event]
    changes: dict[str, list[dict]]  # email_id -> [{event_id, change, from_email_id}]
    skipped: dict[str, str]  # email_id -> why nothing was applied


def resolve(extractions: list[Extraction], trusted: set[str], window_end_h: float) -> Resolution:
    events: list[Event] = []
    changes: dict[str, list[dict]] = {}
    skipped: dict[str, str] = {}
    counter = 0

    def note(email_id: str, ev: Event, change: str, at_h: float, text: str, from_email: str | None = None):
        ev.history.append({"email_id": email_id, "change": change, "at_h": at_h, "note": text})
        changes.setdefault(email_id, []).append(
            {"event_id": ev.event_id, "change": change, "from_email_id": from_email})

    for ex in sorted(extractions, key=lambda x: (x.published_h, x.email_id)):
        if ex.email_id not in trusted:
            if ex.is_notice:
                skipped[ex.email_id] = "not an authoritative sender: not applied (NHT-1.4 §1)"
            continue
        if ex.non_event:
            skipped[ex.email_id] = ex.non_event
            continue
        at = ex.published_h

        for ret in ex.retractions:  # §6, trusted only (checked above)
            hits = [e for e in events if e.source_email_id == ret.ref and e.live
                    and (ret.kind is None or e.kind == ret.kind)
                    and (ret.mode is None or e.mode in (None, ret.mode))
                    and (ret.hub is None or ret.hub in (e.hub, e.origin, e.dest))]
            for e in hits:
                e.status = "retracted"
                note(ex.email_id, e, "retracted", at, f"Disregard {ret.ref} (NHT-1.4 §6)", ret.ref)
            if not hits:
                skipped.setdefault(ex.email_id, f"retracts {ret.ref}, which has no live event")

        for ext in ex.extensions:
            hits = [e for e in events if e.source_email_id == ext.ref and e.live
                    and (ext.hub is None or ext.hub in (e.hub, e.origin, e.dest))]
            for e in hits:
                old = e.to_h
                e.to_h = min(ext.to_h if ext.to_h is not None else e.to_h + ext.extend_by_h, window_end_h)
                e.status = "extended"
                note(ex.email_id, e, "extended", at, f"to_h {old:.2f} -> {e.to_h:.2f} (NHT-1.4 §6)", ext.ref)
            if not hits:
                skipped.setdefault(ex.email_id, f"updates {ext.ref}, which has no live event")

        for clear in ex.all_clears:
            for e in events:
                if e.live and e.kind == "hub_loss" and e.hub in clear.hubs and e.from_h < clear.at_h < e.to_h:
                    old = e.to_h
                    e.to_h = clear.at_h
                    e.status = "extended"
                    note(ex.email_id, e, "extended", at, f"all-clear: ends h{old:.2f} -> h{e.to_h:.2f} (NHT-1.4 §5)")

        for c in ex.candidates:
            from_h, to_h = max(c.from_h, 0.0), min(c.to_h, window_end_h)
            if to_h <= 0.0 or from_h >= window_end_h or to_h <= from_h:
                skipped.setdefault(ex.email_id, "event lies outside h0-h96 (NHT-1.4 §8)")
                continue
            counter += 1
            new = Event(event_id=f"EV-{counter:04d}", kind=c.kind, from_h=from_h, to_h=to_h,
                        source_email_id=ex.email_id, hub=c.hub, origin=c.origin, dest=c.dest, mode=c.mode,
                        factor=c.factor, open_ended=c.open_ended)
            for old in events:
                if old.live and old.key == new.key and old.overlaps(c):
                    old.status, old.replaced_by = "replaced", new.event_id
                    note(ex.email_id, old, "replaced", at,
                         f"replaced by {ex.email_id} ({new.event_id}): later notice wins (NHT-1.4 §2)")
            events.append(new)
            note(ex.email_id, new, "created", at, "; ".join(c.notes))

    return Resolution(events=events, changes=changes, skipped=skipped)


def export_events(events: list[Event]) -> dict:
    """events.json for the automated check: live events only, hours and factors to 2 decimals."""
    live = [e for e in events if e.live]
    hub_loss = sorted(
        ({"hub": e.hub, "from_h": round(e.from_h, 2), "to_h": round(e.to_h, 2), "factor": round(e.factor, 2)}
         for e in live if e.kind == "hub_loss"),
        key=lambda d: (d["from_h"], d["hub"]))
    cancellations = sorted(
        ({"origin": e.origin, "dest": e.dest, "mode": e.mode, "from_h": round(e.from_h, 2), "to_h": round(e.to_h, 2)}
         for e in live if e.kind == "cancellation"),
        key=lambda d: (d["from_h"], d["origin"], d["dest"], d["mode"]))
    return {"hub_loss": hub_loss, "cancellations": cancellations}
