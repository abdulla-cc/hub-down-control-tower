"""Phase 0 tests: config/rules.yaml is complete, sourced, traceable and overridable.

Run from the repo root:  python -m pytest backend/tests -q
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import pytest

from backend.rules import REPO_ROOT, RulesError, load_rules

KB_DIR = REPO_ROOT / "data" / "knowledge_base"
LEGS_CSV = REPO_ROOT / "data" / "network" / "legs.csv"

# Current documents only (CLAUDE.md "which document wins"). OPB-2.1, FAQ-2025 and the
# 08a/b/c incident reports must never be the source of a rule value.
ALLOWED_SOURCES = ("NOH-3.2", "TPS-3.2", "NHT-1.4", "KAC-2026", "CCS-2.0", "ESC-2026", "Team Handbook")

# Keys the interface contract (docs/INTERFACE_CONTRACT.md §11) promises to keep.
CONTRACT_KEYS = [
    "hub.starts_per_hour",
    "medical.max_transit_wait_h",
    "approvals.free_per_event",
    "approvals.extra_request_cost",
    "approvals.missing_required_cost",
    "approvals.thin_departure_pct",
    "key_accounts.min_delivered_pct",
]

# Values that are converted from the document's wording (50% -> 0.5, 2 hours -> 120 min,
# +5:30 -> 5.5, "1 Dec 2026 00:00 MYT" -> ISO), so the literal is not in the text.
NOT_LITERAL_IN_DOC = {
    "time.window_start_iso",
    "time.zone_offsets_h",
    "notice.amount_words",
    "reply.ack_minutes",
    "notice.closed_factor",   # our reading of "closed", flagged uncertain
    "notice.trusted_domain",  # the address, not text from the document
}


@pytest.fixture(scope="module")
def rules():
    return load_rules(overrides_path=None)


def _kb_docs() -> dict[str, str]:
    """Map 'NOH-3.2' -> document text, using each file's 'Document ID:' header."""
    docs = {}
    for path in KB_DIR.glob("*.md"):
        text = path.read_text(encoding="utf-8")
        m = re.search(r"Document ID:\s*([A-Z]+-[\d.]+)", text)
        if m:
            docs[m.group(1)] = text
    return docs


def _section_text(doc: str, ref: str) -> str:
    """'§8' -> body of '## 8. ...'; 'A01' -> body of '## A01 ...'; '' -> whole doc."""
    if not ref:
        return doc
    head = rf"## {re.escape(ref[1:])}\." if ref.startswith("§") else rf"## {re.escape(ref)}\b"
    m = re.search(head + r".*?(?=\n## |\Z)", doc, flags=re.S)
    assert m, f"section {ref} not found"
    return m.group(0)


def _scalars(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _scalars(v)
    elif isinstance(value, (bool, list)) or value is None:
        return  # booleans and lists are checked by the tests that use them
    else:
        yield value


def test_every_rule_has_value_and_current_source(rules):
    assert len(rules.keys()) >= 50
    for key in rules.keys():
        r = rules.rule(key)
        assert r.source.startswith(ALLOWED_SOURCES), f"{key}: source '{r.source}' is not a current document"


def test_contract_keys_exist(rules):
    for key in CONTRACT_KEYS:
        assert key in rules, f"contract §11 key missing: {key}"


def test_values_are_traceable_to_their_cited_section(rules):
    """Each number/name must literally appear in the section it cites (commas ignored)."""
    docs = _kb_docs()
    checked = 0
    for key in rules.keys():
        r = rules.rule(key)
        if key in NOT_LITERAL_IN_DOC or r.source.startswith("Team Handbook"):
            continue
        doc_id, _, ref = r.source.partition(" ")
        assert doc_id in docs, f"{key}: no knowledge-base document with ID {doc_id}"
        text = re.sub(r"(\d),(\d{3})", r"\1\2", _section_text(docs[doc_id], ref))
        for v in _scalars(r.value):
            assert str(v) in text, f"{key}: '{v}' not found in {r.source}"
            checked += 1
    assert checked >= 40


def test_unknown_key_names_itself(rules):
    with pytest.raises(KeyError, match="no.such.rule"):
        rules.get("no.such.rule")


def test_leg_costs_match_tariff(rules):
    """legs.csv repeats the tariff per leg; the cost engine reads rules.yaml, so they must agree."""
    per_kg = rules.get("cost.movement_per_kg")
    fixed = rules.get("cost.departure_fixed")
    with LEGS_CSV.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            assert float(row["cost_per_kg"]) == per_kg[row["mode"]], row["leg_id"]
            assert float(row["fixed_cost"]) == fixed[row["mode"]], row["leg_id"]


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_override_replaces_value_and_keeps_original(rules, tmp_path):
    base = rules.rule("approvals.free_per_event")
    over = _write(tmp_path / "o.yaml", """
version: "memo-v4"
rules:
  approvals.free_per_event: { value: 7, source: "memo-v4 §1" }
""")
    r2 = load_rules(overrides_path=over)
    new = r2.rule("approvals.free_per_event")
    assert new.value == 7 and new.source == "memo-v4 §1"
    assert new.replaced == base
    assert [r.key for r in r2.overridden()] == ["approvals.free_per_event"]
    assert r2.version == "memo-v4"
    assert r2.get("storage.free_h") == rules.get("storage.free_h")  # others untouched


def test_missing_overrides_file_is_fine(tmp_path):
    r = load_rules(overrides_path=tmp_path / "absent.yaml")
    assert r.overridden() == []


@pytest.mark.parametrize("body, msg", [
    ('rules:\n  approvals.free_per_eventt: { value: 7, source: "memo-v4" }\n', "unknown rule"),
    ('rules:\n  approvals.free_per_event: { value: 7 }\n', "needs a 'source'"),
    ('rules:\n  approvals.free_per_event: { source: "memo-v4" }\n', "needs a 'value'"),
])
def test_bad_override_is_rejected(tmp_path, body, msg):
    with pytest.raises(RulesError, match=msg):
        load_rules(overrides_path=_write(tmp_path / "o.yaml", body))
