"""Email pipeline (rules part): trust → extract → resolve, for any set of emails.

Pure function of (emails, rules, network): the API calls ``run`` again after every drop-in
or hour-8 batch, so events always reflect every email in published-time order.
Categories for non-notice mail (customer, broker, internal questions) are left to the
LLM step (Phase 3c); until then they are marked ``fallback`` + needs_review.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.emails import RawEmail
from backend.events import Resolution, resolve
from backend.notices import Extraction, NoticeConfig, TrustVerdict, assess_trust, extract

PENDING_LLM = "category of non-notice mail is set by the LLM step (Phase 3c); not decided yet"


@dataclass
class Processed:
    email: RawEmail
    trust: TrustVerdict
    extraction: Extraction
    category: str
    category_by: str  # rules | fallback
    urgency: str
    flags: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)

    @property
    def needs_review(self) -> bool:
        return bool(self.review_reasons)

    def entities(self, cfg: NoticeConfig) -> dict[str, list]:
        """Tag entities (contract §6.2): hubs named or affected, lanes one per direction,
        accounts mentioned or implied by a shipment id (shipments.csv lookup)."""
        ex = self.extraction
        lanes = list(dict.fromkeys((c.origin, c.dest, c.mode) for c in ex.candidates if c.kind == "cancellation"))
        hubs = set(ex.hubs) | {c.hub for c in ex.candidates if c.hub} | {h for o, d, _ in lanes for h in (o, d)}
        accounts = set(ex.accounts) | {cfg.shipment_accounts[s] for s in ex.shipments if s in cfg.shipment_accounts}
        return {"hubs": sorted(hubs), "lanes": sorted(list(x) for x in lanes), "shipments": sorted(ex.shipments),
                "accounts": sorted(accounts), "notices": sorted(ex.notices)}


@dataclass
class PipelineResult:
    processed: dict[str, Processed]
    resolution: Resolution


def _categorise(t: TrustVerdict, ex: Extraction) -> tuple[str, str]:
    if t.trust == "suspicious":
        return t.category_hint or "phishing", "rules"
    if "social_media" in t.flags or ex.non_event:
        return "noise", "rules"
    if ex.is_notice:
        return "network_notice", "rules"
    return "noise", "fallback"


def _urgency(category: str, t: TrustVerdict, ex: Extraction) -> str:
    if t.trust == "suspicious":
        return "high"
    if category == "network_notice" and t.trust == "trusted" and (ex.candidates or ex.retractions or ex.extensions):
        return "high"
    if category == "noise" and t.trust != "trusted":
        return "low"
    return "normal"


def run(emails: list[RawEmail], cfg: NoticeConfig, default_published_h: float = 0.0) -> PipelineResult:
    processed: dict[str, Processed] = {}
    for e in emails:
        h = e.published_h if e.published_h is not None else default_published_h
        t = assess_trust(e, cfg)
        ex = extract(e, cfg, h)
        category, by = _categorise(t, ex)
        flags = list(dict.fromkeys(t.flags + ex.flags + (["no_zone_label"] if any(
            "no zone label" in n for c in ex.candidates for n in c.notes) else [])))
        reasons = list(ex.problems)
        if by == "fallback":
            reasons.append(PENDING_LLM)
        processed[e.email_id] = Processed(e, t, ex, category, by, _urgency(category, t, ex), flags, reasons)
    trusted = {i for i, p in processed.items() if p.trust.trust == "trusted"}
    resolution = resolve([p.extraction for p in processed.values()], trusted, cfg.window_end_h)
    return PipelineResult(processed, resolution)
