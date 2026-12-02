"""Cost engine: TPS-3.2 (+ NOH-3.2 §8 approvals), every value from config/rules.yaml.

Pure functions on a shipment's outcome. Each line names its rule key, so the UI and
Ask the Tower can show where a number comes from, and the hour-5 memo changes numbers
without code changes.

Assumptions we log for the BA (the documents leave them open):
- storage counts each stay at a hub (origin wait from ready/hold, and each transit wait)
  beyond the free window; nothing after delivery; not charged for undelivered shipments
  (TPS-3.2 §6 lists the undelivered charges without storage)
- lateness of an undelivered shipment runs to the end of the window (TPS-3.2 §6)
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.loader import Leg, Shipment
from backend.rules import Rules


@dataclass(frozen=True)
class CostLine:
    component: str  # contract §7.10
    amount: float
    rule_key: str
    note: str = ""


class CostModel:
    def __init__(self, rules: Rules):
        g = rules.get
        self.window_end = float(g("time.window_end_h"))
        self.per_kg = g("cost.movement_per_kg")
        self.fixed = g("cost.departure_fixed")
        self.rate = g("lateness.rate_per_h")
        self.bands = g("lateness.escalation")
        self.ka_ids = set(g("key_accounts.ids"))
        self.ka_mult = float(g("key_accounts.lateness_multiplier"))
        self.a02_mult = float(g("key_accounts.a02_lateness_multiplier"))
        self.dg_mult = float(g("dg.lateness_multiplier"))
        self.breach_after = float(g("breach.after_ready_h"))
        self.breach_fixed = float(g("breach.fixed_cost"))
        self.breach_kg = float(g("breach.cost_per_kg"))
        self.storage_free = float(g("storage.free_h"))
        self.storage_kg_h = float(g("storage.cost_per_kg_h"))
        self.undelivered_extra = float(g("undelivered.extra_cost"))
        self.spoil_after = float(g("perishable.spoilage_limit_h"))
        self.spoil_fixed = float(g("perishable.spoilage_fixed_cost"))
        self.spoil_kg = float(g("perishable.spoilage_cost_per_kg"))
        self.approval_free = int(g("approvals.free_per_event"))
        self.approval_extra = float(g("approvals.extra_request_cost"))
        self.approval_missing = float(g("approvals.missing_required_cost"))

    # ------------------------------------------------------------------ pieces
    def multiplier(self, s: Shipment) -> float:
        """TPS-3.2 §4: key account x2 (A02 x3, KAC-2026), DG x2; multipliers combine."""
        m = 1.0
        if s.account in self.ka_ids:
            m *= self.a02_mult if s.account == "A02" else self.ka_mult
        if s.dg:
            m *= self.dg_mult
        return m

    def lateness(self, s: Shipment, late_h: float) -> float:
        """TPS-3.2 §2: rate per hour by tier, first band x1, next x2, then x3."""
        if late_h <= 0:
            return 0.0
        total, done = 0.0, 0.0
        for band in self.bands:
            top = band["up_to_h"]
            span = (late_h if top is None else min(late_h, top)) - done
            if span > 0:
                total += span * float(band["factor"])
                done += span
            if top is None or late_h <= top:
                break
        return total * float(self.rate[s.tier]) * self.multiplier(s)

    def lateness_per_h(self, s: Shipment) -> float:
        """First-band cost of one hour late: the planner's priority (most expensive first)."""
        return float(self.rate[s.tier]) * self.multiplier(s)

    def movement(self, leg: Leg, kg: float) -> float:
        return float(self.per_kg[leg.mode]) * kg

    def departure_fixed(self, leg: Leg) -> float:
        return float(self.fixed[leg.mode])

    def storage(self, kg: float, wait_h: float) -> float:
        return max(wait_h - self.storage_free, 0.0) * self.storage_kg_h * kg

    # ------------------------------------------------------------------ one shipment
    def shipment_lines(self, s: Shipment, legs: list[Leg], start_h: float) -> list[CostLine]:
        """Variable cost of one shipment's outcome (fixed departure costs are per leg, see plan)."""
        out: list[CostLine] = []
        if not legs:  # undelivered (TPS-3.2 §6)
            late = max(self.window_end - s.due_h, 0.0)
            out.append(CostLine("lateness", self.lateness(s, late), "lateness.rate_per_h",
                                f"undelivered: late until h{self.window_end:g} ({late:.1f} h)"))
            out.append(CostLine("contract_breach", self.breach_fixed + self.breach_kg * s.weight_kg,
                                "breach.fixed_cost", "undelivered"))
            out.append(CostLine("undelivered", self.undelivered_extra, "undelivered.extra_cost"))
            if s.shipment_class == "perishable":
                out.append(CostLine("spoilage", self.spoil_fixed + self.spoil_kg * s.weight_kg,
                                    "perishable.spoilage_fixed_cost", "undelivered perishables count as spoiled"))
            return [c for c in out if c.amount]

        for leg in legs:
            out.append(CostLine("movement", self.movement(leg, s.weight_kg), "cost.movement_per_kg",
                                f"{leg.leg_id} {leg.mode} {s.weight_kg:.1f} kg"))
        stays = [legs[0].depart_h - start_h] + [b.depart_h - a.arrive_h for a, b in zip(legs, legs[1:])]
        st = sum(self.storage(s.weight_kg, w) for w in stays)
        if st:
            out.append(CostLine("storage", st, "storage.free_h", f"waits {', '.join(f'{w:.1f}' for w in stays)} h"))
        arrive = legs[-1].arrive_h
        late = arrive - s.due_h
        if late > 0:
            out.append(CostLine("lateness", self.lateness(s, late), "lateness.rate_per_h", f"{late:.1f} h late"))
        if arrive - s.ready_h > self.breach_after:
            out.append(CostLine("contract_breach", self.breach_fixed + self.breach_kg * s.weight_kg,
                                "breach.after_ready_h", f"delivered {arrive - s.ready_h:.1f} h after ready"))
        if s.shipment_class == "perishable" and arrive - s.ready_h > self.spoil_after:
            out.append(CostLine("spoilage", self.spoil_fixed + self.spoil_kg * s.weight_kg,
                                "perishable.spoilage_limit_h", f"{arrive - s.ready_h:.1f} h after ready"))
        return out

    def approvals_cost(self, required: int) -> tuple[float, float]:
        """(extra-request cost, missing cost) when every required approval is requested."""
        return max(required - self.approval_free, 0) * self.approval_extra, 0.0
