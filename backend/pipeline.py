"""Email pipeline: trust → extract → (LLM categorise) → resolve, for any set of emails.

Rules decide trust, notices, suspicious mail and events. Only mail the rules leave open
(customer, broker, internal questions) goes to the LLM step (backend/classify.py), whose
answer is validated; without a usable answer the email keeps ``fallback`` + needs_review.
The API calls ``run`` again after every drop-in or hour-5 batch, so events always reflect
every email in published-time order; LLM answers are cached, so re-runs are cheap.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from backend.classify import Categorised, categorise
from backend.emails import RawEmail
from backend.events import Resolution, resolve
from backend.llm import LLM, OffLLM
from backend.notices import Extraction, NoticeConfig, TrustVerdict, assess_trust, extract


@dataclass
class Processed:
    email: RawEmail
    trust: TrustVerdict
    extraction: Extraction
    category: str
    category_by: str  # rules | llm | fallback
    urgency: str
    flags: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    llm_reason: str = ""  # the model's one-line reason, shown in the trace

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
    if t.trust == "trusted" and ex.problems:
        # an authoritative sender describes a disruption we could not fully read: still a notice,
        # flagged for a person (the problems become review reasons), never silently "noise"
        return "network_notice", "rules"
    return "noise", "fallback"


def _urgency(category: str, t: TrustVerdict, ex: Extraction) -> str:
    if t.trust == "suspicious" or category == "customs_request":
        return "high"
    if category == "network_notice" and t.trust == "trusted" and (
            ex.candidates or ex.retractions or ex.extensions or ex.problems):
        return "high"
    if category == "noise" and t.trust != "trusted":
        return "low"
    return "normal"


def run(emails: list[RawEmail], cfg: NoticeConfig, default_published_h: float = 0.0,
        llm: LLM | None = None) -> PipelineResult:
    llm = llm or OffLLM()
    processed: dict[str, Processed] = {}
    for e in emails:
        h = e.published_h if e.published_h is not None else default_published_h
        t = assess_trust(e, cfg)
        ex = extract(e, cfg, h)
        category, by = _categorise(t, ex)
        flags = list(dict.fromkeys(t.flags + ex.flags + (["no_zone_label"] if any(
            "no zone label" in n for c in ex.candidates for n in c.notes) else [])))
        processed[e.email_id] = Processed(e, t, ex, category, by, "normal", flags, list(ex.problems))

    # LLM step, only for what the rules left open; calls run in parallel, answers are cached.
    open_ids = [i for i, p in processed.items() if p.category_by == "fallback"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        answers: dict[str, Categorised] = dict(zip(open_ids, pool.map(
            lambda i: categorise(processed[i].email, llm), open_ids)))
    for i, c in answers.items():
        p = processed[i]
        if c.category:
            p.category, p.category_by, p.llm_reason = c.category, "llm", c.reason
        else:
            p.review_reasons.append(c.problem or "category needs a person")
    for p in processed.values():
        p.urgency = _urgency(p.category, p.trust, p.extraction)

    trusted = {i for i, p in processed.items() if p.trust.trust == "trusted"}
    resolution = resolve([p.extraction for p in processed.values()], trusted, cfg.window_end_h)
    return PipelineResult(processed, resolution)
