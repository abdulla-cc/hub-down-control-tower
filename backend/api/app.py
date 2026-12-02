"""FastAPI app: every endpoint of docs/INTERFACE_CONTRACT.md §4, under /api/v1.

Phase 2 = the skeleton: real data where it is cheap (meta, clock, changes, emails' headers,
shipments' static fields, actions/budget/routing state machine) and placeholders elsewhere,
listed in /health.placeholders. Response shapes are final: later phases change values,
not shapes. Start: ``python -m backend`` → http://localhost:8000/docs
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.api import models as m
from backend.api.state import PLACEHOLDER_ENDPOINTS, AppState, Conflict, NotFound
from backend.release import ReleaseError
from backend.rules import RulesError
from backend.loader import DataError
from backend.autonomy import load_autonomy
from backend.costs import CostModel
from backend.emails import EmailParseError
from backend.llm import get_llm
from backend.loader import DATA_DIR, load_network
from backend.rules import REPO_ROOT, load_rules
from backend.timeutil import to_iso

API_PREFIX = "/api/v1"
DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]  # React + Vite dev server (contract §2)
OUTPUTS_DIR = REPO_ROOT / "outputs"
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"

ENUMS = {
    "email_category": list(m.Category.__args__), "trust": list(m.Trust.__args__),
    "urgency": list(m.Urgency.__args__), "email_flags": list(m.EmailFlag.__args__),
    "event_status": list(m.EventStatus.__args__), "event_change": list(m.EventChangeKind.__args__),
    "shipment_status": list(m.ShipmentStatus.__args__), "action_type": list(m.ActionType.__args__),
    "autonomy_level": list(m.Autonomy.__args__), "cost_component": list(m.CostComponent.__args__),
    "change_kind": list(m.ChangeKind.__args__), "decided_by": list(m.DecidedBy.__args__),
}
KEY_ACCOUNT_NAMES = {  # KAC-2026 headings
    "A00": "Northwind Electronics", "A01": "Sakura Auto Parts", "A02": "Meridian Pharma Distribution",
    "A03": "Helios Chemicals", "A04": "Orchid Luxury Goods", "A05": "Pacific Tyre Works",
    "A06": "Greenfield Agri", "A07": "Blue Harbour Medical Supplies", "A08": "Summit Outdoor Gear",
    "A09": "Lotus Home Appliances",
}


def _err(status: int, code: str, message: str, **details) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, "details": details})


def create_app(data_dir: Path = DATA_DIR, outputs_dir: Path = OUTPUTS_DIR, now=None, llm=None,
               serve_frontend: bool = True) -> FastAPI:
    rules = load_rules()
    llm = llm if llm is not None else get_llm()  # from .env / environment; off without a key
    state = AppState(rules=rules, network=load_network(data_dir, rules), policy=load_autonomy(rules), llm=llm,
                     inbox_dir=data_dir / "inbox", **({"now": now} if now else {}))

    app = FastAPI(title="Hub Down Control Tower API", version="0.3",
                  description="Contract: docs/INTERFACE_CONTRACT.md")
    app.state.tower = state
    app.add_middleware(CORSMiddleware, allow_origins=DEV_ORIGINS, allow_methods=["*"], allow_headers=["*"],
                       expose_headers=["Content-Disposition", "X-Plan-Revision"])

    # ------------------------------------------------------------------ error envelope (contract §2)
    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException):
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            body = exc.detail
        else:
            code = {404: "not_found", 405: "bad_request", 501: "not_implemented"}.get(exc.status_code, "bad_request")
            body = {"code": code, "message": str(exc.detail), "details": {}}
        return JSONResponse(status_code=exc.status_code, content={"error": body})

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        errors = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse(status_code=400, content={"error": {
            "code": "bad_request", "message": "Invalid request", "details": {"errors": errors}}})

    api = APIRouter(prefix=API_PREFIX)
    errors = {"model": m.ErrorEnvelope}

    # ------------------------------------------------------------------ 5.1 / 5.2
    @api.get("/health", response_model=m.Health)
    def health():
        return m.Health(status="ok", rev=state.rev, clock_h=round(state.clock_hour(), 2), data_loaded=True,
                        rules_version=state.rules_at(state.clock_hour()).version, llm=m.LlmStatus(provider=llm.provider, available=llm.available),
                        placeholders=PLACEHOLDER_ENDPOINTS)

    @api.get("/meta", response_model=m.Meta)
    def meta():
        net = state.network
        managers = state.rules.get("contacts.account_managers")
        return m.Meta(
            hubs=[m.HubInfo(code=h.code, name=h.name, also_called=h.also_called,
                            local_time_label=h.local_time_label, utc_offset=h.utc_offset_h) for h in net.hubs.values()],
            corridors=[m.CorridorInfo(corridor=c.name, city_pairs=[f"{a}-{b}" for a, b in c.city_pairs])
                       for c in net.corridors],
            key_accounts=[m.KeyAccountInfo(account=a, name=KEY_ACCOUNT_NAMES.get(a), account_manager=managers[a])
                          for a in state.rules.get("key_accounts.ids")],
            enums=ENUMS,
            window=m.Window(start_iso=to_iso(0, state.cfg), end_iso=to_iso(state.max_h, state.cfg), max_h=state.max_h),
            rules_version=state.rules_at(state.clock_hour()).version,
        )

    # ------------------------------------------------------------------ 5.3 clock
    @api.get("/clock", response_model=m.Clock)
    def get_clock():
        return state.clock_model()

    @api.post("/clock", response_model=m.Clock, responses={400: errors})
    def post_clock(upd: m.ClockUpdate):
        try:
            return state.set_clock(upd)
        except ValueError as e:
            raise _err(400, "bad_request", str(e))

    # ------------------------------------------------------------------ 5.4–5.7 emails and jobs
    @api.get("/emails", response_model=m.EmailList, responses={400: errors})
    def list_emails(until_h: float | None = None, category: list[m.Category] = Query(default=[]),
                    trust: list[m.Trust] = Query(default=[]), hub: str | None = None, account: str | None = None,
                    shipment: str | None = None, q: str | None = None, source: m.EmailSource | None = None,
                    needs_review: bool | None = None, limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
        cutoff = state.clock_hour() if until_h is None else until_h
        items = []
        for e in sorted(state.emails.values(), key=lambda e: (e.published_h, e.email_id)):
            if e.source != "dropin" and e.published_h > cutoff + 1e-9:
                continue
            s = state.email_model(e, with_body=False)
            t = s.tag
            if (category and t.category not in category) or (trust and t.trust not in trust):
                continue
            if source and e.source != source or (needs_review is not None and t.needs_review != needs_review):
                continue
            if hub and hub not in t.entities.hubs or account and account not in t.entities.accounts:
                continue
            if shipment and shipment not in t.entities.shipments:
                continue
            if q and q.lower() not in f"{e.subject} {e.from_name} {e.from_addr} {e.body}".lower():
                continue
            items.append(s)
        return m.EmailList(total=len(items), items=items[offset:offset + limit])

    @api.get("/emails/{email_id}", response_model=m.EmailDetail, responses={404: errors})
    def email_detail(email_id: str):
        try:
            e = state.get_email(email_id)
        except NotFound as ex:
            raise _err(404, "not_found", str(ex), email_id=email_id)
        trace = state.trace_for(e)
        related = [ev for ev in state.events if any(h.email_id == email_id for h in ev.history)]
        acts = [m.ActionSummary(action_id=a.action_id, type=a.type, state=a.state, title=a.title)
                for a in state.actions.values() if email_id in a.source_email_ids]
        return m.EmailDetail(email=state.email_model(e, with_body=True), trace=trace,
                             related_events=related, related_actions=acts)

    @api.post("/emails/ingest", response_model=m.IngestResponse, status_code=202,
              responses={400: errors, 415: errors, 422: errors})
    async def ingest(request: Request):
        ctype = request.headers.get("content-type", "")
        raws: list[tuple[bytes | str, str | None]] = []
        if ctype.startswith("multipart/form-data"):
            form = await request.form()
            files = [f for f in form.getlist("file") if isinstance(f, UploadFile) or hasattr(f, "read")]
            if not files:
                raise _err(400, "bad_request", "multipart upload needs one or more 'file' fields")
            for f in files:
                if not (f.filename or "").lower().endswith(".eml"):
                    raise _err(415, "unsupported_media", f"{f.filename}: only .eml files", filename=f.filename)
                raws.append((await f.read(), f.filename))
        elif ctype.startswith("application/json"):
            try:
                body = m.IngestRaw.model_validate(await request.json())
            except Exception:
                raise _err(400, "bad_request", "JSON body must be {\"raw\": ...} or {\"raws\": [...]}")
            texts = ([body.raw] if body.raw else []) + (body.raws or [])
            if not texts:
                raise _err(400, "bad_request", "no email text given")
            raws = [(t, None) for t in texts]
        else:
            raise _err(415, "unsupported_media", "use multipart/form-data (.eml) or application/json (raw text)")
        try:
            return state.ingest(raws)
        except EmailParseError as e:
            raise _err(422, "parse_failed", str(e))

    @api.get("/jobs/{job_id}", response_model=m.Job, responses={404: errors})
    def job(job_id: str):
        if job_id not in state.jobs:
            raise _err(404, "not_found", f"Job {job_id} does not exist", job_id=job_id)
        return state.jobs[job_id]

    # ------------------------------------------------------------------ 5.8–5.10 network
    @api.get("/network", response_model=m.NetworkState, responses={400: errors})
    def network(h: float | None = None):
        h = state.clock_hour() if h is None else h
        if not 0 <= h <= state.max_h:
            raise _err(400, "bad_request", f"h must be within 0-{state.max_h:g}")
        return state.network_at(h)

    @api.get("/events", response_model=m.EventList)
    def events(status: list[m.EventStatus] = Query(default=[]), kind: str | None = None,
               hub: str | None = None, email_id: str | None = None):
        items = [ev for ev in state.events
                 if (not status or ev.status in status) and (not kind or ev.kind == kind)
                 and (not hub or hub in (ev.hub, ev.origin, ev.dest))
                 and (not email_id or any(x.email_id == email_id for x in ev.history))]
        return m.EventList(total=len(items), items=items)

    @api.get("/impact", response_model=m.Impact)
    def impact(h: float | None = None):
        """Impact as seen at hour h (contract §5.10): the shipments that have entered the network
        by h (ready by h), the departures that have left by h and their approvals. No h, or the
        end of the window, = the whole plan."""
        plan = state.plan_at(h)
        if h is not None and not 0 <= h <= state.max_h:
            raise _err(400, "bad_request", f"h must be within 0-{state.max_h:g}")
        whole = h is None or h >= state.max_h
        routes = [r for r in plan.routes.values() if whole or r.shipment.ready_h <= h]
        ids = {r.shipment.shipment_id for r in routes}
        legs = state.network.legs
        fixed = {lid: c for lid, c in plan.fixed_cost.items() if whole or (lid in legs and legs[lid].depart_h <= h)}
        approvals = [a for a, _ in plan.approvals
                     if whole or a in ids or (a.startswith("leg:") and a[4:] in fixed)]
        ka_delivery: dict[str, list[int]] = {}
        if whole:
            ka_delivery = {a: list(v) for a, v in plan.ka_delivery.items()}
        else:
            for acct in plan.ka_delivery:
                mine = [r for r in routes if r.shipment.account == acct]
                ka_delivery[acct] = [sum(r.delivered for r in mine), len(mine)]
        managers = state.rules.get("contacts.account_managers")
        min_pct = float(state.rules.get("key_accounts.min_delivered_pct"))
        kas = []
        for acct, (delivered, total) in ka_delivery.items():
            mine = [r for r in routes if r.shipment.account == acct]
            pct = round(100.0 * delivered / total, 1) if total else 100.0
            kas.append(m.KeyAccountExposure(account=acct, name=KEY_ACCOUNT_NAMES.get(acct), account_manager=managers[acct],
                                            shipments=total, delivered=delivered, delivered_pct=pct, min_pct=min_pct,
                                            below_min=pct < min_pct, late=sum(r.late_h > 0 for r in mine),
                                            undelivered=total - delivered))
        risky = sorted((r for r in routes if state.status_of(r) != "on_time"),
                       key=lambda r: (state.status_of(r) == "late", -r.total))[:200]
        at_risk = [m.AtRisk(shipment_id=r.shipment.shipment_id, account=r.shipment.account,
                            **{"class": r.shipment.shipment_class}, tier=r.shipment.tier, status=state.status_of(r),
                            late_h=round(r.late_h, 2), reason=r.why[-1].text if r.why else "",
                            event_ids=sorted({e for w in r.why for e in w.event_ids})) for r in risky]
        by_comp: dict[str, float] = {}
        for r in routes:
            for c in r.cost:
                by_comp[c.component] = by_comp.get(c.component, 0.0) + c.amount
        by_comp["departure_fixed"] = sum(fixed.values())
        extra, _missing = CostModel(state.rules_at(h)).approvals_cost(len(approvals))
        by_comp["approval_request"] = extra
        keys = {"movement": "cost.movement_per_kg", "departure_fixed": "cost.departure_fixed",
                "lateness": "lateness.rate_per_h", "contract_breach": "breach.fixed_cost", "storage": "storage.free_h",
                "undelivered": "undelivered.extra_cost", "spoilage": "perishable.spoilage_fixed_cost",
                "approval_request": "approvals.extra_request_cost"}
        lines = [m.CostLine(component=k, amount_cu=round(v, 2), rule_key=keys.get(k, k)) for k, v in by_comp.items() if v]
        statuses = [state.status_of(r) for r in routes]
        return m.Impact(at_risk=at_risk, key_accounts=kas,
                        service=m.Service(shipments=len(routes), on_time=statuses.count("on_time"),
                                          late=statuses.count("late"), undelivered=statuses.count("undelivered"),
                                          on_hold=statuses.count("on_hold")),
                        cost=m.Cost(total_cu=round(sum(x.amount_cu for x in lines), 2), breakdown=lines),
                        plan_rev=state.plan_rev)

    # ------------------------------------------------------------------ 5.11–5.15 actions
    @api.get("/actions", response_model=m.ActionList)
    def actions(state_: list[m.ActionState] = Query(default=[], alias="state"),
                type: list[m.ActionType] = Query(default=[]), account: str | None = None,
                shipment: str | None = None, limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
        items = [a for a in state.actions.values()
                 if (not state_ or a.state in state_) and (not type or a.type in type)
                 and (not account or any(state.network.shipments[x].account == account for x in a.shipment_ids
                                         if x in state.network.shipments))
                 and (not shipment or shipment in a.shipment_ids)]
        return m.ActionList(total=len(items), items=items[offset:offset + limit], budget=state.budget())

    @api.get("/actions/{action_id}", response_model=m.Action, responses={404: errors})
    def action(action_id: str):
        try:
            return state.get_action(action_id)
        except NotFound as e:
            raise _err(404, "not_found", str(e), action_id=action_id)

    @api.post("/actions/{action_id}/accept", response_model=m.DecisionResponse, responses={404: errors, 409: errors})
    def accept(action_id: str, body: m.AcceptRequest):
        try:
            a, rid = state.accept(action_id, body.by)
        except NotFound as e:
            raise _err(404, "not_found", str(e), action_id=action_id)
        except Conflict as e:
            raise _err(409, "conflict", str(e), action_id=action_id)
        return m.DecisionResponse(action=a, budget=state.budget(), routing_id=rid, rev=state.rev)

    @api.post("/actions/{action_id}/reject", response_model=m.DecisionResponse,
              responses={400: errors, 404: errors, 409: errors})
    def reject(action_id: str, body: m.RejectRequest):
        try:
            a = state.reject(action_id, body.by, body.reason)
        except NotFound as e:
            raise _err(404, "not_found", str(e), action_id=action_id)
        except Conflict as e:
            raise _err(409, "conflict", str(e), action_id=action_id)
        return m.DecisionResponse(action=a, budget=state.budget(), routing_id=None, rev=state.rev)

    @api.get("/approvals/budget", response_model=m.ApprovalsBudget)
    def budget():
        return state.budget()

    # ------------------------------------------------------------------ 5.16–5.17 shipments
    def current_shipments():
        hour = state.clock_hour()
        network = state.base_network if state.release_digest and hour < 5 else state.network
        return network, state.plan_at(hour)

    def ship_fields(s) -> dict:
        _, plan = current_shipments()
        r = plan.routes[s.shipment_id]
        status = state.status_of(r)
        flags = ["remarks_injection"] if "ignore" in s.remarks.lower() and "restriction" in s.remarks.lower() else []
        return dict(shipment_id=s.shipment_id, origin=s.origin, dest=s.dest, weight_kg=round(s.weight_kg, 2),
                    tier=s.tier, **{"class": s.shipment_class}, account=s.account, is_key_account=s.is_key_account,
                    dg=s.dg, cold=s.cold, ready_h=s.ready_h, ready_iso=to_iso(s.ready_h, state.cfg),
                    due_h=s.due_h, due_iso=to_iso(s.due_h, state.cfg), hold_until_h=s.hold_until_h,
                    status=status, at_risk=status in ("late", "undelivered", "on_hold"),
                    eta_h=r.eta_h, eta_iso=to_iso(r.eta_h, state.cfg) if r.eta_h is not None else None,
                    late_h=round(r.late_h, 2), flags=flags)

    def cost_model(lines) -> m.Cost:
        return m.Cost(total_cu=round(sum(c.amount for c in lines), 2),
                      breakdown=[m.CostLine(component=c.component, amount_cu=round(c.amount, 2), rule_key=c.rule_key,
                                            note=c.note) for c in lines])

    @api.get("/shipments", response_model=m.ShipmentList)
    def shipments(q: str | None = None, account: str | None = None, hub: str | None = None,
                  status: list[m.ShipmentStatus] = Query(default=[]), class_: str | None = Query(None, alias="class"),
                  tier: str | None = None, key_account: bool | None = None,
                  limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
        network, plan = current_shipments()
        def via(s):
            return {leg.origin for leg in plan.routes[s.shipment_id].legs} | {s.origin, s.dest}
        items = [s for s in network.shipments.values()
                 if (not q or s.shipment_id.upper().startswith(q.upper()))
                 and (not account or s.account == account) and (not hub or hub in via(s))
                 and (not class_ or s.shipment_class == class_) and (not tier or s.tier == tier)
                 and (key_account is None or s.is_key_account == key_account)
                 and (not status or state.status_of(plan.routes[s.shipment_id]) in status)]
        return m.ShipmentList(total=len(items),
                              items=[m.ShipmentSummary(**ship_fields(s)) for s in items[offset:offset + limit]])

    @api.get("/shipments/{shipment_id}", response_model=m.Shipment, responses={404: errors})
    def shipment(shipment_id: str):
        network, plan = current_shipments()
        s = network.shipments.get(shipment_id)
        if s is None:
            rejected = next((d for d in network.report.rejected if d.shipment_id == shipment_id), None)
            msg = (f"Shipment {shipment_id} is not in the plan: row rejected ({rejected.reason})" if rejected
                   else f"Shipment {shipment_id} does not exist")
            raise _err(404, "not_found", msg, shipment_id=shipment_id)
        r = plan.routes[shipment_id]
        route = []
        prev = None
        for i, leg in enumerate(r.legs, start=1):
            wait = leg.depart_h - (prev.arrive_h if prev else r.start_h)
            route.append(m.RouteLeg(step=i, leg_id=leg.leg_id, origin=leg.origin, dest=leg.dest, mode=leg.mode,
                                    depart_h=leg.depart_h, arrive_h=leg.arrive_h, wait_before_h=round(wait, 2),
                                    load_kg=round(plan.load_kg.get(leg.leg_id, 0.0), 1),
                                    capacity_kg=round(leg.capacity_kg, 1)))
            prev = leg
        why = [m.Reason(text=w.text, rule_key=w.rule_key, event_ids=w.event_ids,
                        citation=m.Citation(doc_id=w.doc_id, section=w.section) if w.doc_id else None) for w in r.why]
        return m.Shipment(**ship_fields(s), route=route, cost=cost_model(r.cost), why=why, remarks=s.remarks,
                          approvals_required=[reason for ref, reason in plan.approvals if ref == shipment_id],
                          action_ids=[a.action_id for a in state.actions.values() if shipment_id in a.shipment_ids])

    # ------------------------------------------------------------------ 5.18 chat
    @api.post("/chat", response_model=m.ChatAnswer, responses={400: errors})
    def chat(req: m.ChatRequest):
        ctx = req.context or m.ChatContext()
        ans = state.tower(ctx.h if ctx.h is not None else state.clock_hour()).ask(
            req.question, context_shipment=ctx.shipment_id, context_email=ctx.email_id)
        if ans.reported_to_security:
            state.report_chat(req.question, ans.refusal_reason or "hostile instruction in a chat question")
        return m.ChatAnswer(
            answer=ans.answer,
            citations=[m.Passage(doc_id=c.doc_id, section=c.section, email_id=c.email_id, passage=c.text,
                                 score=round(c.score, 3)) for c in ans.citations],
            used_version=ans.used_version,
            replaced_versions=[m.ReplacedVersion(**r) for r in ans.replaced_versions],
            refused=ans.refused, refusal_reason=ans.refusal_reason, reported_to_security=ans.reported_to_security,
            not_found=ans.not_found,
            plan_refs=m.PlanRefs(shipment_ids=ans.shipment_ids, leg_ids=ans.leg_ids,
                                 action_ids=[x.action_id for x in state.actions.values()
                                             if set(ans.shipment_ids) & set(x.shipment_ids)][:20]),
            composed_by=ans.composed_by,
        )

    # ------------------------------------------------------------------ 5.19 export
    @api.post("/export", response_model=m.ExportResult)
    def export():
        """The three graded files (CLAUDE.md "Required export"), from the current plan and every
        ingested email, whatever the replay clock says (contract §5.19)."""
        outputs_dir.mkdir(parents=True, exist_ok=True)
        plan = state.plan
        rows = [(sid, i, leg.leg_id) for sid, r in sorted(plan.routes.items()) for i, leg in enumerate(r.legs, start=1)]
        with (outputs_dir / "plan.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["shipment_id", "step", "leg_id"])
            w.writerows(rows)
        refs = [ref for ref, _ in plan.approvals]
        (outputs_dir / "approvals.csv").write_text("".join(x + "\n" for x in refs), encoding="utf-8")
        ev = state.events_json()
        (outputs_dir / "events.json").write_text(json.dumps(ev, indent=2), encoding="utf-8")
        return m.ExportResult(
            files=[m.ExportFile(path="outputs/plan.csv", rows=len(rows)),
                   m.ExportFile(path="outputs/approvals.csv", rows=len(refs)),
                   m.ExportFile(path="outputs/events.json", hub_loss=len(ev["hub_loss"]),
                                cancellations=len(ev["cancellations"]))],
            plan_rev=state.plan_rev, written_iso=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            warnings=[],
        )

    @api.post("/export/download")
    def download_export():
        """Generate a fresh export and return its three files in one browser download."""
        with state.lock:
            result = export()
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for name in ("plan.csv", "approvals.csv", "events.json"):
                    archive.write(outputs_dir / name, arcname=name)
        return Response(content=buffer.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="control-tower-export.zip"',
            "X-Plan-Revision": str(result.plan_rev),
        })

    # ------------------------------------------------------------------ 5.20–5.22 changes, stream, releases
    @api.get("/changes", response_model=m.ChangeFeed)
    def changes(since_rev: int = Query(0, ge=0)):
        return state.changes_since(since_rev)

    @api.get("/stream", responses={501: errors})
    def stream():
        raise _err(501, "not_implemented", "SSE is optional; poll GET /changes (contract §5.20)")

    @api.get("/releases")
    def release_status():
        job = state.jobs.get(state.release_job_id) if state.release_job_id else None
        return {"applied": job is not None, "source": "PUM-4" if job else None,
                "effective_h": 5 if job else None, "result": job.result if job else None}

    @api.post("/releases", status_code=202, responses={409: errors, 415: errors, 422: errors})
    async def releases(request: Request):
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("multipart/form-data"):
            upload = (await request.form()).get("file")
            if not upload or not hasattr(upload, "read") or not (upload.filename or "").lower().endswith(".zip"):
                raise _err(415, "unsupported_media", "multipart field 'file' must be a ZIP archive")
            raw = await upload.read()
        elif ctype.startswith("application/json"):
            try:
                path = Path(m.ReleasePath.model_validate(await request.json()).path)
                raw = path.read_bytes()
            except (ValueError, OSError) as exc:
                raise _err(422, "parse_failed", f"Could not read release path: {exc}")
        else:
            raise _err(415, "unsupported_media", "use multipart/form-data ZIP or JSON {path}")
        if len(raw) > 10_000_000:
            raise _err(422, "parse_failed", "release archive exceeds 10 MB")
        try:
            job = state.apply_release(raw)
        except Conflict as exc:
            raise _err(409, "conflict", str(exc))
        except (ReleaseError, EmailParseError, DataError, RulesError, UnicodeError, ValueError) as exc:
            raise _err(422, "parse_failed", str(exc))
        return {"job_id": job.job_id}

    # ------------------------------------------------------------------ 5.23–5.25 routing, reset
    @api.get("/routing/queue", response_model=m.RoutingQueue)
    def routing_queue(since_rev: int = Query(0, ge=0), state_: m.RoutingState | None = Query(None, alias="state")):
        items = [r for r in state.routing.values()
                 if r.created_rev > since_rev and (state_ is None or r.state == state_)]
        return m.RoutingQueue(rev=state.rev, items=items)

    @api.post("/routing/{routing_id}/ack", response_model=m.RoutingItem, responses={404: errors, 409: errors})
    def routing_ack(routing_id: str, body: m.AckRequest):
        try:
            return state.ack(routing_id, body)
        except NotFound as e:
            raise _err(404, "not_found", str(e), routing_id=routing_id)
        except Conflict as e:
            raise _err(409, "conflict", str(e), routing_id=routing_id)

    @api.post("/admin/reset", response_model=m.ResetResult)
    def reset():
        return m.ResetResult(rev=state.reset())

    app.include_router(api)

    # Hand-in: serve the built React app at "/" (contract §2), after the API routes.
    if serve_frontend and FRONTEND_DIST.is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
    return app
