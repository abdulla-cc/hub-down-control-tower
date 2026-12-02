"""Phase 3d: the shared BM25 index. Question set: tests/fixtures/retrieval_questions.json."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.emails import load_inbox
from backend.loader import DATA_DIR, load_network
from backend.retrieval import (CURRENT, HISTORICAL, OUTDATED, SUPERSEDED, Index, build_index, chunk_document,
                               document_header, document_register, kb_passages)
from backend.rules import REPO_ROOT, load_rules
from backend.timeutil import TimeConfig

QUESTIONS = json.loads((REPO_ROOT / "tests" / "fixtures" / "retrieval_questions.json").read_text(encoding="utf-8"))["questions"]


@pytest.fixture(scope="module")
def index() -> Index:
    rules = load_rules(overrides_path=None)
    net = load_network(rules=rules)
    return build_index(net, load_inbox(DATA_DIR / "inbox", TimeConfig.from_rules(rules)))


def test_every_document_is_chunked_with_its_status():
    by_doc: dict[str, set] = {}
    for p in kb_passages():
        by_doc.setdefault(p.doc_id, set()).add(p.status)
    assert by_doc == {
        "NOH-3.2": {CURRENT}, "TPS-3.2": {CURRENT}, "NHT-1.4": {CURRENT}, "KAC-2026": {CURRENT},
        "CCS-2.0": {CURRENT}, "ESC-2026": {CURRENT}, "OPB-2.1": {SUPERSEDED}, "FAQ-2025": {OUTDATED},
        "INC-2024-017": {HISTORICAL}, "INC-2025-006": {HISTORICAL}, "INC-2025-021": {HISTORICAL},
    }
    pids = {p.pid for p in kb_passages()}
    assert {"NOH-3.2 §8", "KAC-2026 A02", "KAC-2026 preamble", "FAQ-2025 Q2",
            "INC-2025-006 Rules in force then", "ESC-2026 Duty manager (approvals)"} <= pids


answerable = [q for q in QUESTIONS if not q.get("not_found")]


@pytest.mark.parametrize("q", answerable, ids=[q["q"][:40] for q in answerable])
def test_answer_in_top3(index, q):
    res = index.search(q["q"])
    assert not res.not_found
    assert any(h.passage.pid in q["expect"] for h in res.current), [h.passage.pid for h in res.current]


@pytest.mark.parametrize("q", [q for q in answerable if q.get("older")], ids=lambda q: q["q"][:40])
def test_older_versions_come_back_as_replaced(index, q):
    res = index.search(q["q"], k=5)
    older = {h.passage.pid for h in res.older}
    assert set(q["older"]) <= older, older
    assert all(not h.passage.is_current for h in res.older)


@pytest.mark.parametrize("q", [q for q in QUESTIONS if q.get("not_found")], ids=lambda q: q["q"][:40])
def test_not_found(index, q):
    res = index.search(q["q"])
    assert res.not_found and res.current == [] and res.older == []


def test_hit_rate(index):
    hits = sum(any(h.passage.pid in q["expect"] for h in index.search(q["q"]).current) for q in answerable)
    print(f"\nretrieval hit@3: {hits}/{len(answerable)}")
    assert hits == len(answerable)


def test_emails_are_searchable_separately(index):
    res = index.search("Disregard N002 the hub recovered", kinds=("email",))
    assert res.current[0].passage.email_id == "N017"
    assert all(h.passage.kind == "email" for h in res.current)


def test_unseen_document_formats_index_without_code_changes(tmp_path: Path):
    memo = tmp_path / "10_policy_update_memo_v4.md"
    memo.write_text("# Policy Update Memo\nDocument ID: MEMO-4 | Version 4 | Effective 2026-12-01 | Status: current\n\n"
                    "## 1. Approvals\nFree requests per event change.\n\n## 2. Storage\nFree storage window changes.\n",
                    encoding="utf-8")
    note = tmp_path / "ba_note.md"
    note.write_text("# BA note\nStatus: current\nCards: card 4 flips.\nRisk: approvals budget.\n", encoding="utf-8")
    assert [p.pid for p in chunk_document(memo)] == ["MEMO-4 §1", "MEMO-4 §2"]
    assert [p.section for p in chunk_document(note)] == ["Cards", "Risk"]


def test_document_register_is_each_documents_own_status_line(index):
    reg = {p.doc_id: p for p in document_register()}
    assert len(reg) == 11
    assert reg["FAQ-2025"].status == OUTDATED and "OUTDATED in places" in reg["FAQ-2025"].text
    assert reg["OPB-2.1"].status == SUPERSEDED and "SUPERSEDED IN PART" in reg["OPB-2.1"].text
    assert reg["INC-2024-017"].status == HISTORICAL
    assert reg["NOH-3.2"].status == CURRENT
    # citable by id, but not part of the BM25 corpus (search scores stay as calibrated)
    assert index.get("FAQ-2025 header").section == "header"
    assert all(p.kind != "register" for p in index.passages)


def test_a_new_document_joins_the_register_without_code_changes(tmp_path: Path):
    memo = tmp_path / "10_policy_update_memo_v4.md"
    memo.write_text("# Policy Update Memo\nDocument ID: MEMO-4 | Version 4 | Effective 2026-12-01 | Status: current\n\n"
                    "## 1. Approvals\nFree requests per event change.\n", encoding="utf-8")
    p = document_header(memo)
    assert (p.pid, p.status, p.version, p.date) == ("MEMO-4 header", CURRENT, "4", "2026-12-01")
    assert [x.pid for x in document_register(tmp_path)] == ["MEMO-4 header"]
