"""Pydantic models = docs/INTERFACE_CONTRACT.md §6 and §7, field for field.

These classes ARE the contract in code: FastAPI validates every response against them
and publishes them at http://localhost:8000/docs. Change a field here only together
with the contract and its changelog (contract §2 "Versioning").
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- §7 enums

Category = Literal["network_notice", "customer_status", "contract_question", "customs_request",
                   "policy_question", "phishing", "injection", "noise"]
Trust = Literal["trusted", "ignored", "suspicious"]
Urgency = Literal["low", "normal", "high", "critical"]
EmailFlag = Literal["injection", "phishing", "lookalike_domain", "unknown_domain", "forwarded", "social_media",
                    "non_event", "out_of_window", "no_zone_label", "refers_to_unknown_notice"]
EventStatus = Literal["active", "extended", "replaced", "retracted"]
EventChangeKind = Literal["created", "replaced", "extended", "retracted", "none"]
ShipmentStatus = Literal["on_time", "late", "undelivered", "on_hold", "not_planned"]
ActionType = Literal["reroute", "hold", "escalation", "approval_request", "customer_message"]
ActionState = Literal["proposed", "accepted", "rejected"]
Autonomy = Literal["L0", "L1", "L2", "L3"]
CostComponent = Literal["movement", "departure_fixed", "lateness", "contract_breach", "storage", "undelivered",
                        "spoilage", "approval_request", "missing_approval", "priority_inversion"]
ChangeKind = Literal["email", "event", "plan", "action", "budget", "clock", "routing", "rules"]
DecidedBy = Literal["rules", "llm", "lookup", "fallback"]
EmailSource = Literal["inbox", "hour8", "dropin"]
JobKind = Literal["email_ingest", "release_ingest"]
JobState = Literal["queued", "running", "done", "failed"]
StepState = Literal["pending", "running", "done", "failed"]
RoutingState = Literal["pending", "handed_over", "failed"]
Mode = Literal["air", "road"]


class Model(BaseModel):
    model_config = {"extra": "forbid"}


# --------------------------------------------------------------------------- shared

class Citation(Model):
    doc_id: str | None = None
    section: str | None = None
    email_id: str | None = None


class Passage(Citation):
    passage: str
    score: float


class ErrorBody(Model):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(Model):
    error: ErrorBody


class CostLine(Model):
    component: CostComponent
    amount_cu: float
    rule_key: str
    note: str = ""


class Cost(Model):
    total_cu: float = 0.0
    breakdown: list[CostLine] = Field(default_factory=list)


# --------------------------------------------------------------------------- §5.1 health, §5.2 meta

class LlmStatus(Model):
    provider: str
    available: bool


class Health(Model):
    status: Literal["ok", "starting"]
    rev: int
    clock_h: float
    data_loaded: bool
    rules_version: str
    llm: LlmStatus
    placeholders: list[str] = Field(default_factory=list, description="Endpoints still returning placeholder data")


class HubInfo(Model):
    code: str
    name: str
    also_called: str
    local_time_label: str
    utc_offset: float


class CorridorInfo(Model):
    corridor: str
    city_pairs: list[str]


class KeyAccountInfo(Model):
    account: str
    name: str | None
    account_manager: str


class Window(Model):
    start_iso: str
    end_iso: str
    max_h: float


class Meta(Model):
    hubs: list[HubInfo]
    corridors: list[CorridorInfo]
    key_accounts: list[KeyAccountInfo]
    enums: dict[str, list[str]]
    window: Window
    rules_version: str


# --------------------------------------------------------------------------- §6.13 clock

class Clock(Model):
    hour: float
    iso: str
    playing: bool
    speed: float
    max_hour: float
    rev: int


class ClockUpdate(Model):
    playing: bool | None = None
    speed: float | None = None
    hour: float | None = None


# --------------------------------------------------------------------------- §6.1–6.3 emails

class Lane(Model):
    origin: str
    dest: str
    mode: Mode


class Entities(Model):
    hubs: list[str] = Field(default_factory=list)
    lanes: list[Lane] = Field(default_factory=list)
    shipments: list[str] = Field(default_factory=list)
    accounts: list[str] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)


class EmailTag(Model):
    category: Category
    trust: Trust
    trust_reason: str
    trust_rule: Citation | None
    entities: Entities
    urgency: Urgency
    flags: list[EmailFlag] = Field(default_factory=list)
    category_by: DecidedBy
    extraction_by: DecidedBy
    needs_review: bool
    review_reasons: list[str] = Field(default_factory=list)


class EmailSummary(Model):
    email_id: str
    message_id: str
    from_name: str
    from_addr: str
    to: str
    subject: str
    published_h: float
    published_iso: str
    source: EmailSource
    tag: EmailTag


class Email(EmailSummary):
    body: str


class EmailList(Model):
    total: int
    items: list[EmailSummary]


class TraceStep(Model):
    name: str
    result: str
    rule_ref: Citation | None = None
    method: DecidedBy


class EventChange(Model):
    event_id: str
    change: EventChangeKind
    from_email_id: str | None = None


class PlanDelta(Model):
    rev_before: int
    rev_after: int
    shipments_changed: int
    cost_delta_cu: float


class ProcessingTrace(Model):
    steps: list[TraceStep]
    extracted_facts: dict[str, Any] = Field(default_factory=dict)
    event_changes: list[EventChange] = Field(default_factory=list)
    plan_delta: PlanDelta | None = None
    action_ids: list[str] = Field(default_factory=list)
    draft_reply: str | None = None
    draft_by: DecidedBy | None = None
    retrieved_passages: list[Passage] = Field(default_factory=list)


# --------------------------------------------------------------------------- §6.4 events

class EventHistory(Model):
    email_id: str
    change: EventChangeKind
    at_h: float
    note: str = ""


class NetworkEvent(Model):
    event_id: str
    kind: Literal["hub_loss", "cancellation"]
    hub: str | None = None
    origin: str | None = None
    dest: str | None = None
    mode: Mode | None = None
    from_h: float
    to_h: float
    stated_to_h: float | None = None  # end in the source notice, before later extensions/all-clears
    factor: float | None = None
    status: EventStatus
    source_email_id: str
    replaced_by: str | None = None
    history: list[EventHistory] = Field(default_factory=list)


class EventList(Model):
    total: int
    items: list[NetworkEvent]


class ActionSummary(Model):
    action_id: str
    type: ActionType
    state: ActionState
    title: str


class EmailDetail(Model):
    email: Email
    trace: ProcessingTrace
    related_events: list[NetworkEvent] = Field(default_factory=list)
    related_actions: list[ActionSummary] = Field(default_factory=list)


class IngestRaw(Model):
    raw: str | None = None
    raws: list[str] | None = None


class IngestResponse(Model):
    job_id: str
    email_id: str
    email_ids: list[str]
    rev: int


# --------------------------------------------------------------------------- §6.12 jobs

class JobStep(Model):
    name: str
    state: StepState
    detail: str = ""


class Job(Model):
    job_id: str
    kind: JobKind
    state: JobState
    progress: float
    steps: list[JobStep]
    result: dict[str, Any] | None = None
    error: ErrorBody | None = None


class JobAccepted(Model):
    job_id: str


# --------------------------------------------------------------------------- §5.8 network, §5.10 impact

class HubState(Model):
    code: str
    factor: float
    starts_per_hour: int
    event_id: str | None
    source_email_id: str | None


class CancellationState(Model):
    event_id: str
    origin: str
    dest: str
    mode: Mode
    from_h: float
    to_h: float
    status: EventStatus
    source_email_id: str


class NetworkSummary(Model):
    hubs_reduced: int
    lanes_cancelled: int
    departures_cancelled: int


class NetworkState(Model):
    h: float
    iso: str
    hubs: list[HubState]
    cancellations: list[CancellationState]
    departures_cancelled: list[str]
    summary: NetworkSummary


class AtRisk(Model):
    shipment_id: str
    account: str
    class_: str = Field(alias="class")
    tier: str
    status: ShipmentStatus
    late_h: float
    reason: str
    event_ids: list[str] = Field(default_factory=list)

    model_config = {"extra": "forbid", "populate_by_name": True}


class KeyAccountExposure(Model):
    account: str
    name: str | None
    account_manager: str
    shipments: int
    delivered: int
    delivered_pct: float
    min_pct: float
    below_min: bool
    late: int
    undelivered: int


class Service(Model):
    shipments: int
    on_time: int
    late: int
    undelivered: int
    on_hold: int


class Impact(Model):
    at_risk: list[AtRisk]
    key_accounts: list[KeyAccountExposure]
    service: Service
    cost: Cost
    plan_rev: int


# --------------------------------------------------------------------------- §6.8 actions, §6.9 budget

class RuleCitation(Citation):
    passage: str = ""


class ApprovalInfo(Model):
    required: bool
    approver_name: str | None
    approver_role: str | None
    approver_ext: str | None
    uses_budget: bool


class Person(Model):
    name: str
    role: str
    ext: str | None = None


class Alternative(Model):
    summary: str
    cost_delta_cu: float


class AutonomyInfo(Model):
    """Who may let this action happen (config/autonomy.yaml). Not the NOH §8 written approval."""
    policy_key: str
    level: Autonomy
    approver_name: str | None = None
    approver_role: str | None = None
    approver_ext: str | None = None
    fallback_name: str | None = None
    fallback_ext: str | None = None
    fallback_after_min: int | None = None
    badge: str


class Action(Model):
    action_id: str
    type: ActionType
    state: ActionState
    autonomy_level: Autonomy
    autonomy: AutonomyInfo
    title: str
    summary: str
    shipment_ids: list[str] = Field(default_factory=list)
    leg_ids: list[str] = Field(default_factory=list)
    event_ids: list[str] = Field(default_factory=list)
    source_email_ids: list[str] = Field(default_factory=list)
    approval_ref: str | None = None
    cost: Cost
    rule_citations: list[RuleCitation] = Field(default_factory=list)
    approval: ApprovalInfo
    route_to: Person
    alternatives: list[Alternative] = Field(default_factory=list)
    draft_message: str | None = None
    created_rev: int
    decided_by: str | None = None
    decided_rev: int | None = None
    reject_reason: str | None = None


class ApprovalsBudget(Model):
    free: int
    used: int
    remaining_free: int
    extra_requests: int
    extra_cost_cu: float
    required_total: int
    missing_required: int
    missing_cost_cu: float
    rule_keys: dict[str, str]
    rules_version: str


class ActionList(Model):
    total: int
    items: list[Action]
    budget: ApprovalsBudget


class AcceptRequest(Model):
    by: str


class RejectRequest(Model):
    by: str
    reason: str = Field(min_length=1)


class DecisionResponse(Model):
    action: Action
    budget: ApprovalsBudget
    routing_id: str | None = None
    rev: int


# --------------------------------------------------------------------------- §6.5–6.7 shipments

class RouteLeg(Model):
    step: int
    leg_id: str
    origin: str
    dest: str
    mode: Mode
    depart_h: float
    arrive_h: float
    wait_before_h: float
    load_kg: float
    capacity_kg: float


class Reason(Model):
    text: str
    rule_key: str | None = None
    citation: Citation | None = None
    event_ids: list[str] = Field(default_factory=list)


class ShipmentSummary(Model):
    shipment_id: str
    origin: str
    dest: str
    weight_kg: float
    tier: str
    class_: str = Field(alias="class")
    account: str
    is_key_account: bool
    dg: bool
    cold: bool
    ready_h: float
    ready_iso: str
    due_h: float
    due_iso: str
    hold_until_h: float | None
    status: ShipmentStatus
    at_risk: bool
    eta_h: float | None
    eta_iso: str | None
    late_h: float
    flags: list[str] = Field(default_factory=list)

    model_config = {"extra": "forbid", "populate_by_name": True}


class Shipment(ShipmentSummary):
    route: list[RouteLeg] = Field(default_factory=list)
    cost: Cost
    why: list[Reason] = Field(default_factory=list)
    approvals_required: list[str] = Field(default_factory=list)
    action_ids: list[str] = Field(default_factory=list)
    remarks: str = ""


class ShipmentList(Model):
    total: int
    items: list[ShipmentSummary]


# --------------------------------------------------------------------------- §6.10 chat

class ChatTurn(Model):
    role: Literal["user", "assistant"]
    text: str


class ChatContext(Model):
    screen: str | None = None
    shipment_id: str | None = None
    email_id: str | None = None
    action_id: str | None = None
    h: float | None = None


class ChatRequest(Model):
    question: str = Field(min_length=1)
    history: list[ChatTurn] = Field(default_factory=list)
    context: ChatContext | None = None


class ReplacedVersion(Model):
    doc_id: str
    value: str
    reason: str


class PlanRefs(Model):
    shipment_ids: list[str] = Field(default_factory=list)
    leg_ids: list[str] = Field(default_factory=list)
    action_ids: list[str] = Field(default_factory=list)


class ChatAnswer(Model):
    answer: str
    citations: list[Passage] = Field(default_factory=list)
    used_version: str | None = None
    replaced_versions: list[ReplacedVersion] = Field(default_factory=list)
    refused: bool = False
    refusal_reason: str | None = None
    reported_to_security: bool = False
    not_found: bool = False
    plan_refs: PlanRefs = Field(default_factory=PlanRefs)
    composed_by: DecidedBy


# --------------------------------------------------------------------------- §5.19 export, §6.14 changes

class ExportFile(Model):
    path: str
    rows: int | None = None
    hub_loss: int | None = None
    cancellations: int | None = None


class ExportResult(Model):
    files: list[ExportFile]
    plan_rev: int
    written_iso: str
    warnings: list[str] = Field(default_factory=list)


class Change(Model):
    rev: int
    kind: ChangeKind
    ids: list[str] = Field(default_factory=list)


class ChangeFeed(Model):
    rev: int
    changes: list[Change]
    full_reload: bool


# --------------------------------------------------------------------------- §5.22–5.24 releases, routing

class ReleasePath(Model):
    path: str


class RoutingItem(Model):
    routing_id: str
    action_id: str
    action_type: ActionType
    autonomy_level: Autonomy
    target: Person
    subject: str
    draft_message: str
    citations: list[Citation] = Field(default_factory=list)
    state: RoutingState
    created_rev: int
    accepted_by: str | None = None


class RoutingQueue(Model):
    rev: int
    items: list[RoutingItem]


class AckRequest(Model):
    state: Literal["handed_over", "failed"]
    channel: str = ""
    note: str = ""


class ResetResult(Model):
    rev: int
