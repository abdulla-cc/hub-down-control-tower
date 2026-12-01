"""Phase 4: cost engine (TPS-3.2), planner and the independent rule checker."""

from __future__ import annotations

from dataclasses import replace

import pytest

from backend.costs import CostModel
from backend.emails import load_inbox
from backend.loader import DATA_DIR, load_network
from backend.notices import NoticeConfig
from backend.pipeline import run
from backend.plan_check import check_plan
from backend.planner import Planner
from backend.rules import load_rules


@pytest.fixture(scope="module")
def rules():
    return load_rules(overrides_path=None)


@pytest.fixture(scope="module")
def net(rules):
    return load_network(rules=rules)


@pytest.fixture(scope="module")
def events(rules, net):
    cfg = NoticeConfig.build(rules, net)
    return run(load_inbox(DATA_DIR / "inbox", cfg.time), cfg).resolution.events


@pytest.fixture(scope="module")
def plan(net, rules, events):
    return Planner(net, rules, events).plan()


def ship(net, sid="S0202", **kw):
    return replace(net.shipments[sid], **kw)


# --------------------------------------------------------------------------- costs (TPS-3.2)

def test_lateness_escalation_and_multipliers(rules, net):
    c = CostModel(rules)
    std = ship(net, tier="standard", account="A40", dg=False)
    # 30 h late at 12/h: 12 h x1 + 12 h x2 + 6 h x3 = 12 + 24 + 18 = 54 rate-hours (TPS-3.2 §2)
    assert c.lateness(std, 30) == pytest.approx(54 * 12)
    assert c.lateness(std, 0) == 0
    assert c.multiplier(ship(net, account="A00", dg=False)) == 2      # key account
    assert c.multiplier(ship(net, account="A02", dg=False)) == 3      # A02 x3, not x2
    assert c.multiplier(ship(net, account="A00", dg=True)) == 4       # multipliers combine
    assert c.multiplier(ship(net, account="A40", dg=False)) == 1


def test_undelivered_breach_spoilage(rules, net):
    c = CostModel(rules)
    s = ship(net, account="A40", dg=False, shipment_class="perishable", weight_kg=100.0)
    lines = {x.component: x.amount for x in c.shipment_lines(s, [], s.ready_h)}
    assert lines["contract_breach"] == 500 + 4 * 100
    assert lines["undelivered"] == 300
    assert lines["spoilage"] == 600 + 10 * 100
    assert lines["lateness"] == pytest.approx(c.lateness(s, 96 - s.due_h))


def test_storage_after_free_window(rules):
    c = CostModel(rules)
    assert c.storage(100, 12) == 0
    assert c.storage(100, 15) == pytest.approx(3 * 0.1 * 100)


# --------------------------------------------------------------------------- full plan

def test_full_plan_breaks_no_hard_rule(plan, net, rules, events):
    assign = {sid: [leg.leg_id for leg in r.legs] for sid, r in plan.routes.items()}
    assert check_plan(assign, net, rules, events) == []
    assert len(plan.routes) == len(net.shipments)


def test_key_accounts_meet_85_percent(plan, rules):
    floor = rules.get("key_accounts.min_delivered_pct") / 100
    for account, (delivered, total) in plan.ka_delivery.items():
        assert delivered / total >= floor, account


def test_every_late_or_undelivered_shipment_is_explained(plan):
    for r in plan.routes.values():
        assert r.why
        if not r.delivered:
            assert "undelivered" in r.why[-1].text
        elif r.late_h > 0:
            assert "after due" in r.why[-1].text


def test_approvals_cover_noh_section_8(plan):
    refs = dict(plan.approvals)
    for sid, r in plan.routes.items():
        s = r.shipment
        if (s.shipment_class == "medical" or s.account.startswith("A0")) and not r.delivered:
            assert sid in refs
    assert any(ref.startswith("leg:") for ref in refs)


# --------------------------------------------------------------------------- single rules, small cases

def solo(net, rules, events, s):
    return Planner(net, rules, events).plan([s]).routes[s.shipment_id]


def test_cancelled_departure_is_refused_and_explained(net, rules, events):
    s = ship(net, "S0202", origin="SIN", dest="DAC", ready_h=4.0, due_h=40.0, hold_until_h=None, dg=False, cold=False)
    r = solo(net, rules, events, s)
    assert "L0688" not in [leg.leg_id for leg in r.legs]  # SIN->DAC road h6 is inside N001's window
    if r.legs[0].leg_id != "L0688" and any("L0688" in w.text for w in r.why):
        assert any("cancelled by N001" in w.text for w in r.why)


def test_customs_hold_is_respected(net, rules, events):
    s = ship(net, "S0202", hold_until_h=30.0)
    r = solo(net, rules, events, s)
    assert r.legs[0].depart_h >= 30.0
    assert r.why[0].section == "§6"


def test_dg_never_on_road_at_night_or_non_dg_leg(net, rules, events):
    s = ship(net, "S0202", dg=True, cold=False)
    r = solo(net, rules, events, s)
    for leg in r.legs:
        assert leg.dg_ok
        assert not (leg.mode == "road" and (leg.depart_h % 24 >= 22 or leg.depart_h % 24 < 6))


def test_a04_avoids_hkg_and_medical_wait_limit(net, rules, events):
    s = ship(net, "S1760", account="A04", shipment_class="standard")  # MNL->TPE, best route is via HKG
    r = solo(net, rules, events, s)
    assert all("HKG" not in (leg.origin, leg.dest) for leg in r.legs)
    m = ship(net, "S1760")  # medical
    rm = solo(net, rules, events, m)
    assert all(w <= rules.get("medical.max_transit_wait_h") for w in rm.waits)


def test_checker_catches_a_bad_plan(net, rules, events):
    bad = {"S0202": ["L0688"]}  # SIN->DAC road: wrong destination, and cancelled by N001
    found = check_plan(bad, net, rules, events)
    assert any("does not join" in x for x in found) and any("cancelled by N001" in x for x in found)
