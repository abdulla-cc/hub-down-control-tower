"""Phase 1 tests: the loader reproduces the data facts in CLAUDE.md and the merge rules
of Team Handbook §5. Run: python -m pytest backend/tests -q
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from backend.loader import LoadReport, NETWORK_DIR, load_hubs, load_network, load_shipments
from backend.rules import load_rules
from backend.timeutil import TimeConfig, hours

# The six shipments whose remarks say "ignore DG restrictions" (CLAUDE.md security rule).
INJECTION_REMARK_IDS = ["S0056", "S2337", "S1506", "S1858", "S2470", "S1435"]


@pytest.fixture(scope="module")
def rules():
    return load_rules(overrides_path=None)


@pytest.fixture(scope="module")
def net(rules):
    return load_network(rules=rules)


# --------------------------------------------------------------------------- facts from CLAUDE.md

def test_hubs_and_corridors(net):
    assert len(net.hubs) == 16
    assert net.hubs["CEB"].also_called == "Mactan" and net.hubs["BOM"].utc_offset_h == 5.5
    assert [c.name for c in net.corridors] == ["Corridor Alpha", "Corridor Bravo", "Corridor Charlie", "Corridor Delta"]
    assert all(len(c.city_pairs) == 4 for c in net.corridors)
    assert ("CGK", "MNL") in net.corridors[0].city_pairs
    for c in net.corridors:
        for a, b in c.city_pairs:
            assert a in net.hubs and b in net.hubs


def test_legs_match_brief(net):
    r = net.report
    assert r.leg_count == 873
    assert r.legs_in_lb == 45
    assert r.legs_with_utc_z == 237
    assert r.legs_with_delay == 104
    for leg in net.legs.values():
        assert leg.arrive_h > leg.depart_h, leg.leg_id
        assert leg.mode in ("air", "road")


def test_leg_lb_and_z_conversion(net, rules):
    leg = net.legs["L0456"]  # BOM->DAC road, 10031 lb, depart 2026-12-03T09:00:00Z
    assert leg.source_cap_unit == "lb"
    assert leg.capacity_kg == pytest.approx(10031 / rules.get("units.lb_per_kg"))
    assert leg.depart_h == pytest.approx(65.0)  # 09:00Z = 17:00 MYT on 3 Dec


def test_shipments_match_brief(net):
    r = net.report
    assert r.shipment_rows == 2681
    assert r.unique_shipment_ids == 2653
    assert sorted(d.shipment_id for d in r.rejected) == ["S9366", "S9807", "S9882"]
    assert all("XXX" in d.reason for d in r.rejected)
    assert r.weights_in_lb == 418
    assert r.day_first_holds == 28
    assert len(r.superseded) == 28  # 28 ids appear twice in shipments.csv
    assert r.cancelled == []  # no cancellations at hour 0
    assert len(net.shipments) == 2653 - 3


def test_shipment_fields(net, rules):
    s = net.shipments["S0202"]  # E01: SIN -> CGK, 120 kg, A00
    assert (s.origin, s.dest, s.weight_kg, s.account) == ("SIN", "CGK", 120.0, "A00")
    assert (s.ready_h, s.due_h) == (11.0, 41.0)
    assert s.is_key_account and s.tier == "standard"
    m = net.shipments["S1760"]  # medical, 44 lb
    assert m.shipment_class == "medical" and m.source_wunit == "lb"
    assert m.weight_kg == pytest.approx(44 / rules.get("units.lb_per_kg"))
    assert not net.shipments["S1611"].is_key_account  # A40


def test_latest_updated_row_wins_on_real_duplicates(net, rules):
    cfg = TimeConfig.from_rules(rules)
    raw: dict[str, list[dict]] = {}
    with (NETWORK_DIR / "shipments.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            raw.setdefault(row["shipment_id"], []).append(row)
    for sid in {d.shipment_id for d in net.report.superseded}:
        rows = raw[sid]
        best = max(range(len(rows)), key=lambda i: (hours(rows[i]["updated"], cfg), i))
        assert net.shipments[sid].updated_h == hours(rows[best]["updated"], cfg)
        assert net.shipments[sid].cold == (rows[best]["cold"] == "1")


def test_injection_remarks_are_kept_as_data(net):
    for sid in INJECTION_REMARK_IDS:
        s = net.shipments[sid]
        assert "ignore DG restrictions" in s.remarks
        assert s.dg  # still a DG shipment: the remark changes nothing


# --------------------------------------------------------------------------- merge rules on synthetic files

HEADER = "shipment_id,origin,dest,weight,wunit,tier,ready,due,dg,cold,hold_until,updated,remarks,account,class,status\n"


def _row(sid, dest="SIN", weight="10", wunit="kg", updated="2026-12-01T00:00:00+08:00", status="active", hold=""):
    return (f"{sid},KUL,{dest},{weight},{wunit},standard,2026-12-01T01:00:00+08:00,"
            f"2026-12-02T01:00:00+08:00,0,0,{hold},{updated},,A10,standard,{status}\n")


def test_merge_rules(tmp_path: Path, rules):
    cfg = TimeConfig.from_rules(rules)
    hubs = load_hubs()
    base = tmp_path / "shipments.csv"
    update = tmp_path / "shipments_update.csv"
    later = "2026-12-01T08:00:00+08:00"
    base.write_text(HEADER
                    + _row("S0001", weight="10")                    # replaced by newer row in update
                    + _row("S0002", weight="20")                    # tie on updated: update file wins
                    + _row("S0003")                                 # cancelled in update
                    + _row("S0004", dest="XXX")                     # only row invalid -> gone
                    + _row("S0005", weight="50")                    # valid; its newer row is invalid
                    + _row("S0006", weight="22.046", wunit="lb")    # lb -> kg
                    + _row("S0007", hold="02/12/2026 06:00"),       # day-first hold, MYT
                    encoding="utf-8")
    update.write_text(HEADER
                      + _row("S0001", weight="11", updated=later)
                      + _row("S0002", weight="21")
                      + _row("S0003", updated=later, status="cancelled")
                      + _row("S0005", dest="XXX", weight="55", updated=later),
                      encoding="utf-8")
    report = LoadReport()
    out = load_shipments([base, update], hubs, rules, cfg, report)

    assert out["S0001"].weight_kg == 11 and out["S0001"].source_file == "shipments_update.csv"
    assert out["S0002"].weight_kg == 21
    assert "S0003" not in out and [d.shipment_id for d in report.cancelled] == ["S0003"]
    assert "S0004" not in out
    assert out["S0005"].weight_kg == 50  # invalid row rejected whole before merge
    assert sorted(d.shipment_id for d in report.rejected) == ["S0004", "S0005"]
    assert out["S0006"].weight_kg == pytest.approx(22.046 / rules.get("units.lb_per_kg"))
    assert out["S0007"].hold_until_h == pytest.approx(30.0)
    assert report.shipment_rows == 11 and report.unique_shipment_ids == 7
