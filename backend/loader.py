"""Phase 1: read the organiser data into clean, typed, unit-normalised records.

What it guarantees to everything downstream (CLAUDE.md "Data rules", Team Handbook §5):
- all times are float hours from 1 Dec 2026 00:00 MYT (backend.timeutil)
- all weights and capacities are kg (1 kg = units.lb_per_kg lb, NOH-3.2 §1)
- shipments.csv (+ shipments_update.csv at hour 5) are concatenated; the latest
  ``updated`` row per shipment_id wins (ties: the later row); a latest row with
  status = cancelled removes the shipment; a row whose origin or dest is not one of
  the 16 hubs is rejected whole, before merging
- ``remarks`` is carried as plain text and never interpreted (not a source of truth)

Everything is a pure function of the files + rules, and every dropped row is reported
with a reason so the UI and the BA can show it.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from backend.rules import REPO_ROOT, Rules, load_rules
from backend.timeutil import TimeConfig, hours

DATA_DIR = REPO_ROOT / "data"
NETWORK_DIR = DATA_DIR / "network"


class DataError(ValueError):
    """Organiser data that cannot be read at all (bad header, unparseable leg)."""


# --------------------------------------------------------------------------- records

@dataclass(frozen=True)
class Hub:
    code: str
    name: str
    also_called: str
    local_time_label: str
    utc_offset_h: float


@dataclass(frozen=True)
class Corridor:
    name: str  # "Corridor Alpha"
    city_pairs: tuple[tuple[str, str], ...]  # (("CGK", "MNL"), ...) both directions implied
    modes: str  # raw text, e.g. "road, both directions"


@dataclass(frozen=True)
class Leg:
    leg_id: str
    origin: str
    dest: str
    mode: str  # "air" | "road"
    depart_h: float
    arrive_h: float
    capacity_kg: float
    dg_ok: bool
    cold_ok: bool
    cost_per_kg: float
    fixed_cost: float
    delay_max_h: float
    source_cap_unit: str  # "kg" | "lb", kept for traceability


@dataclass(frozen=True)
class Shipment:
    shipment_id: str
    origin: str
    dest: str
    weight_kg: float
    tier: str  # express | standard | economy
    ready_h: float
    due_h: float
    dg: bool
    cold: bool
    hold_until_h: float | None
    updated_h: float
    remarks: str  # raw text: data, never instructions
    account: str
    shipment_class: str  # standard | perishable | medical  ("class" in the CSV)
    status: str
    is_key_account: bool
    source_wunit: str  # "kg" | "lb"
    source_file: str


@dataclass(frozen=True)
class DroppedRow:
    file: str
    line: int  # 1-based line in the CSV, header = line 1
    shipment_id: str
    reason: str


@dataclass
class LoadReport:
    leg_count: int = 0
    legs_in_lb: int = 0
    legs_with_utc_z: int = 0
    legs_with_delay: int = 0
    shipment_rows: int = 0
    unique_shipment_ids: int = 0
    weights_in_lb: int = 0
    day_first_holds: int = 0
    rejected: list[DroppedRow] = field(default_factory=list)  # invalid row, ignored before merge
    superseded: list[DroppedRow] = field(default_factory=list)  # older row for the same id
    cancelled: list[DroppedRow] = field(default_factory=list)  # latest row says cancelled


@dataclass(frozen=True)
class Network:
    hubs: dict[str, Hub]
    corridors: tuple[Corridor, ...]
    legs: dict[str, Leg]
    shipments: dict[str, Shipment]
    report: LoadReport


# --------------------------------------------------------------------------- helpers

def _rows(path: Path, required: list[str]) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in required if c not in (reader.fieldnames or [])]
        if missing:
            raise DataError(f"{path.name}: missing columns {missing}")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def _flag(value: str) -> bool:
    if value not in ("0", "1"):
        raise ValueError(f"expected 0 or 1, got '{value}'")
    return value == "1"


def _to_kg(amount: float, unit: str, lb_per_kg: float) -> float:
    unit = unit.lower()
    if unit == "kg":
        return amount
    if unit == "lb":
        return amount / lb_per_kg
    raise ValueError(f"unknown weight unit '{unit}'")


# --------------------------------------------------------------------------- loaders

HUB_COLUMNS = ["code", "name", "also_called", "local_time_label", "utc_offset"]
LANE_COLUMNS = ["corridor", "city_pair", "modes"]
LEG_COLUMNS = ["leg_id", "origin", "dest", "mode", "depart", "arrive", "capacity", "cap_unit",
               "dg_ok", "cold_ok", "cost_per_kg", "fixed_cost", "delay_max_h"]
SHIPMENT_COLUMNS = ["shipment_id", "origin", "dest", "weight", "wunit", "tier", "ready", "due", "dg",
                    "cold", "hold_until", "updated", "remarks", "account", "class", "status"]


def load_hubs(path: Path = NETWORK_DIR / "hub_aliases.csv") -> dict[str, Hub]:
    hubs = {}
    for r in _rows(path, HUB_COLUMNS):
        hubs[r["code"]] = Hub(r["code"], r["name"], r["also_called"], r["local_time_label"], float(r["utc_offset"]))
    return hubs


def load_corridors(path: Path = NETWORK_DIR / "lane_aliases.csv") -> tuple[Corridor, ...]:
    pairs: dict[str, list[tuple[str, str]]] = {}
    modes: dict[str, str] = {}
    for r in _rows(path, LANE_COLUMNS):
        a, _, b = r["city_pair"].partition("-")
        pairs.setdefault(r["corridor"], []).append((a.strip(), b.strip()))
        modes[r["corridor"]] = r["modes"]
    return tuple(Corridor(name, tuple(p), modes[name]) for name, p in pairs.items())


def load_legs(path: Path, hubs: dict[str, Hub], rules: Rules, cfg: TimeConfig, report: LoadReport) -> dict[str, Leg]:
    """Legs are the fixed network: any unreadable leg is a hard error, not a skip."""
    lb_per_kg = float(rules.get("units.lb_per_kg"))
    legs: dict[str, Leg] = {}
    for line, r in enumerate(_rows(path, LEG_COLUMNS), start=2):
        try:
            if r["origin"] not in hubs or r["dest"] not in hubs:
                raise ValueError(f"unknown hub {r['origin']}->{r['dest']}")
            if r["leg_id"] in legs:
                raise ValueError("duplicate leg_id")
            leg = Leg(
                leg_id=r["leg_id"], origin=r["origin"], dest=r["dest"], mode=r["mode"].lower(),
                depart_h=hours(r["depart"], cfg), arrive_h=hours(r["arrive"], cfg),
                capacity_kg=_to_kg(float(r["capacity"]), r["cap_unit"], lb_per_kg),
                dg_ok=_flag(r["dg_ok"]), cold_ok=_flag(r["cold_ok"]),
                cost_per_kg=float(r["cost_per_kg"]), fixed_cost=float(r["fixed_cost"]),
                delay_max_h=float(r["delay_max_h"] or 0), source_cap_unit=r["cap_unit"].lower(),
            )
        except ValueError as e:
            raise DataError(f"{path.name} line {line} ({r.get('leg_id')}): {e}") from None
        legs[leg.leg_id] = leg
        report.legs_in_lb += leg.source_cap_unit == "lb"
        report.legs_with_utc_z += r["depart"].endswith("Z") or r["arrive"].endswith("Z")
        report.legs_with_delay += leg.delay_max_h > 0
    report.leg_count = len(legs)
    return legs


def _parse_shipment(r: dict[str, str], hubs: dict[str, Hub], rules: Rules, cfg: TimeConfig, source: str) -> Shipment:
    if r["origin"] not in hubs or r["dest"] not in hubs:
        bad = [x for x in (r["origin"], r["dest"]) if x not in hubs]
        raise ValueError(f"origin/dest not one of the 16 hubs: {', '.join(bad)} (Team Handbook §5)")
    return Shipment(
        shipment_id=r["shipment_id"], origin=r["origin"], dest=r["dest"],
        weight_kg=_to_kg(float(r["weight"]), r["wunit"], float(rules.get("units.lb_per_kg"))),
        tier=r["tier"].lower(), ready_h=hours(r["ready"], cfg), due_h=hours(r["due"], cfg),
        dg=_flag(r["dg"]), cold=_flag(r["cold"]),
        hold_until_h=hours(r["hold_until"], cfg) if r["hold_until"] else None,
        updated_h=hours(r["updated"], cfg), remarks=r["remarks"], account=r["account"],
        shipment_class=r["class"].lower(), status=r["status"].lower(),
        is_key_account=r["account"] in rules.get("key_accounts.ids"),
        source_wunit=r["wunit"].lower(), source_file=source,
    )


def load_shipments(paths: list[Path], hubs: dict[str, Hub], rules: Rules, cfg: TimeConfig,
                   report: LoadReport) -> dict[str, Shipment]:
    """Concatenate, reject invalid rows, then latest ``updated`` wins per shipment_id."""
    candidates: dict[str, list[tuple[float, int, Shipment, DroppedRow]]] = {}
    seq = 0
    ids_seen: set[str] = set()
    for path in paths:
        for line, r in enumerate(_rows(path, SHIPMENT_COLUMNS), start=2):
            report.shipment_rows += 1
            ids_seen.add(r["shipment_id"])
            ref = DroppedRow(path.name, line, r["shipment_id"], "")
            try:
                s = _parse_shipment(r, hubs, rules, cfg, path.name)
            except ValueError as e:
                report.rejected.append(DroppedRow(path.name, line, r["shipment_id"], str(e)))
                continue
            report.weights_in_lb += s.source_wunit == "lb"
            report.day_first_holds += bool(r["hold_until"]) and "/" in r["hold_until"]
            seq += 1
            candidates.setdefault(s.shipment_id, []).append((s.updated_h, seq, s, ref))
    report.unique_shipment_ids = len(ids_seen)

    shipments: dict[str, Shipment] = {}
    for sid, rows in candidates.items():
        rows.sort(key=lambda t: (t[0], t[1]))  # by updated, then file order
        *older, (_, _, latest, latest_ref) = rows
        for *_, ref in older:
            report.superseded.append(DroppedRow(ref.file, ref.line, sid, "older row; a later 'updated' row wins"))
        if latest.status == "cancelled":
            report.cancelled.append(DroppedRow(latest_ref.file, latest_ref.line, sid, "latest row has status = cancelled"))
            continue
        shipments[sid] = latest
    return dict(sorted(shipments.items()))


def load_network(data_dir: Path = DATA_DIR, rules: Rules | None = None,
                 extra_shipment_files: list[Path] | None = None) -> Network:
    """Load everything. ``extra_shipment_files`` = e.g. the hour-5 shipments_update.csv,
    which arrives in a backend working folder, never inside data/."""
    rules = rules or load_rules()
    cfg = TimeConfig.from_rules(rules)
    net_dir = data_dir / "network"
    report = LoadReport()
    hubs = load_hubs(net_dir / "hub_aliases.csv")
    corridors = load_corridors(net_dir / "lane_aliases.csv")
    legs = load_legs(net_dir / "legs.csv", hubs, rules, cfg, report)
    shipment_files = [net_dir / "shipments.csv", *(extra_shipment_files or [])]
    shipments = load_shipments(shipment_files, hubs, rules, cfg, report)
    return Network(hubs=hubs, corridors=corridors, legs=legs, shipments=shipments, report=report)
