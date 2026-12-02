"""Phase 4: the planning engine (Team Handbook §5) - greedy, priority-ordered, explainable.

How it decides (defend this to the jury):
1. Order: medical first (NOH-3.2 §7 "handled ahead of other cargo"), then the shipments whose
   lateness costs most per hour (TPS-3.2 §2 rate x §4 multipliers: key accounts, A02 x3, DG),
   then earliest due. Scarce capacity goes to whoever is most expensive or urgent to delay.
2. Route: for each shipment, search every path of up to ``planner.max_legs`` legs, taking on
   each lane the earliest departure that is allowed (every lane has a fixed travel time, so it
   arrives first). The cheapest complete path wins: movement + the fixed cost of any departure
   it would open (TPS-3.2 §1) + storage + lateness + breach + spoilage (backend/costs.py).
   Measured on hour-0 data: also trying the earliest departure that already carries freight
   saved fixed costs but packed early departures full, and cost 52k CU more in total.
3. Hard rules decide which departures are allowed at all (each refusal is recorded and shown
   as the shipment's "why"): cancellations (NOH §3), capacity and hub starts (§1),
   connections (§2), DG (§4), cold chain (§5), customs holds (§6), medical wait (§7),
   A01 wait, A03 no DG on board, A04 no HKG (KAC-2026).
4. A shipment with no allowed path stays undelivered (and needs an approval when it is
   medical or a key account, NOH §8). Every allowed path is used: customers were promised
   delivery, and key accounts need >= 85 % delivered.

Assumptions we log for the BA:
- the hub start limit counts every shipment departing a hub in a clock hour, at its origin
  and when it transits (NOH §1 says "start", not "originate")
- a delivery that lands after h96 still counts as delivered (the legs exist in legs.csv)
"""

from __future__ import annotations

import bisect
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from backend.costs import CostLine, CostModel
from backend.events import Event
from backend.loader import Leg, Network, Shipment
from backend.rules import Rules


@dataclass
class Reason:
    text: str
    rule_key: str | None = None
    doc_id: str | None = None
    section: str | None = None
    event_ids: list[str] = field(default_factory=list)


@dataclass
class Route:
    shipment: Shipment
    legs: list[Leg]
    start_h: float  # earliest the shipment may leave its origin (ready, or the customs hold)
    cost: list[CostLine]
    why: list[Reason]

    @property
    def delivered(self) -> bool:
        return bool(self.legs)

    @property
    def eta_h(self) -> float | None:
        return self.legs[-1].arrive_h if self.legs else None

    @property
    def late_h(self) -> float:
        return max(self.legs[-1].arrive_h - self.shipment.due_h, 0.0) if self.legs else 0.0

    @property
    def waits(self) -> list[float]:
        return [b.depart_h - a.arrive_h for a, b in zip(self.legs, self.legs[1:])]

    @property
    def total(self) -> float:
        return sum(c.amount for c in self.cost)


@dataclass
class Plan:
    routes: dict[str, Route]
    load_kg: dict[str, float]
    count: Counter
    starts: Counter  # (hub, hour) -> shipments departing
    fixed_cost: dict[str, float]  # leg_id -> fixed cost of each used departure
    approvals: list[tuple[str, str]]  # (ref, reason): "S1760" / "leg:L0456"
    ka_delivery: dict[str, tuple[int, int]]  # account -> (delivered, total)

    @property
    def total_cost(self) -> float:
        return sum(r.total for r in self.routes.values()) + sum(self.fixed_cost.values())


class Constraints:
    """What the live events say about the network: cancelled legs and hub start limits."""

    def __init__(self, network: Network, rules: Rules, events: list[Event]):
        live = [e for e in events if e.live]
        self.cancelled: dict[str, Event] = {}
        for e in live:
            if e.kind == "cancellation":
                for leg in network.legs.values():
                    if (leg.origin, leg.dest, leg.mode) == (e.origin, e.dest, e.mode) and e.from_h <= leg.depart_h < e.to_h:
                        self.cancelled.setdefault(leg.leg_id, e)
        self.losses: dict[str, list[Event]] = defaultdict(list)
        for e in live:
            if e.kind == "hub_loss":
                self.losses[e.hub].append(e)
        self.base = int(rules.get("hub.starts_per_hour"))

    def factor(self, hub: str, h: float) -> tuple[float, Event | None]:
        hits = [e for e in self.losses.get(hub, ()) if e.from_h <= h < e.to_h]
        if not hits:
            return 1.0, None
        e = min(hits, key=lambda x: x.factor)
        return e.factor, e

    def start_cap(self, hub: str, h: float) -> int:
        """NOH-3.2 §1: floor(30 x remaining factor) shipments per hour."""
        return math.floor(self.base * self.factor(hub, h)[0] + 1e-9)


@dataclass
class _Cand:
    legs: list[Leg]
    skipped: list[list[tuple[Leg, str, str | None]]]  # per leg: earlier departures refused on that lane


class Planner:
    def __init__(self, network: Network, rules: Rules, events: list[Event], costs: CostModel | None = None):
        self.net, self.rules = network, rules
        self.costs = costs or CostModel(rules)
        self.cons = Constraints(network, rules, events)
        g = rules.get
        self.max_legs = int(g("planner.max_legs"))
        self.repair_max_legs = int(g("planner.repair_max_legs"))
        self.min_gap = float(g("connection.min_gap_h"))
        self.med_wait = float(g("medical.max_transit_wait_h"))
        self.a01_wait = float(g("key_accounts.a01_max_transit_wait_h"))
        self.a04_hub = g("key_accounts.a04_forbidden_hub")
        self.ban_start = float(g("dg.road_ban_start_local_h"))
        self.ban_end = float(g("dg.road_ban_end_local_h"))
        self.mytz_offset = 0.0  # window hours are already MYT clock hours (h0 = 00:00 MYT)
        self.thin_pct = float(g("approvals.thin_departure_pct"))
        self.late_approval = float(g("approvals.late_threshold_h"))
        self.ka_ids = set(g("key_accounts.ids"))
        lanes: dict[tuple, list[Leg]] = defaultdict(list)
        for leg in network.legs.values():
            lanes[(leg.origin, leg.dest, leg.mode)].append(leg)
        self.lanes_from: dict[str, list[tuple[str, list[Leg], list[float]]]] = defaultdict(list)
        for (o, d, _m), legs in sorted(lanes.items()):
            legs.sort(key=lambda x: (x.depart_h, x.leg_id))
            self.lanes_from[o].append((d, legs, [x.depart_h for x in legs]))

    # ------------------------------------------------------------------ rules for one departure
    def _night(self, h: float) -> bool:
        tod = (h + self.mytz_offset) % 24
        return tod >= self.ban_start or tod < self.ban_end

    def refuse(self, s: Shipment, leg: Leg) -> tuple[str, str | None] | None:
        """Why this departure may not carry this shipment, or None. (reason, event_id)."""
        if leg.leg_id in self.cons.cancelled:
            e = self.cons.cancelled[leg.leg_id]
            return f"cancelled by {e.source_email_id} (NOH-3.2 §3)", e.event_id
        if s.dg:
            if not leg.dg_ok:
                return "not DG-capable (NOH-3.2 §4)", None
            if leg.mode == "road" and self._night(leg.depart_h):
                source = self.rules.rule("dg.road_ban_start_local_h").source
                return f"DG road night ban {self.ban_start:02.0f}:00-{self.ban_end:02.0f}:00 MYT ({source})", None
            if self._has_cold[leg.leg_id]:
                return "already carries cold chain; DG may not share (NOH-3.2 §4)", None
            if self._has_a03[leg.leg_id]:
                return "carries Helios Chemicals (A03) freight, which may not travel with DG (KAC-2026 A03)", None
        if s.cold:
            if not leg.cold_ok:
                return "not cold-capable (NOH-3.2 §5)", None
            if self._has_dg[leg.leg_id]:
                return "already carries DG; cold chain may not share (NOH-3.2 §4)", None
        if s.account == "A03" and self._has_dg[leg.leg_id]:
            return "carries DG; A03 freight may not travel with DG (KAC-2026 A03)", None
        if self._load[leg.leg_id] + s.weight_kg > leg.capacity_kg + 1e-9:
            return f"full ({self._load[leg.leg_id]:.0f} of {leg.capacity_kg:.0f} kg) (NOH-3.2 §1)", None
        hour = math.floor(leg.depart_h)
        cap = self.cons.start_cap(leg.origin, leg.depart_h)
        if self._starts[(leg.origin, hour)] + 1 > cap:
            f, ev = self.cons.factor(leg.origin, leg.depart_h)
            src = f" at {f:.0%} after {ev.source_email_id}" if ev else ""
            return f"{leg.origin} start limit reached ({cap}/h{src}) (NOH-3.2 §1)", ev.event_id if ev else None
        return None

    def _wait_limit(self, s: Shipment) -> tuple[float, str] | None:
        limits = []
        if s.shipment_class == "medical":
            limits.append((self.med_wait, "medical.max_transit_wait_h"))
        if s.account == "A01":
            limits.append((self.a01_wait, "key_accounts.a01_max_transit_wait_h"))
        return min(limits) if limits else None

    # ------------------------------------------------------------------ search
    def _first_allowed(self, s: Shipment, legs: list[Leg], departs: list[float], t: float):
        skipped = []
        for leg in legs[bisect.bisect_left(departs, t - 1e-9):]:
            why = self.refuse(s, leg)
            if why is None:
                return leg, skipped
            if len(skipped) < 4:
                skipped.append((leg, why[0], why[1]))
        return None, skipped

    def _cost(self, s: Shipment, legs: list[Leg], start_h: float) -> float:
        new_fixed = sum(self.costs.departure_fixed(x) for x in legs if self._count[x.leg_id] == 0)
        return new_fixed + sum(c.amount for c in self.costs.shipment_lines(s, legs, start_h))

    def _search(self, s: Shipment, start_h: float) -> tuple[_Cand | None, float]:
        best: list = [None, math.inf]
        limit = self._wait_limit(s)

        def visit(hub: str, t: float, legs: list[Leg], skipped: list, visited: set, partial: float):
            if len(legs) >= self.max_legs:
                return
            for dest, lane_legs, departs in self.lanes_from[hub]:
                if dest in visited:
                    continue
                if s.account == "A04" and dest == self.a04_hub and dest != s.dest:
                    continue  # KAC-2026 A04: never handled at HKG unless it is origin or destination
                leg, skip = self._first_allowed(s, lane_legs, departs, t)
                if leg is None:
                    continue
                if legs and limit and leg.depart_h - legs[-1].arrive_h > limit[0] + 1e-9:
                    continue  # waiting this long at a transit hub is not allowed
                new_legs, new_skip = legs + [leg], skipped + [skip]
                p = partial + self.costs.movement(leg, s.weight_kg) + (
                    self.costs.departure_fixed(leg) if self._count[leg.leg_id] == 0 else 0.0)
                late_floor = self.costs.lateness(s, leg.arrive_h - s.due_h)
                if p + late_floor >= best[1]:
                    continue  # cannot beat the best complete path: costs only grow from here
                if dest == s.dest:
                    c = self._cost(s, new_legs, start_h)
                    if c < best[1] - 1e-9 or (abs(c - best[1]) < 1e-9 and best[0] and
                                               leg.arrive_h < best[0].legs[-1].arrive_h):
                        best[0], best[1] = _Cand(new_legs, new_skip), c
                else:
                    visit(dest, leg.arrive_h + self.min_gap + leg.delay_max_h, new_legs, new_skip,
                          visited | {dest}, p)

        visit(s.origin, start_h, [], [], {s.origin}, 0.0)
        return best[0], best[1]

    def _commit(self, s: Shipment, legs: list[Leg]) -> None:
        for leg in legs:
            self._load[leg.leg_id] += s.weight_kg
            self._count[leg.leg_id] += 1
            self._starts[(leg.origin, math.floor(leg.depart_h))] += 1
            if s.dg:
                self._has_dg[leg.leg_id] = True
            if s.cold:
                self._has_cold[leg.leg_id] = True
            if s.account == "A03":
                self._has_a03[leg.leg_id] = True

    # ------------------------------------------------------------------ explain
    def _why(self, s: Shipment, cand: _Cand | None, start_h: float) -> list[Reason]:
        out: list[Reason] = []
        if s.hold_until_h is not None and s.hold_until_h > s.ready_h:
            out.append(Reason(f"Customs hold: may not leave {s.origin} before h{s.hold_until_h:.2f}.",
                              None, "NOH-3.2", "§6"))
        if s.dg:
            source = self.rules.rule("dg.road_ban_start_local_h").source
            doc_id, section = source.split(" ", 1)
            out.append(Reason(f"Dangerous goods: DG-capable departures only, no road "
                              f"{self.ban_start:02.0f}:00-{self.ban_end:02.0f}:00 MYT, never with cold chain.",
                              "dg.road_ban_start_local_h", doc_id, section))
        if s.cold:
            out.append(Reason("Cold chain: cold-capable departures only.", None, "NOH-3.2", "§5"))
        limit = self._wait_limit(s)
        if limit:
            out.append(Reason(f"May wait at most {limit[0]:g} h at a transit hub.", limit[1],
                              "KAC-2026" if "a01" in limit[1] else "NOH-3.2", "A01" if "a01" in limit[1] else "§7"))
        if s.account == "A04" and s.origin != self.a04_hub and s.dest != self.a04_hub:
            out.append(Reason("Orchid Luxury Goods (A04): routes via HKG excluded.", "key_accounts.a04_forbidden_hub",
                              "KAC-2026", "A04"))
        if s.account == "A03":
            out.append(Reason("Helios Chemicals (A03): no departure that carries DG.",
                              "key_accounts.a03_no_departure_with_dg", "KAC-2026", "A03"))
        if cand is None:
            out.append(Reason("No allowed route reaches the destination: left undelivered (needs approval if medical or key account).",
                              "approvals.free_per_event", "NOH-3.2", "§8"))
            return out
        for leg, skipped in zip(cand.legs, cand.skipped):
            text = f"{leg.origin}->{leg.dest} {leg.mode}: {leg.leg_id} departs h{leg.depart_h:.2f}, arrives h{leg.arrive_h:.2f}"
            if skipped:
                text += "; earlier " + "; ".join(f"{x.leg_id} (h{x.depart_h:.2f}) refused: {why}" for x, why, _ in skipped)
            out.append(Reason(text, None, None, None, [e for _, _, e in skipped if e]))
        arrive = cand.legs[-1].arrive_h
        if arrive > s.due_h:
            out.append(Reason(f"Arrives {arrive - s.due_h:.2f} h after due (h{s.due_h:.2f}): no allowed route arrives earlier.",
                              "lateness.rate_per_h", "TPS-3.2", "§2"))
        else:
            out.append(Reason(f"On time: arrives h{arrive:.2f}, due h{s.due_h:.2f}.", None, None, None))
        return out

    # ------------------------------------------------------------------ plan
    def order(self, shipments: list[Shipment]) -> list[Shipment]:
        return sorted(shipments, key=lambda s: (s.shipment_class != "medical", -self.costs.lateness_per_h(s),
                                                s.due_h, s.ready_h, s.shipment_id))

    def plan(self, shipments: list[Shipment] | None = None) -> Plan:
        ships = list(self.net.shipments.values()) if shipments is None else shipments
        self._load, self._count, self._starts = Counter(), Counter(), Counter()
        self._has_dg, self._has_cold, self._has_a03 = defaultdict(bool), defaultdict(bool), defaultdict(bool)
        routes: dict[str, Route] = {}
        for s in self.order(ships):
            start = max(s.ready_h, s.hold_until_h or 0.0)
            cand, _ = self._search(s, start)
            legs = cand.legs if cand else []
            self._commit(s, legs)
            routes[s.shipment_id] = Route(s, legs, start, self.costs.shipment_lines(s, legs, start),
                                          self._why(s, cand, start))
        # Repair pass: shipments left without a route get a longer search (up to repair_max_legs)
        # on the capacity that is left. Doing this for everyone up front was worse: early
        # shipments then took long routes and used capacity others needed.
        normal = self.max_legs
        self.max_legs = self.repair_max_legs
        try:
            for s in self.order([r.shipment for r in routes.values() if not r.delivered]):
                start = routes[s.shipment_id].start_h
                cand, _ = self._search(s, start)
                if cand:
                    self._commit(s, cand.legs)
                    why = self._why(s, cand, start)
                    why.insert(0, Reason(f"Found in the repair pass: no route of {normal} legs or fewer was left, "
                                         f"so a {len(cand.legs)}-leg route is used.", "planner.max_legs"))
                    routes[s.shipment_id] = Route(s, cand.legs, start, self.costs.shipment_lines(s, cand.legs, start), why)
        finally:
            self.max_legs = normal
        return self._finish(routes)

    def _finish(self, routes: dict[str, Route]) -> Plan:
        legs = self.net.legs
        fixed = {lid: self.costs.departure_fixed(legs[lid]) for lid, n in self._count.items() if n > 0}
        approvals: list[tuple[str, str]] = []
        for sid, r in sorted(routes.items()):
            s = r.shipment
            priority = s.shipment_class == "medical" or s.account in self.ka_ids
            if priority and not r.delivered:
                approvals.append((sid, "undelivered medical or key-account shipment (NOH-3.2 §8)"))
            elif priority and r.late_h > self.late_approval:
                approvals.append((sid, f"medical or key-account shipment {r.late_h:.1f} h late (NOH-3.2 §8)"))
            elif any(c.component == "spoilage" for c in r.cost):
                approvals.append((sid, "perishable past its spoilage limit (NOH-3.2 §8)"))
        for lid in sorted(fixed):
            if self._load[lid] < legs[lid].capacity_kg * self.thin_pct / 100:
                approvals.append((f"leg:{lid}", f"departure used at {self._load[lid] / legs[lid].capacity_kg:.0%} "
                                                f"of capacity (NOH-3.2 §8)"))
        ka: dict[str, list[int]] = {a: [0, 0] for a in sorted(self.ka_ids)}
        for r in routes.values():
            if r.shipment.account in ka:
                ka[r.shipment.account][1] += 1
                ka[r.shipment.account][0] += r.delivered
        return Plan(routes=routes, load_kg=dict(self._load), count=Counter(self._count), starts=Counter(self._starts),
                    fixed_cost=fixed, approvals=approvals, ka_delivery={a: tuple(v) for a, v in ka.items()})
