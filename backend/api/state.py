"""In-memory app state behind the API: clock, change feed, emails, jobs, actions, routing.

One AppState per server process. Every mutation goes through ``bump`` so the change feed
(contract §5.20) is the single source of "what changed". Pipeline results plug in here
phase by phase; the stubs in backend/api/stubs.py fill what is not built yet.

Emails → tags, traces and events come from backend.pipeline (Phase 3a). The whole
pipeline re-runs after every drop-in, so events follow published-time order (NHT-1.4 §2).
"""

from __future__ import annotations

import math
import re
import hashlib
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, ClassVar

from backend.api import models as m
from backend.actions import ActionSpec, build_actions
from backend.autonomy import AutonomyPolicy, Decision
from backend.chat import Tower
from backend.emails import EmailParseError, RawEmail, load_inbox, parse_eml
from backend.events import Event, export_events
from backend.llm import LLM, OffLLM
from backend.loader import Network
from backend.loader import load_network
from backend.notices import NoticeConfig
from backend.pipeline import PipelineResult, Processed, run
from backend.planner import Plan, Planner, Route
from backend.retrieval import build_index, chunk_document, document_header
from backend.release import read_release, ReleaseError
from backend.rules import Rules, load_rules, RULES_PATH
import yaml
from backend.timeutil import TimeConfig, to_iso

# Replay speeds agreed with the frontend (contract §5.3): 1x = 1 simulated minute per real second.
ALLOWED_SPEEDS = (1, 5, 20, 60)
FEED_LIMIT = 1000

PLACEHOLDER_ENDPOINTS = [
    "GET /stream (501, optional)",
]


class NotFound(LookupError):
    pass


class Conflict(RuntimeError):
    pass


@dataclass
class ClockState:
    base_h: float = 0.0
    playing: bool = False
    speed: float = 1
    anchor: float = 0.0  # monotonic seconds when base_h was set


@dataclass
class AppState:
    rules: Rules
    network: Network
    policy: AutonomyPolicy
    inbox_dir: Path
    now: Callable[[], float] = time.monotonic
    llm: LLM = field(default_factory=OffLLM)
    cfg: TimeConfig = field(init=False)

    def __post_init__(self) -> None:
        self.lock = threading.RLock()  # drop-in jobs run in a background thread
        self.release_mutex = threading.Lock()  # serialise full-batch imports, including staging
        self.base_rules = self.rules
        self.base_network = self.network
        self.release_digest: str | None = None
        self.release_job_id: str | None = None
        self.kb_extra = []
        self.kb_extra_register = []
        self.plan_rev = 0
        self._net_key = hash((tuple(sorted((l.leg_id, l.capacity_kg, l.depart_h) for l in self.network.legs.values())),
                              tuple(sorted((s.shipment_id, s.updated_h, s.weight_kg, s.hold_until_h)
                                           for s in self.network.shipments.values()))))
        self.cfg = TimeConfig.from_rules(self.rules)
        self.ncfg = NoticeConfig.build(self.rules, self.network)
        self.max_h = float(self.rules.get("time.window_end_h"))
        self._inbox = load_inbox(self.inbox_dir, self.cfg)
        self.reset()

    # ------------------------------------------------------------------ reset
    def reset(self) -> int:
        if self.release_digest:
            self.rules, self.network = self.base_rules, self.base_network
            self.cfg = TimeConfig.from_rules(self.rules)
            self.ncfg = NoticeConfig.build(self.rules, self.network)
            self.max_h = float(self.rules.get("time.window_end_h"))
            self.kb_extra = []
            self.kb_extra_register = []
            self.release_digest = self.release_job_id = None
            self._net_key = hash((tuple(sorted((l.leg_id, l.capacity_kg, l.depart_h) for l in self.network.legs.values())),
                                  tuple(sorted((s.shipment_id, s.updated_h, s.weight_kg, s.hold_until_h)
                                               for s in self.network.shipments.values()))))
        self.rev = 0
        self.feed: deque[m.Change] = deque(maxlen=FEED_LIMIT)
        self.clock = ClockState(anchor=self.now())
        self.emails: dict[str, RawEmail] = {e.email_id: e for e in self._inbox}
        self.jobs: dict[str, m.Job] = {}
        self.routing: dict[str, m.RoutingItem] = {}
        self.actions: dict[str, m.Action] = {}
        self._dropin_n = self._job_n = self._routing_n = 0
        self._action_n = 0
        self._ids: dict[str, str] = {}  # action key -> action id, stable across re-plans
        self._decisions: dict[str, dict] = {}  # action key -> decision (survives every re-plan)
        self._raised: dict[str, ActionSpec] = {}  # approval requests raised on accept
        self._rerun()
        self._replan()
        self._rebuild_actions()
        if self.release_digest is None:
            self.base_plan = self.plan
            self.base_result = self.result
            self.base_events = self.events
            self.base_index = self.index
            self.base_ncfg = self.ncfg
        return self.bump("rules", [])

    def rules_at(self, h: float | None) -> Rules:
        return self.base_rules if self.release_digest and h is not None and h < 8 else self.rules

    def plan_at(self, h: float | None) -> Plan:
        return self.base_plan if self.release_digest and h is not None and h < 8 else self.plan

    # ------------------------------------------------------------------ pipeline (Phase 3a)
    def _rerun(self) -> list[str]:
        """Run trust → extract → resolve over every email. Returns ids of changed events."""
        before = {e.event_id: e for e in getattr(self, "events", [])}
        self.result: PipelineResult = run(list(self.emails.values()), self.ncfg, llm=self.llm)
        self.events = [self._event_model(e) for e in self.result.resolution.events]
        self.index = build_index(self.network, list(self.emails.values()), extra=self.kb_extra,
                                 extra_register=self.kb_extra_register)
        return [e.event_id for e in self.events if before.get(e.event_id) != e]

    _PLAN_CACHE: ClassVar[dict[tuple, Plan]] = {}  # same network + rules + events -> same plan (pure planner)

    def _plan_for(self, events: list[Event]) -> Plan:
        key = (self._net_key, self.rules.version, tuple(sorted(
            (e.kind, e.hub, e.origin, e.dest, e.mode, round(e.from_h, 4), round(e.to_h, 4), e.factor)
            for e in events if e.live)))
        plan = self._PLAN_CACHE.get(key)
        if plan is None:
            plan = Planner(self.network, self.rules, events).plan()
            if len(self._PLAN_CACHE) > 8:
                self._PLAN_CACHE.clear()
            self._PLAN_CACHE[key] = plan
        return plan

    def _replan(self) -> float:
        """Phase 4: plan every shipment over the live events. Returns seconds taken.
        A drop-in that changes no event (a customer question, a rumour) reuses the plan."""
        t = time.perf_counter()
        plan = self._plan_for(self.result.resolution.events)
        with self.lock:
            self.plan: Plan = plan  # swapped in one step: readers see the old or the new plan
            self.plan_rev += 1
            self.bump("plan", [])
        return time.perf_counter() - t

    @property
    def plan_before(self) -> Plan:
        """The plan with no disruption at all: what 'rerouted' is measured against."""
        return self._plan_for([])

    def route(self, shipment_id: str) -> Route:
        return self.plan.routes[shipment_id]

    def status_of(self, r: Route) -> str:
        if r.delivered:
            return "late" if r.late_h > 0 else "on_time"
        hold = r.shipment.hold_until_h
        return "on_hold" if hold is not None and hold >= self.max_h else "undelivered"

    @staticmethod
    def _event_model(e: Event) -> m.NetworkEvent:
        return m.NetworkEvent(
            event_id=e.event_id, kind=e.kind, hub=e.hub, origin=e.origin, dest=e.dest, mode=e.mode,
            from_h=round(e.from_h, 2), to_h=round(e.to_h, 2), stated_to_h=round(e.stated_to_h, 2),
            factor=e.factor, status=e.status,
            source_email_id=e.source_email_id, replaced_by=e.replaced_by,
            history=[m.EventHistory(**h) for h in e.history],
        )

    def processed(self, email_id: str) -> Processed:
        return self.result.processed[email_id]

    def events_json(self) -> dict:
        return export_events(self.result.resolution.events)

    # ------------------------------------------------------------------ change feed
    def bump(self, kind: str, ids: list[str]) -> int:
        self.rev += 1
        self.feed.append(m.Change(rev=self.rev, kind=kind, ids=ids))
        return self.rev

    def changes_since(self, since_rev: int) -> m.ChangeFeed:
        oldest = self.feed[0].rev if self.feed else self.rev + 1
        if since_rev < oldest - 1:
            return m.ChangeFeed(rev=self.rev, changes=[], full_reload=True)
        return m.ChangeFeed(rev=self.rev, changes=[c for c in self.feed if c.rev > since_rev], full_reload=False)

    # ------------------------------------------------------------------ clock
    def clock_hour(self) -> float:
        c = self.clock
        if not c.playing:
            return c.base_h
        h = c.base_h + (self.now() - c.anchor) * c.speed / 60.0
        if h >= self.max_h:  # stop at the end of the window
            c.base_h, c.playing, c.anchor = self.max_h, False, self.now()
            return self.max_h
        return h

    def clock_model(self) -> m.Clock:
        h = self.clock_hour()
        return m.Clock(hour=round(h, 4), iso=to_iso(h, self.cfg), playing=self.clock.playing,
                       speed=self.clock.speed, max_hour=self.max_h, rev=self.rev)

    def set_clock(self, upd: m.ClockUpdate) -> m.Clock:
        if upd.hour is not None and not 0 <= upd.hour <= self.max_h:
            raise ValueError(f"hour must be within 0-{self.max_h:g}")
        if upd.speed is not None and upd.speed not in ALLOWED_SPEEDS:
            raise ValueError(f"speed must be one of {list(ALLOWED_SPEEDS)}")
        current = self.clock_hour()
        self.clock.base_h = upd.hour if upd.hour is not None else current
        self.clock.anchor = self.now()
        if upd.speed is not None:
            self.clock.speed = upd.speed
        if upd.playing is not None:
            self.clock.playing = upd.playing
        self.bump("clock", [])
        return self.clock_model()

    # ------------------------------------------------------------------ emails
    def tag_for(self, e: RawEmail) -> m.EmailTag:
        p = self.processed(e.email_id)
        ent = p.entities(self.ncfg)
        return m.EmailTag(
            category=p.category, trust=p.trust.trust, trust_reason=p.trust.reason,
            trust_rule=m.Citation(doc_id=p.trust.rule.doc_id, section=p.trust.rule.section),
            entities=m.Entities(hubs=ent["hubs"], lanes=[m.Lane(origin=o, dest=d, mode=md) for o, d, md in ent["lanes"]],
                                shipments=ent["shipments"], accounts=ent["accounts"], notices=ent["notices"]),
            urgency=p.urgency, flags=[f for f in p.flags if f in m.EmailFlag.__args__],
            category_by=p.category_by, extraction_by="rules",
            needs_review=p.needs_review, review_reasons=p.review_reasons,
        )

    def trace_for(self, e: RawEmail) -> m.ProcessingTrace:
        p = self.processed(e.email_id)
        ex = p.extraction
        cite = lambda c: m.Citation(doc_id=c.doc_id, section=c.section) if c else None  # noqa: E731
        steps = [
            m.TraceStep(name="parse", result=f"From {e.from_addr}, published h{e.published_h:.2f}", method="rules"),
            m.TraceStep(name="trust", result=f"{p.trust.trust}: {p.trust.reason}", method="rules",
                        rule_ref=cite(p.trust.rule)),
            m.TraceStep(name="classify", method=p.category_by,
                        result=p.category + (f" (LLM: {p.llm_reason})" if p.llm_reason else "")),
        ]
        steps += [m.TraceStep(name=n, result=r, rule_ref=cite(c), method="rules") for n, r, c in ex.steps]
        for problem in ex.problems:
            steps.append(m.TraceStep(name="validate", result=f"needs review: {problem}", method="rules"))
        changes = self.result.resolution.changes.get(e.email_id, [])
        skipped = self.result.resolution.skipped.get(e.email_id)
        if changes:
            steps.append(m.TraceStep(name="resolve", method="rules", rule_ref=m.Citation(doc_id="NHT-1.4", section="§2"),
                                     result="; ".join(f"{c['event_id']} {c['change']}" for c in changes)))
        elif skipped:
            steps.append(m.TraceStep(name="resolve", result=f"not applied: {skipped}", method="rules"))
        facts = {"candidates": [{k: v for k, v in c.__dict__.items() if k != "clause"} for c in ex.candidates],
                 "retracts": [r.ref for r in ex.retractions], "updates": [x.ref for x in ex.extensions],
                 "uncertain": ex.uncertain}
        acts = [a for a in self.actions.values() if e.email_id in a.source_email_ids]
        # The draft reply or action text built for this email (Screen 2 "draft reply or action"):
        # the customer reply if there is one, else the first drafted action (e.g. a security report).
        drafted = next((a for a in acts if a.type == "customer_message" and a.draft_message), None) or next(
            (a for a in acts if a.draft_message), None)
        # Retrieved passages = the text of every section the steps and that draft cite (Screen 2, Team Handbook §3).
        cited = list(dict.fromkeys([f"{s.rule_ref.doc_id} {s.rule_ref.section}" for s in steps if s.rule_ref]
                                   + [f"{c.doc_id} {c.section}" for c in (drafted.rule_citations if drafted else [])
                                      if c.doc_id and c.section]))
        passages = [p for p in (self.index.get(pid) for pid in cited) if p]
        return m.ProcessingTrace(
            steps=steps, extracted_facts=facts,
            event_changes=[m.EventChange(**c) for c in changes],
            action_ids=[a.action_id for a in acts],
            draft_reply=drafted.draft_message if drafted else None,
            draft_by="rules" if drafted else None,
            retrieved_passages=[m.Passage(doc_id=p.doc_id, section=p.section, passage=p.text, score=1.0)
                                for p in passages],
        )

    def email_model(self, e: RawEmail, with_body: bool) -> m.EmailSummary:
        h = e.published_h if e.published_h is not None else 0.0
        fields = dict(email_id=e.email_id, message_id=e.message_id, from_name=e.from_name, from_addr=e.from_addr,
                      to=e.to, subject=e.subject, published_h=round(h, 2), published_iso=to_iso(h, self.cfg),
                      source=e.source, tag=self.tag_for(e))
        return m.Email(**fields, body=e.body) if with_body else m.EmailSummary(**fields)

    def get_email(self, email_id: str) -> RawEmail:
        if email_id not in self.emails:
            raise NotFound(f"Email {email_id} does not exist")
        return self.emails[email_id]

    def ingest(self, raws: list[tuple[bytes | str, str | None]]) -> m.IngestResponse:
        """Drop-in batch: parse all first (one bad email fails the batch), then one job."""
        parsed: list[RawEmail] = []
        for i, (raw, filename) in enumerate(raws):
            self._dropin_n += 1
            fallback = f"D{self._dropin_n:03d}"
            try:
                e = parse_eml(raw, self.cfg, "dropin", filename=filename, fallback_id=fallback)
            except EmailParseError as err:
                raise EmailParseError(f"email {i + 1}: {err}") from None
            if e.email_id in self.emails or any(p.email_id == e.email_id for p in parsed):
                e = RawEmail(**{**e.__dict__, "email_id": fallback})
            if e.published_h is None:
                e = RawEmail(**{**e.__dict__, "published_h": self.clock_hour()})
            parsed.append(e)
        parsed.sort(key=lambda e: e.published_h)  # published-time order (NHT-1.4 §2)
        ids = [e.email_id for e in parsed]
        with self.lock:
            for e in parsed:
                self.emails[e.email_id] = e
            self.bump("email", ids)
            job = self._new_job("email_ingest", ids)
        threading.Thread(target=self._process_job, args=(job.job_id, ids), daemon=True).start()
        return m.IngestResponse(job_id=job.job_id, email_id=ids[0], email_ids=ids, rev=self.rev)

    def apply_release(self, raw: bytes) -> m.Job:
        with self.release_mutex:
            return self._apply_release(raw)

    def _apply_release(self, raw: bytes) -> m.Job:
        """Stage the entire ZIP, then publish one consistent network/rules/inbox snapshot.

        Reposting the same bytes returns the original job and adds no records.
        """
        digest = hashlib.sha256(raw).hexdigest()
        with self.lock:
            if digest == self.release_digest and self.release_job_id:
                return self.jobs[self.release_job_id]
            if self.release_digest:
                raise Conflict("A different release is already applied; reset the server before replacing it")
        bundle = read_release(raw, self.base_rules)
        parsed = [parse_eml(body, self.cfg, "hour8", filename=name) for name, body in bundle.emails]
        if any(e.published_h is None for e in parsed):
            raise ReleaseError("release email missing Date header")
        ids = [e.email_id for e in parsed]
        if len(ids) != len(set(ids)):
            raise ReleaseError("duplicate email IDs inside release")
        with self.lock:
            for e in parsed:
                old = self.emails.get(e.email_id)
                if old and (old.message_id, old.body, old.published_h) != (e.message_id, e.body, e.published_h):
                    raise Conflict(f"email ID {e.email_id} already exists with different content")
            added = [e for e in parsed if e.email_id not in self.emails]
        with tempfile.TemporaryDirectory(prefix="tower-release-") as tmp:
            root = Path(tmp)
            csv_path = root / "shipments_update.csv"
            csv_path.write_bytes(bundle.shipments_csv)
            memo_path = root / "10_policy_update_memo_v4.md"
            memo_path.write_text(bundle.memo, encoding="utf-8")
            note_path = root / "BA_Note_Hour8.md"
            note_path.write_text(bundle.ba_note, encoding="utf-8")
            over_path = root / "rules_overrides.yaml"
            over_path.write_text(yaml.safe_dump({"version": "PUM-4", "rules": bundle.overrides},
                                                allow_unicode=True), encoding="utf-8")
            new_rules = load_rules(RULES_PATH, over_path)
            new_net = load_network(self.inbox_dir.parent, new_rules, [csv_path])
            extra = chunk_document(memo_path) + chunk_document(note_path)
            extra_register = [document_header(memo_path), document_header(note_path)]
            all_emails = list(self.emails.values()) + added
            new_ncfg = NoticeConfig.build(new_rules, new_net)
            result = run(all_emails, new_ncfg, llm=self.llm)
            plan = Planner(new_net, new_rules, result.resolution.events).plan()
            index = build_index(new_net, all_emails, extra=extra, extra_register=extra_register)
            with self.lock:
                self.rules, self.network, self.ncfg = new_rules, new_net, new_ncfg
                self.cfg = TimeConfig.from_rules(new_rules)
                self.max_h = float(new_rules.get("time.window_end_h"))
                self.kb_extra = extra
                self.kb_extra_register = extra_register
                self._net_key = hash((tuple(sorted((l.leg_id, l.capacity_kg, l.depart_h) for l in new_net.legs.values())),
                                      tuple(sorted((s.shipment_id, s.updated_h, s.weight_kg, s.hold_until_h)
                                                   for s in new_net.shipments.values()))))
                self.emails.update({e.email_id: e for e in added})
                self.result = result
                self.events = [self._event_model(e) for e in result.resolution.events]
                self.index = index
                self.plan = plan
                self.plan_rev += 1
                self.bump("email", [e.email_id for e in added])
                self.bump("rules", ["PUM-4"])
                self.bump("event", [e.event_id for e in self.events])
                self.bump("plan", [])
                self._rebuild_actions()
                self.bump("budget", [])
                job = self._new_job("release_ingest", ids)
                for step in self.JOB_STEPS:
                    self._job_step(job.job_id, step, "done")
                report = new_net.report
                update_rows = sum(1 for r in report.superseded if r.file == "shipments_update.csv")
                from_update = [s for s in new_net.shipments.values() if s.source_file == "shipments_update.csv"]
                added_shipments = sum(s.shipment_id not in self.base_network.shipments for s in from_update)
                updated_shipments = sum(s.shipment_id in self.base_network.shipments for s in from_update)
                job = self.jobs[job.job_id].model_copy(update={"state": "done", "progress": 1.0, "result": {
                    "emails_added": len(added),
                    "shipments": {"active_total": len(new_net.shipments), "new": added_shipments,
                                  "updated": updated_shipments,
                                  "cancelled": sum(r.file == "shipments_update.csv" for r in report.cancelled),
                                  "rejected_rows": sum(r.file == "shipments_update.csv" for r in report.rejected),
                                  "superseded_update_rows": update_rows},
                    "rules_changed": [{"rule_key": key, "old": self.base_rules.get(key), "new": val["value"],
                                       "source": val["source"]} for key, val in bundle.overrides.items()],
                    "rev": self.rev, "plan_rev": self.plan_rev,
                }})
                self.jobs[job.job_id] = job
                self.release_digest, self.release_job_id = digest, job.job_id
                return job

    JOB_STEPS = ["parse", "trust", "classify", "extract", "validate", "resolve_events", "replan", "actions"]

    def _new_job(self, kind: str, email_ids: list[str]) -> m.Job:
        self._job_n += 1
        steps = [m.JobStep(name=n, state="done" if n == "parse" else "pending",
                           detail=f"{len(email_ids)} email(s)" if n == "parse" else "") for n in self.JOB_STEPS]
        job = m.Job(job_id=f"JOB-{self._job_n:04d}", kind=kind, state="running", progress=1 / len(steps),
                    steps=steps, result=None)
        self.jobs[job.job_id] = job
        return job

    def _job_step(self, job_id: str, name: str, state: str, detail: str = "") -> None:
        job = self.jobs[job_id]
        steps = [st.model_copy(update={"state": state, "detail": detail}) if st.name == name else st
                 for st in job.steps]
        done = sum(st.state == "done" for st in steps)
        self.jobs[job_id] = job.model_copy(update={"steps": steps, "progress": round(done / len(steps), 2)})

    def _process_job(self, job_id: str, ids: list[str]) -> None:
        """Same pipeline as the inbox: rules (+ LLM for open mail), events, then a full re-plan,
        once for the whole batch, in published-time order. Progress is visible on /jobs."""
        try:
            for name in ("trust", "classify", "extract", "validate", "resolve_events"):
                self._job_step(job_id, name, "running")
            with self.lock:
                changed = self._rerun()
                if changed:
                    self.bump("event", changed)
            ps = [self.processed(i) for i in ids]
            detail = {
                "trust": ", ".join(f"{p.email.email_id} {p.trust.trust}" for p in ps),
                "classify": ", ".join(f"{p.email.email_id} {p.category} ({p.category_by})" for p in ps),
                "extract": ", ".join(f"{p.email.email_id}: {len(p.extraction.candidates)} event(s)" for p in ps),
                "validate": ", ".join(f"{p.email.email_id} needs review" for p in ps if p.needs_review) or "ok",
                "resolve_events": f"{len(changed)} event(s) changed",
            }
            for name, d in detail.items():
                self._job_step(job_id, name, "done", d)
            self._job_step(job_id, "replan", "running", "planning every shipment")
            secs = self._replan()
            routes = self.plan.routes.values()
            self._job_step(job_id, "replan", "done", f"{sum(not r.delivered for r in routes)} undelivered, "
                                                     f"{sum(r.late_h > 0 for r in routes)} late ({secs:.1f} s)")
            with self.lock:
                n = self._rebuild_actions()
            self._job_step(job_id, "actions", "done", f"{n} actions from the plan and the inbox")
            changes = [c for i in ids for c in self.result.resolution.changes.get(i, [])]
            with self.lock:
                self.jobs[job_id] = self.jobs[job_id].model_copy(update={
                    "state": "done", "progress": 1.0,
                    "result": {"email_ids": ids, "event_changes": changes, "rev": self.rev, "plan_rev": self.plan_rev}})
        except Exception as e:  # never leave a job running forever; the error is shown to the user
            self.jobs[job_id] = self.jobs[job_id].model_copy(update={
                "state": "failed", "error": m.ErrorBody(code="job_failed", message=f"{type(e).__name__}: {e}")})

    # ------------------------------------------------------------------ network
    @staticmethod
    def _event_at(e: Event, h: float) -> m.NetworkEvent | None:
        history = sorted(e.history, key=lambda item: item["at_h"])
        created = next((item for item in history if item["change"] == "created"), None)
        if not created or created["at_h"] > h:
            return None
        if any(item["at_h"] <= h and item["change"] in ("retracted", "replaced") for item in history):
            return None
        end = e.stated_to_h
        source = e.source_email_id
        extended = False
        for item in history:
            if item["at_h"] > h or item["change"] != "extended":
                continue
            match = re.search(r"->\s*h?([\d.]+)", item["note"])
            if match:
                end = float(match.group(1))
            source = item["email_id"]
            extended = True
        if not e.from_h <= h < end:
            return None
        model = AppState._event_model(e)
        return model.model_copy(update={"to_h": round(end, 2), "status": "extended" if extended else "active",
                                        "source_email_id": source})

    def network_at(self, h: float) -> m.NetworkState:
        result = self.base_result if self.release_digest and h < 8 else self.result
        live = [model for e in result.resolution.events if (model := self._event_at(e, h))]
        base = int(self.rules.get("hub.starts_per_hour"))
        hubs = []
        for code in self.network.hubs:
            ev = next((e for e in live if e.kind == "hub_loss" and e.hub == code), None)
            factor = ev.factor if ev else 1.0
            hubs.append(m.HubState(code=code, factor=factor, starts_per_hour=math.floor(base * factor),
                                   event_id=ev.event_id if ev else None,
                                   source_email_id=ev.source_email_id if ev else None))
        cancels = [e for e in live if e.kind == "cancellation"]
        dep = sorted(
            leg.leg_id for leg in self.network.legs.values() for c in cancels
            if (leg.origin, leg.dest, leg.mode) == (c.origin, c.dest, c.mode) and c.from_h <= leg.depart_h < c.to_h
        )
        return m.NetworkState(
            h=round(h, 2), iso=to_iso(h, self.cfg), hubs=hubs,
            cancellations=[m.CancellationState(event_id=c.event_id, origin=c.origin, dest=c.dest, mode=c.mode,
                                               from_h=c.from_h, to_h=c.to_h, status=c.status,
                                               source_email_id=c.source_email_id) for c in cancels],
            departures_cancelled=dep,
            summary=m.NetworkSummary(hubs_reduced=sum(x.factor < 1 for x in hubs),
                                     lanes_cancelled=len(cancels), departures_cancelled=len(dep)),
        )

    # ------------------------------------------------------------------ actions
    def _person(self, key: str, account: str | None) -> m.Person:
        p = self.policy.person(key, account)
        return m.Person(name=p.name, role=p.role, ext=p.ext)

    @staticmethod
    def _autonomy_model(d: Decision) -> m.AutonomyInfo:
        return m.AutonomyInfo(
            policy_key=d.policy_key, level=d.level,
            approver_name=d.approver.name if d.approver else None,
            approver_role=d.approver.role if d.approver else None,
            approver_ext=d.approver.ext if d.approver else None,
            fallback_name=d.fallback.name if d.fallback else None,
            fallback_ext=d.fallback.ext if d.fallback else None,
            fallback_after_min=d.fallback_after_min, badge=d.badge,
        )

    def _action_id(self, key: str) -> str:
        if key not in self._ids:
            self._action_n += 1
            self._ids[key] = f"ACT-{self._action_n:04d}"
        return self._ids[key]

    def _make_action(self, spec: ActionSpec) -> m.Action:
        d = self.policy.resolve_type(spec.type, about=spec.about, account=spec.account)
        self.policy.assert_allowed(d.policy_key)  # a 'never' action can't even be proposed
        dm = self.rules.get("contacts.duty_manager")
        required = spec.approval_required
        dec = self._decisions.get(spec.key, {})
        return m.Action(
            action_id=self._action_id(spec.key), type=spec.type, state=dec.get("state", "proposed"),
            autonomy_level=d.level, autonomy=self._autonomy_model(d), title=spec.title, summary=spec.summary,
            shipment_ids=spec.shipment_ids, leg_ids=spec.leg_ids, event_ids=spec.event_ids,
            source_email_ids=spec.source_email_ids, approval_ref=spec.approval_ref,
            cost=m.Cost(total_cu=round(sum(c.amount for c in spec.cost), 2),
                        breakdown=[m.CostLine(component=c.component, amount_cu=round(c.amount, 2),
                                              rule_key=c.rule_key, note=c.note) for c in spec.cost]),
            rule_citations=[m.RuleCitation(**c) for c in spec.rule_citations],
            approval=m.ApprovalInfo(required=required,
                                    approver_name=dm["name"] if required else None,
                                    approver_role="Duty manager" if required else None,
                                    approver_ext=dm["ext"] if required else None, uses_budget=required),
            route_to=self._person(spec.route_to, spec.account),
            alternatives=[m.Alternative(**a) for a in spec.alternatives],
            draft_message=spec.draft_message, created_rev=dec.get("created_rev", self.rev),
            decided_by=dec.get("decided_by"), decided_rev=dec.get("decided_rev"), reject_reason=dec.get("reject_reason"),
        )

    def _rebuild_actions(self) -> int:
        """Phase 5: actions from the current plan and inbox (backend/actions.py). Decided actions
        keep their decision; decided actions the new plan no longer needs stay as history.
        L3 actions are accepted at once (BA policy), which routes them."""
        specs = build_actions(self.plan, self.plan_before, self.result, self.rules, self.cfg)
        self._specs: dict[str, ActionSpec] = {sp.key: sp for sp in specs}
        self._specs.update(self._raised)
        keep = {aid: a for aid, a in self.actions.items() if a.state != "proposed"}
        fresh = {}
        for sp in self._specs.values():
            a = self._make_action(sp)
            fresh[a.action_id] = a
        self.actions = {**keep, **fresh}
        for a in list(self.actions.values()):
            if a.autonomy_level == "L3" and a.state == "proposed":
                self._decide(a.action_id, "accepted", by="system (L3)", reason=None)
        self.bump("action", [])
        return len(fresh)

    def get_action(self, action_id: str) -> m.Action:
        if action_id not in self.actions:
            raise NotFound(f"Action {action_id} does not exist")
        return self.actions[action_id]

    def _decide(self, action_id: str, state: str, by: str, reason: str | None) -> tuple[m.Action, str | None]:
        a = self.get_action(action_id)
        if a.state != "proposed":
            raise Conflict(f"Action {action_id} is already {a.state}")
        a = a.model_copy(update={"state": state, "decided_by": by, "decided_rev": self.rev + 1, "reject_reason": reason})
        self.actions[action_id] = a
        key = next(k for k, v in self._ids.items() if v == action_id)
        self._decisions[key] = {"state": state, "decided_by": by, "decided_rev": a.decided_rev,
                                "reject_reason": reason, "created_rev": a.created_rev}
        self.bump("action", [action_id])
        routing_id = None
        if state == "accepted":
            routing_id = self._route(a, by)
            if a.approval.required and a.type != "approval_request":  # BA #7: raised automatically (L3)
                self._raise_approval(key, a)
        return a, routing_id

    # ------------------------------------------------------------------ Ask the Tower (Phase 7)
    def tower(self, h: float | None = None) -> Tower:
        if self.release_digest and h is not None and h < 8:
            return Tower(self.base_rules, self.base_network, self.base_index, self.base_plan,
                         self.base_result, self.llm, self.base_ncfg, self.cfg)
        return Tower(self.rules, self.network, self.index, self.plan, self.result, self.llm, self.ncfg, self.cfg)

    def report_chat(self, question: str, reason: str) -> str:
        """A hostile chat question is reported like a suspicious email (L3, BA #3)."""
        import hashlib
        key = "chat:" + hashlib.sha1(question.encode()).hexdigest()[:10]
        with self.lock:
            if key not in self._raised:
                self._raised[key] = ActionSpec(
                    key=key, type="escalation", about="security", route_to="security_desk",
                    title="Report to the Hub Security Desk (suspected): hostile instruction in Ask the Tower",
                    summary=reason + " Refused; original text attached.",
                    draft_message=f"A user asked Ask the Tower: \"{question}\". Refused (NHT-1.4 §9).",
                    rule_citations=[{"doc_id": "NHT-1.4", "section": "§9", "passage": reason}],
                )
                a = self._make_action(self._raised[key])
                self.actions[a.action_id] = a
                self._decide(a.action_id, "accepted", by="system (L3)", reason=None)
        return self._ids[key]

    def _raise_approval(self, parent_key: str, parent: m.Action) -> None:
        spec = ActionSpec(
            key=f"request:{parent_key}", type="approval_request", route_to="duty_manager",
            title=f"Approval request: {parent.approval_ref}",
            summary=f"Raised automatically after {parent.action_id} was accepted (NOH-3.2 §8).",
            leg_ids=parent.leg_ids, shipment_ids=parent.shipment_ids, approval_ref=parent.approval_ref,
            approval_required=True, rule_citations=[c.model_dump() for c in parent.rule_citations],
        )
        self._raised[spec.key] = spec
        req = self._make_action(spec)
        self.actions[req.action_id] = req
        self._decide(req.action_id, "accepted", by="system (L3)", reason=None)
        self.bump("budget", [req.action_id])

    def _route(self, a: m.Action, by: str) -> str:
        self._routing_n += 1
        rid = f"RT-{self._routing_n:04d}"
        self.routing[rid] = m.RoutingItem(
            routing_id=rid, action_id=a.action_id, action_type=a.type, autonomy_level=a.autonomy_level,
            target=a.route_to, subject=a.title,
            draft_message=a.draft_message or f"{a.title}. Details in the Control Tower, {a.action_id}.",
            citations=[m.Citation(doc_id=c.doc_id, section=c.section, email_id=c.email_id) for c in a.rule_citations],
            state="pending", created_rev=self.rev, accepted_by=by,
        )
        self.bump("routing", [rid])
        return rid

    def accept(self, action_id: str, by: str) -> tuple[m.Action, str | None]:
        return self._decide(action_id, "accepted", by, None)

    def reject(self, action_id: str, by: str, reason: str) -> m.Action:
        return self._decide(action_id, "rejected", by, reason)[0]

    def budget(self, h: float | None = None) -> m.ApprovalsBudget:
        active_rules = self.rules_at(self.clock_hour() if h is None else h)
        free = int(active_rules.get("approvals.free_per_event"))
        extra_cost = float(active_rules.get("approvals.extra_request_cost"))
        missing_cost = float(active_rules.get("approvals.missing_required_cost"))
        requests = [a for a in self.actions.values() if a.type == "approval_request"]
        used = sum(a.state == "accepted" for a in requests)
        required = sum(a.approval.required for a in self.actions.values() if a.type != "approval_request")
        missing = max(required - used, 0)
        extra = max(used - free, 0)
        return m.ApprovalsBudget(
            free=free, used=used, remaining_free=max(free - used, 0), extra_requests=extra,
            extra_cost_cu=extra * extra_cost, required_total=required, missing_required=missing,
            missing_cost_cu=missing * missing_cost,
            rule_keys={"free": "approvals.free_per_event", "extra": "approvals.extra_request_cost",
                       "missing": "approvals.missing_required_cost"},
            rules_version=active_rules.version,
        )

    # ------------------------------------------------------------------ routing
    def ack(self, routing_id: str, upd: m.AckRequest) -> m.RoutingItem:
        if routing_id not in self.routing:
            raise NotFound(f"Routing item {routing_id} does not exist")
        item = self.routing[routing_id]
        if item.state == "handed_over":
            raise Conflict(f"Routing item {routing_id} is already handed over")
        item = item.model_copy(update={"state": upd.state})
        self.routing[routing_id] = item
        self.bump("routing", [routing_id])
        return item
