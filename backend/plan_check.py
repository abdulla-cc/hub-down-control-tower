"""Independent rule checker: re-verifies a finished plan against every hard rule.

Deliberately written apart from the planner (it shares only the data and the rule values),
so a planner bug cannot hide itself: if both agree, the plan is right for a reason we can
show the jury. Input is just {shipment_id: [leg_id, ...]}, i.e. exactly what plan.csv holds.

Rules checked: connected path from origin to destination (NOH-3.2 §2 + 1 h gap + delay_max_h),
not before ready / customs hold (§6), no cancelled departure (§3), capacity (§1), hub starts
per hour (§1), DG legs / road night ban / never with cold (§4), cold legs (§5), medical
transit wait (§7), A01 wait, A03 no DG on board, A04 not via HKG (KAC-2026).
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

from backend.events import Event
from backend.loader import Network
from backend.rules import Rules


def check_plan(assign: dict[str, list[str]], network: Network, rules: Rules, events: list[Event]) -> list[str]:
    g = rules.get
    legs, ships = network.legs, network.shipments
    gap = float(g("connection.min_gap_h"))
    base = int(g("hub.starts_per_hour"))
    med, a01 = float(g("medical.max_transit_wait_h")), float(g("key_accounts.a01_max_transit_wait_h"))
    ban_s, ban_e = float(g("dg.road_ban_start_local_h")), float(g("dg.road_ban_end_local_h"))
    hkg = g("key_accounts.a04_forbidden_hub")
    live = [e for e in events if e.status in ("active", "extended")]
    v: list[str] = []

    load, starts = Counter(), Counter()
    on_leg: dict[str, list] = defaultdict(list)
    for sid, path in assign.items():
        s = ships.get(sid)
        if s is None:
            v.append(f"{sid}: not a planned shipment")
            continue
        if not path:
            continue
        L = [legs[x] for x in path]
        if L[0].origin != s.origin or L[-1].dest != s.dest:
            v.append(f"{sid}: path {L[0].origin}..{L[-1].dest} does not join {s.origin}->{s.dest}")
        if L[0].depart_h < s.ready_h - 1e-9:
            v.append(f"{sid}: leaves before ready")
        if s.hold_until_h is not None and L[0].depart_h < s.hold_until_h - 1e-9:
            v.append(f"{sid}: leaves before customs hold h{s.hold_until_h:.2f}")
        for a, b in zip(L, L[1:]):
            if a.dest != b.origin:
                v.append(f"{sid}: {a.leg_id} and {b.leg_id} are not connected")
            need = a.arrive_h + gap + a.delay_max_h
            if b.depart_h < need - 1e-9:
                v.append(f"{sid}: {b.leg_id} departs {need - b.depart_h:.2f} h too soon after {a.leg_id}")
            wait = b.depart_h - a.arrive_h
            if s.shipment_class == "medical" and wait > med + 1e-9:
                v.append(f"{sid}: medical waits {wait:.2f} h at {a.dest}")
            if s.account == "A01" and wait > a01 + 1e-9:
                v.append(f"{sid}: A01 waits {wait:.2f} h at {a.dest}")
        if s.account == "A04" and hkg not in (s.origin, s.dest) and any(x.origin == hkg or x.dest == hkg for x in L):
            v.append(f"{sid}: A04 routed via {hkg}")
        for x in L:
            load[x.leg_id] += s.weight_kg
            starts[(x.origin, math.floor(x.depart_h))] += 1
            on_leg[x.leg_id].append(s)
            if s.dg and not x.dg_ok:
                v.append(f"{sid}: DG on non-DG leg {x.leg_id}")
            if s.dg and x.mode == "road" and (x.depart_h % 24 >= ban_s or x.depart_h % 24 < ban_e):
                v.append(f"{sid}: DG on road at night ({x.leg_id})")
            if s.cold and not x.cold_ok:
                v.append(f"{sid}: cold chain on non-cold leg {x.leg_id}")
            for e in live:
                if e.kind == "cancellation" and (x.origin, x.dest, x.mode) == (e.origin, e.dest, e.mode) \
                        and e.from_h <= x.depart_h < e.to_h:
                    v.append(f"{sid}: {x.leg_id} is cancelled by {e.source_email_id}")

    for lid, kg in load.items():
        if kg > legs[lid].capacity_kg + 1e-6:
            v.append(f"{lid}: {kg:.1f} kg over capacity {legs[lid].capacity_kg:.1f} kg")
        group = on_leg[lid]
        if any(s.dg for s in group) and any(s.cold for s in group):
            v.append(f"{lid}: carries DG and cold chain together")
        # KAC-2026 A03: no departure that *also* carries DG - DG of another shipment. An A03
        # consignment that is itself DG may travel; it may not share with any other DG.
        for a in (s for s in group if s.account == "A03"):
            if any(d.dg and d is not a for d in group):
                v.append(f"{lid}: A03 shipment {a.shipment_id} shares the departure with other DG")
                break
    for (hub, hour), n in starts.items():
        factor = min([e.factor for e in live if e.kind == "hub_loss" and e.hub == hub and e.from_h <= hour + 0.5 < e.to_h]
                     or [1.0])
        # the limit applies at each departure's time; legs depart on the hour in this data set
        cap = math.floor(base * factor + 1e-9)
        if n > cap:
            v.append(f"{hub} h{hour}: {n} departures > start limit {cap}")
    return v
