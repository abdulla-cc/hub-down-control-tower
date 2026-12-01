"""Phase 3b: accuracy of the email pipeline against hand labels.

    python -m backend.evaluate                       # hour-0 set: tests/fixtures/expected_hour0.json
    python -m backend.evaluate --fixture X --inbox Y  # e.g. the hour-8 batch later

The report is the tracked metric from CLAUDE.md: per field (trust, category, entities,
events) how many of the labelled emails the pipeline gets exactly right, plus every
mismatch with what we expected and what we got. The fixture is only read here and in
tests, never by the app.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path

from backend.emails import load_inbox
from backend.events import export_events
from backend.llm import get_llm
from backend.loader import DATA_DIR, load_network
from backend.notices import NoticeConfig
from backend.pipeline import PipelineResult, run
from backend.rules import REPO_ROOT, load_rules

FIXTURE = REPO_ROOT / "tests" / "fixtures" / "expected_hour0.json"
NOTICE_CATEGORIES = {"network_notice", "noise", "injection", "phishing", "customs_request"}
FIELDS = ["trust", "category", "hubs", "lanes", "shipments", "accounts", "notices", "events", "applied"]


@dataclass
class Report:
    scores: dict[str, list[int]] = field(default_factory=lambda: {f: [0, 0] for f in FIELDS})
    by_group: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    mismatches: list[tuple[str, str, object, object]] = field(default_factory=list)  # (email, field, expected, got)
    final_events_match: bool = False
    final_events_diff: dict = field(default_factory=dict)

    def pct(self, f: str, group: str | None = None) -> float:
        ok, n = (self.by_group[group][f] if group else self.scores[f])
        return 100.0 * ok / n if n else 100.0

    def add(self, email_id: str, group: str, name: str, expected, got) -> None:
        good = expected == got
        for bucket in (self.scores, self.by_group.setdefault(group, {f: [0, 0] for f in FIELDS})):
            bucket[name][0] += good
            bucket[name][1] += 1
        if not good:
            self.mismatches.append((email_id, name, expected, got))


def _event_key(e: dict) -> tuple:
    where = (e["hub"],) if e["kind"] == "hub_loss" else (e["origin"], e["dest"], e["mode"])
    return (e["kind"], *where, round(e["from_h"], 2), round(e["to_h"], 2),
            round(e["factor"], 2) if e.get("factor") is not None else None, e["final_status"])


def _created(result: PipelineResult, email_id: str) -> list[tuple]:
    out = []
    for e in result.resolution.events:
        if e.source_email_id == email_id:
            out.append(_event_key({"kind": e.kind, "hub": e.hub, "origin": e.origin, "dest": e.dest, "mode": e.mode,
                                   "from_h": e.from_h, "to_h": e.stated_to_h, "factor": e.factor,
                                   "final_status": e.status}))
    return sorted(out, key=str)


def evaluate(result: PipelineResult, cfg: NoticeConfig, labels: dict) -> Report:
    rep = Report()
    for eid, exp in labels["emails"].items():
        if eid not in result.processed:
            rep.mismatches.append((eid, "missing", "email in fixture", "not in inbox"))
            continue
        p = result.processed[eid]
        group = "notices" if exp["category"] in NOTICE_CATEGORIES else "other mail"
        rep.add(eid, group, "trust", exp["trust"], p.trust.trust)
        rep.add(eid, group, "category", exp["category"], p.category)
        ent = p.entities(cfg)
        for f in ("hubs", "lanes", "shipments", "accounts", "notices"):
            rep.add(eid, group, f, sorted(exp["entities"][f]), ent[f])
        ev = exp["events"]
        expected_events = sorted((_event_key({**e, "to_h": e["to_h"]}) for e in ev["created"]), key=str)
        got_events = _created(result, eid)
        got_retracts = sorted({c["from_email_id"] for c in result.resolution.changes.get(eid, [])
                               if c["change"] == "retracted"})
        got_extends = sorted({c["from_email_id"] for c in result.resolution.changes.get(eid, [])
                              if c["change"] == "extended" and c["from_email_id"]})
        rep.add(eid, group, "events",
                {"created": expected_events, "retracts": sorted(ev["retracts"]),
                 "extends": sorted(x["ref"] for x in ev["extends"])},
                {"created": got_events, "retracts": got_retracts, "extends": got_extends})
        applied = bool(result.resolution.changes.get(eid))
        rep.add(eid, group, "applied", exp["applied"], applied)

    got_final = export_events(result.resolution.events)
    rep.final_events_match = got_final == labels["final_events"]
    if not rep.final_events_match:
        for k in ("hub_loss", "cancellations"):
            exp_set = {json.dumps(x, sort_keys=True) for x in labels["final_events"][k]}
            got_set = {json.dumps(x, sort_keys=True) for x in got_final[k]}
            rep.final_events_diff[k] = {"missing": sorted(exp_set - got_set), "extra": sorted(got_set - exp_set)}
    return rep


def run_evaluation(fixture: Path = FIXTURE, inbox_dir: Path = DATA_DIR / "inbox", llm=None) -> Report:
    rules = load_rules()
    cfg = NoticeConfig.build(rules, load_network(rules=rules))
    labels = json.loads(fixture.read_text(encoding="utf-8"))
    result = run(load_inbox(inbox_dir, cfg.time), cfg, llm=llm)
    return evaluate(result, cfg, labels)


def format_report(rep: Report) -> str:
    groups = sorted(rep.by_group)
    lines = ["Email pipeline accuracy (exact match per email)", "",
             f"{'field':<10}" + "".join(f"{g:>16}" for g in groups) + f"{'all':>16}"]
    for f in FIELDS:
        cells = []
        for g in groups:
            ok, n = rep.by_group[g][f]
            cells.append(f"{ok}/{n} {rep.pct(f, g):5.1f}%")
        ok, n = rep.scores[f]
        lines.append(f"{f:<10}" + "".join(f"{c:>16}" for c in cells) + f"{f'{ok}/{n} {rep.pct(f):5.1f}%':>16}")
    lines += ["", f"events.json exact match: {'YES' if rep.final_events_match else 'NO'}"]
    if rep.final_events_diff:
        lines.append(json.dumps(rep.final_events_diff, indent=1))
    if rep.mismatches:
        lines += ["", f"Mismatches ({len(rep.mismatches)}):"]
        lines += [f"  {eid:<5} {name:<9} expected={exp}  got={got}" for eid, name, exp, got in rep.mismatches]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixture", type=Path, default=FIXTURE)
    ap.add_argument("--inbox", type=Path, default=DATA_DIR / "inbox")
    args = ap.parse_args()
    llm = get_llm()
    print(f"LLM: {llm.provider} {llm.model} (available: {llm.available})")
    print(format_report(run_evaluation(args.fixture, args.inbox, llm=llm)))


if __name__ == "__main__":
    main()
