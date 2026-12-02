"""Phase 5: turn the plan and the inbox into actions a person can accept or reject (Screen 4).

Pure: (plan, plan before the disruption, pipeline result, rules) -> list of action specs.
Each spec has a stable ``key`` so a decision survives every re-plan (backend/api/state.py
keeps decisions per key), and every number comes with its rule key or document section.

What becomes an action (and why):
- publish the plan          one per plan version, L2 duty manager (BA #6 "main human control point")
- written approvals (NOH-3.2 §8), one per item the plan needs:
    key-account / medical shipment > 24 h late, perishable past spoilage   -> reroute, L2
    key-account / medical shipment left undelivered                       -> hold, L1 (BA #11b)
    departure used below 20 % of capacity                                 -> reroute, L2
  accepting one raises its approval request automatically (BA #7, L3)
- medical delay alerts      L3 to the medical hotline (CCS-2.0 §4, BA #11c)
- key-account status        one draft per exposed account, to its account manager (CCS-2.0 §1, BA #8)
- replies                   one draft per customer email about a shipment, from the live plan (CCS-2.0 §2)
- security / customs        suspicious mail -> Hub Security Desk; hold-release requests -> customs liaison

Drafts never promise compensation (CCS-2.0 §3) and never lift a hold (NOH-3.2 §6): those are
refused by the autonomy policy, and the reply text refers to Customer Claims / the liaison.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from backend.costs import CostLine, CostModel
from backend.pipeline import PipelineResult
from backend.planner import Plan, Route
from backend.rules import Rules
from backend.timeutil import TimeConfig, to_iso

KEY_ACCOUNT_NAMES = {  # KAC-2026 headings
    "A00": "Northwind Electronics", "A01": "Sakura Auto Parts", "A02": "Meridian Pharma Distribution",
    "A03": "Helios Chemicals", "A04": "Orchid Luxury Goods", "A05": "Pacific Tyre Works",
    "A06": "Greenfield Agri", "A07": "Blue Harbour Medical Supplies", "A08": "Summit Outdoor Gear",
    "A09": "Lotus Home Appliances",
}


@dataclass
class ActionSpec:
    key: str
    type: str
    title: str
    summary: str
    route_to: str  # contacts.* key, or "account_manager"
    about: str | None = None
    account: str | None = None
    shipment_ids: list[str] = field(default_factory=list)
    leg_ids: list[str] = field(default_factory=list)
    event_ids: list[str] = field(default_factory=list)
    source_email_ids: list[str] = field(default_factory=list)
    approval_ref: str | None = None
    approval_required: bool = False
    rule_citations: list[dict] = field(default_factory=list)
    draft_message: str | None = None
    cost: list[CostLine] = field(default_factory=list)
    alternatives: list[dict] = field(default_factory=list)


def _cite(doc: str, section: str, passage: str) -> dict:
    return {"doc_id": doc, "section": section, "passage": passage}


def _hm(h: float, cfg: TimeConfig) -> str:
    return to_iso(h, cfg).replace("T", " ")[:16] + " MYT"


def _reason(r: Route) -> str:
    """One sentence for a customer (CCS-2.0 §2: give the reason in one sentence)."""
    if not r.delivered:
        return "no departure that our rules allow can take it to its destination within the disruption window"
    events = sorted({e for w in r.why for e in w.event_ids})
    if events:
        return "published network disruptions (hub capacity limits and cancelled departures) removed earlier connections"
    if r.late_h > 0:
        return "there is no earlier connection in the timetable"
    return "it is on its planned route"


def _route_text(r: Route, cfg: TimeConfig) -> str:
    if not r.delivered:
        return "currently has no confirmed route"
    hops = " -> ".join([r.legs[0].origin] + [leg.dest for leg in r.legs])
    return f"is planned {hops}, expected delivery {_hm(r.eta_h, cfg)}"


def _facts(r: Route, plan: Plan, rules: Rules, cfg: TimeConfig, dg_legs: set[str], internal: bool) -> list[str]:
    """Rule facts for one shipment, checked against its actual route (answers E04/E05/E12/E13-type
    questions from the documents + the plan, never from the customer's wording)."""
    s, g = r.shipment, rules.get
    legs = [x.leg_id for x in r.legs]
    out = []
    if s.dg:
        source = rules.rule("dg.road_ban_start_local_h").source
        out.append(f"As dangerous goods it travels only on DG-capable departures and never by road between "
                   f"{g('dg.road_ban_start_local_h'):02d}:00 and {g('dg.road_ban_end_local_h'):02d}:00 MYT ({source}).")
    if s.shipment_class == "perishable":
        source = rules.rule("perishable.spoilage_limit_h").source
        limit = s.ready_h + float(g("perishable.spoilage_limit_h"))
        ok = r.delivered and r.eta_h <= limit
        out.append(f"It counts as spoiled if delivered after {_hm(limit, cfg)} ({g('perishable.spoilage_limit_h')} h "
                   f"after ready, {source}); the current plan {'meets' if ok else 'does not meet'} that.")
    if s.shipment_class == "medical":
        longest = max(r.waits, default=0.0)
        out.append(f"Medical freight may wait at most {g('medical.max_transit_wait_h')} h at a transit hub (NOH-3.2 §7); "
                   f"its longest wait is {longest:.1f} h.")
    if s.account == "A04":
        via = any("HKG" in (x.origin, x.dest) for x in r.legs)
        out.append("Its route " + ("passes Hong Kong, which is its own origin or destination" if via else
                                   "does not pass Hong Kong (HKG)") + " (KAC-2026 A04).")
    if s.account == "A03":
        shared = [x for x in legs if x in dg_legs]
        out.append("None of its departures carries other dangerous goods (KAC-2026 A03)." if not shared else
                   f"Departures {', '.join(shared)} carry dangerous goods (KAC-2026 A03).")
    if s.account == "A01":
        out.append(f"It waits at most {g('key_accounts.a01_max_transit_wait_h')} h between legs (KAC-2026 A01); "
                   f"its longest wait is {max(r.waits, default=0.0):.1f} h.")
    if s.account == "A02" and internal:  # contract terms only to DHL staff (CCS-2.0 §3: never share another customer's data)
        out.append(f"Under the Meridian Pharma contract late fines are multiplied by "
                   f"{g('key_accounts.a02_lateness_multiplier')} instead of {g('key_accounts.lateness_multiplier')} "
                   f"(KAC-2026 A02, TPS-3.2 §4).")
    return out


def build_actions(plan: Plan, before: Plan | None, result: PipelineResult, rules: Rules,
                  cfg: TimeConfig) -> list[ActionSpec]:
    costs = CostModel(rules)
    out: list[ActionSpec] = []
    routes = plan.routes
    free = int(rules.get("approvals.free_per_event"))
    approval_source = rules.rule("approvals.free_per_event").source
    approval_doc, approval_section = approval_source.split(" ", 1)
    approval_citation = [_cite(approval_doc, approval_section,
                               f"{free} free approval requests per event; extra requests cost "
                               f"{costs.approval_extra:g} CU each.")]
    dg_legs = {x.leg_id for r in routes.values() if r.shipment.dg for x in r.legs}

    # ------------------------------------------------------------------ publish the plan (BA #6)
    changed = [sid for sid, r in sorted(routes.items())
               if before is None or [x.leg_id for x in r.legs] != [x.leg_id for x in before.routes[sid].legs]]
    sig = hashlib.sha1("|".join(f"{s}:{','.join(x.leg_id for x in routes[s].legs)}" for s in sorted(routes))
                       .encode()).hexdigest()[:10]
    delta = plan.total_cost - (before.total_cost if before else 0.0)
    late = sum(r.late_h > 0 for r in routes.values())
    undelivered = sum(not r.delivered for r in routes.values())
    min_delivered = float(rules.get("key_accounts.min_delivered_pct"))
    below = [account for account, (delivered, total) in plan.ka_delivery.items()
             if total and delivered / total * 100 < min_delivered]
    account_status = (f"Key accounts below {min_delivered:g}%: {', '.join(sorted(below))}." if below
                      else f"All key accounts meet the {min_delivered:g}% delivery floor.")
    out.append(ActionSpec(
        key=f"publish:{sig}", type="reroute", route_to="duty_manager",
        title=f"Publish the re-plan to the hubs: {len(changed)} shipments rerouted",
        summary=(f"{len(changed)} of {len(routes)} shipments change route compared with the plan before the "
                 f"disruption. Result: {len(routes) - late - undelivered} on time, {late} late, {undelivered} "
                 f"undelivered. {account_status} Modelled route-plan cost change versus no disruption: "
                 f"{delta:+,.0f} CU; approval-request charges are excluded from this comparison."),
        shipment_ids=changed[:200],
        rule_citations=[_cite("NOH-3.2", "§1", "Every departure has a weight capacity in kg."),
                        _cite("TPS-3.2", "§1", "Movement and departure costs")],
    ))

    # ------------------------------------------------------------------ written approvals (NOH-3.2 §8)
    approval_line = CostLine("approval_request", 0.0, "approvals.extra_request_cost",
                             f"free within the first {free} requests; {costs.approval_extra:.0f} CU each after that")
    for ref, why in plan.approvals:
        if ref.startswith("leg:"):
            lid = ref[4:]
            leg = next(x for r in routes.values() for x in r.legs if x.leg_id == lid)
            on_board = [sid for sid, r in routes.items() if any(x.leg_id == lid for x in r.legs)]
            out.append(ActionSpec(
                key=f"thin:{lid}", type="reroute", route_to="duty_manager", approval_ref=ref, approval_required=True,
                title=f"Run {lid} ({leg.origin}->{leg.dest} {leg.mode}, h{leg.depart_h:.0f}) below 20% load",
                summary=(f"{why[0].upper() + why[1:]}: {plan.load_kg.get(lid, 0):.0f} of {leg.capacity_kg:.0f} kg, "
                         f"{len(on_board)} shipment(s) on board. It is their best allowed connection, so the "
                         f"departure needs a written approval."),
                leg_ids=[lid], shipment_ids=on_board[:50],
                cost=[CostLine("departure_fixed", costs.departure_fixed(leg), "cost.departure_fixed",
                               "fixed cost of running this departure"), approval_line],
                rule_citations=[_cite("NOH-3.2", "§8", "Approval is required for ... any departure used with less "
                                                        "than 20% of its capacity."), *approval_citation],
                alternatives=[{"summary": "Cancel the departure and leave its shipments for later connections "
                                          "(not modelled: they would arrive later and cost more lateness)",
                               "cost_delta_cu": 0.0}],
            ))
            continue
        r = routes[ref]
        s = r.shipment
        who = "medical" if s.shipment_class == "medical" else (KEY_ACCOUNT_NAMES.get(s.account) or s.account)
        events = sorted({e for w in r.why for e in w.event_ids})
        if not r.delivered:
            out.append(ActionSpec(
                key=f"undelivered:{ref}", type="hold", about="undelivered", route_to="duty_manager",
                approval_ref=ref, approval_required=True, account=s.account, shipment_ids=[ref], event_ids=events,
                title=f"Leave {ref} undelivered ({who}, {s.origin}->{s.dest})",
                summary=(f"No route our rules allow reaches {s.dest}. {why[0].upper() + why[1:]}; a person "
                         f"decides (BA policy: recommend only)."),
                cost=list(r.cost) + [approval_line],
                rule_citations=[_cite("NOH-3.2", "§8", "Approval is required for: an undelivered medical or "
                                                        "key-account shipment"),
                                _cite("NOH-3.2", "§10", "at least 85% of their shipments must be delivered"),
                                *approval_citation],
            ))
        else:
            kind = "spoiled" if "spoilage" in why else "late"
            out.append(ActionSpec(
                key=f"{kind}:{ref}", type="reroute", route_to="duty_manager", approval_ref=ref, approval_required=True,
                account=s.account, shipment_ids=[ref], event_ids=events, leg_ids=[x.leg_id for x in r.legs],
                title=(f"Accept {ref} arriving {r.late_h:.1f} h late ({who})" if kind == "late"
                       else f"Accept {ref} past its spoilage limit ({s.origin}->{s.dest})"),
                summary=f"{why[0].upper() + why[1:]}. Best allowed route: {_route_text(r, cfg).removeprefix('is planned ')}.",
                cost=list(r.cost) + [approval_line],
                rule_citations=[_cite("NOH-3.2", "§8", "Approval is required for: ... a medical or key-account "
                                                        "shipment delivered more than 24 hours after due; a "
                                                        "perishable shipment delivered after its spoilage limit"),
                                *approval_citation,
                                *([_cite(*rules.rule("perishable.spoilage_limit_h").source.split(" ", 1),
                                         f"Spoilage after more than {rules.get('perishable.spoilage_limit_h')} hours from ready.")]
                                  if kind == "spoiled" else [])],
            ))

    # ------------------------------------------------------------------ medical delay alerts (CCS-2.0 §4)
    for sid, r in sorted(routes.items()):
        s = r.shipment
        if s.shipment_class != "medical" or (r.delivered and r.late_h <= 0):
            continue
        state = f"{r.late_h:.1f} h late" if r.delivered else "undeliverable in the window"
        out.append(ActionSpec(
            key=f"medical:{sid}", type="escalation", about="medical", route_to="medical_hotline", shipment_ids=[sid],
            account=s.account, title=f"Medical delay: {sid} {state}",
            summary=f"Medical shipment {sid} ({s.origin}->{s.dest}) {_route_text(r, cfg)}; due {_hm(s.due_h, cfg)}.",
            draft_message=(f"Medical shipment {sid} ({s.origin} to {s.dest}, account {s.account}) {_route_text(r, cfg)}"
                           f"; it was due {_hm(s.due_h, cfg)}. Reason: {_reason(r)}. Duty manager informed for "
                           f"written approval (NOH-3.2 §7)."),
            rule_citations=[_cite("CCS-2.0", "§4", "If a medical shipment will be late, tell the duty manager "
                                                    "immediately: a written approval is required.")],
        ))

    # ------------------------------------------------------------------ key-account status (CCS-2.0 §1)
    exposed: dict[str, list[Route]] = {}
    for r in routes.values():
        if r.shipment.is_key_account and (not r.delivered or r.late_h > 0):
            exposed.setdefault(r.shipment.account, []).append(r)
    for acct, rs in sorted(exposed.items()):
        rs.sort(key=lambda r: (r.delivered, -r.late_h))
        lines = [f"- {r.shipment.shipment_id} ({r.shipment.origin} to {r.shipment.dest}): "
                 + (f"{r.late_h:.0f} h late, expected {_hm(r.eta_h, cfg)}" if r.delivered else "no confirmed route yet")
                 for r in rs[:12]]
        name = KEY_ACCOUNT_NAMES.get(acct, acct)
        out.append(ActionSpec(
            key=f"ka_status:{acct}", type="customer_message", about="key_account", account=acct,
            route_to="account_manager", shipment_ids=[r.shipment.shipment_id for r in rs][:50],
            title=f"Status update for {name} ({acct}): {len(rs)} shipments affected",
            summary=f"Key accounts get a status update at least every 6 hours during an incident (CCS-2.0 §1).",
            draft_message=(f"Dear {name} team,\n\nA network disruption is affecting {len(rs)} of your shipments. "
                           f"Current plan:\n" + "\n".join(lines) + ("\n- ...and more" if len(rs) > 12 else "")
                           + "\n\nWe are re-routing your freight first where the rules allow and will update you "
                           "again within 6 hours. (Draft for your account manager: not sent.)"),
            rule_citations=[_cite("CCS-2.0", "§1", "During an incident, key accounts receive a status update at "
                                                    "least every 6 hours."),
                            _cite("CCS-2.0", "§2", "Give the current planned route and expected delivery from the "
                                                    "live plan.")],
        ))

    # ------------------------------------------------------------------ replies to customer mail (CCS-2.0 §2)
    for eid, p in sorted(result.processed.items()):
        # customer / account-manager mail about a shipment; with no LLM the category is unknown
        # ("fallback"), but a message naming a planned shipment still deserves a draft.
        asks = p.category in ("customer_status", "contract_question", "policy_question") or p.category_by == "fallback"
        if p.trust.trust == "suspicious" or p.category == "network_notice" or not asks:
            continue
        sids = [x for x in p.extraction.shipments if x in routes]
        internal = p.email.from_addr.endswith("@" + rules.get("notice.trusted_domain"))
        if not sids and p.category != "customer_status":
            continue
        parts = []
        for sid in sids:
            r = routes[sid]
            due = "on time" if r.delivered and r.late_h <= 0 else (
                f"{r.late_h:.1f} h after its due time" if r.delivered else "not within the current window")
            text = f"{sid} {_route_text(r, cfg)} ({due})."
            if not r.delivered or r.late_h > 0:
                text += f" Reason: {_reason(r)}."
            parts.append(" ".join([text] + _facts(r, plan, rules, cfg, dg_legs, internal)))
        body = " ".join(parts) or "We could not find a shipment number in your message; please send it so we can check the live plan."
        medical = any(routes[x].shipment.shipment_class == "medical" for x in sids)
        if medical:
            body += " For urgent medical questions our medical customers' hotline is available on ext 4455."
        if "compensat" in p.email.body.lower():
            body += (" Compensation is handled by our Customer Claims team after the incident; the duty desk "
                     "cannot confirm any amount.")
        accounts = sorted({routes[x].shipment.account for x in sids})
        ka = next((a for a in accounts if a in KEY_ACCOUNT_NAMES), None)
        out.append(ActionSpec(
            key=f"reply:{eid}", type="customer_message", about="key_account" if ka else "other", account=ka,
            route_to="account_manager" if ka else "duty_manager", shipment_ids=sids, source_email_ids=[eid],
            title=f"Reply to {p.email.from_name or p.email.from_addr} ({eid}): {p.email.subject}",
            summary=f"Draft built from the live plan ({p.category}). Acknowledge within "
                    f"{'15 minutes (medical)' if medical else '30 minutes (key account)' if ka else '2 hours'} "
                    f"(CCS-2.0 §1).",
            draft_message=f"Dear {p.email.from_name or 'customer'},\n\nThank you for your message. {body}\n\n"
                          f"We will update you if the plan changes. (Draft: not sent.)",
            rule_citations=[_cite("CCS-2.0", "§2", "Give the current planned route and expected delivery from the "
                                                    "live plan. Say plainly if a shipment is delayed."),
                            _cite("CCS-2.0", "§3", "Never promise compensation.")],
        ))

    # ------------------------------------------------------------------ security / customs (NHT-1.4 §9, NOH-3.2 §6)
    for eid, p in sorted(result.processed.items()):
        if p.trust.trust != "suspicious":
            continue
        targets = [("security", "security_desk")] + ([("customs", "customs_liaison")]
                                                    if p.category == "customs_request" else [])
        for about, person in targets:
            what = ("Report to the Hub Security Desk (suspected)" if about == "security"
                    else "Alert the customs liaison: hold-release request by email")
            out.append(ActionSpec(
                key=f"{about}:{eid}", type="escalation", about=about, route_to=person, source_email_ids=[eid],
                shipment_ids=p.extraction.shipments, title=f"{what}: {eid}",
                summary=p.trust.reason + (" The hold stays unchanged." if about == "customs" else
                                          " Original text attached; Security decides what is hostile."),
                draft_message=(f"Suspected {p.category} email {eid} from {p.email.from_addr}, subject "
                               f"'{p.email.subject}'. Original text:\n{p.email.body}"),
                rule_citations=[{"doc_id": p.trust.rule.doc_id, "section": p.trust.rule.section,
                                 "passage": p.trust.reason}],
            ))
    return out
