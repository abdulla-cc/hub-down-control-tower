"""Hour-5 release: supplied archive, policy boundaries, merge provenance, API flows."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import API_PREFIX, create_app
from backend.costs import CostModel
from backend.llm import OffLLM
from backend.planner import Planner
from backend.release import ReleaseError, read_release
from backend.rules import REPO_ROOT, load_rules

ARCHIVE = REPO_ROOT / "releases" / "Teams_Hour5_Release.zip"


@pytest.fixture(scope="module")
def released():
    client = TestClient(create_app(serve_frontend=False, llm=OffLLM()))
    raw = ARCHIVE.read_bytes()
    result = client.post(API_PREFIX + "/releases", files={"file": (ARCHIVE.name, raw, "application/zip")})
    assert result.status_code == 202, result.text
    return client, raw, result.json()["job_id"]


def test_archive_and_memo_are_validated():
    bundle = read_release(ARCHIVE.read_bytes(), load_rules(overrides_path=None))
    assert len(bundle.emails) == 91
    assert {name.split("_")[0] for name, _ in bundle.emails} >= {"E15", "E22", "N038", "N120"}
    assert {key: entry["value"] for key, entry in bundle.overrides.items()} == {
        "dg.road_ban_start_local_h": 21, "perishable.spoilage_limit_h": 30,
        "approvals.free_per_event": 15, "storage.free_h": 8,
    }
    with pytest.raises(ReleaseError):
        read_release(b"not a zip", load_rules(overrides_path=None))


def test_import_is_idempotent_and_preserves_email_sources(released):
    client, raw, job_id = released
    first = client.get(f"{API_PREFIX}/jobs/{job_id}").json()
    assert first["state"] == "done" and first["result"]["emails_added"] == 91
    before = client.get(API_PREFIX + "/health").json()["rev"]
    again = client.post(API_PREFIX + "/releases", files={"file": (ARCHIVE.name, raw, "application/zip")})
    assert again.status_code == 202 and again.json()["job_id"] == job_id
    assert client.get(API_PREFIX + "/health").json()["rev"] == before
    state = client.app.state.tower
    assert len([e for e in state.emails.values() if e.source == "hour5"]) == 91
    assert state.emails["N043"].published_h > state.emails["N029"].published_h
    assert state.result.resolution.changes["N043"][0]["from_email_id"] == "N029"
    assert state.result.processed["E19"].trust.trust == "suspicious"
    before_retraction = client.get(API_PREFIX + "/network?h=24.5").json()
    after_retraction = client.get(API_PREFIX + "/network?h=25.5").json()
    assert next(h for h in before_retraction["hubs"] if h["code"] == "PEN")["event_id"] == "EV-0029"
    assert next(h for h in after_retraction["hubs"] if h["code"] == "PEN")["event_id"] != "EV-0029"
    assert state.index.get("PUM-4 header").status == "current"
    assert "2026-12-01" in state.index.get("PUM-4 header").text


def test_shipment_merge_cancellation_and_provenance(released):
    client, _, _ = released
    state = client.app.state.tower
    counts = client.get(API_PREFIX + "/releases").json()["result"]["shipments"]
    assert counts == {"active_total": 2880, "new": 260, "updated": 89, "cancelled": 30,
                      "rejected_rows": 6, "superseded_update_rows": 6}
    assert "S2340" not in state.network.shipments
    assert any(x.shipment_id == "S2340" and x.file == "shipments_update.csv"
               for x in state.network.report.cancelled)
    assert any(s.source_file == "shipments_update.csv" for s in state.network.shipments.values())
    assert len(state.base_network.shipments) == 2650


def test_policy_effective_time_costs_and_chat(released):
    client, _, _ = released
    state = client.app.state.tower
    assert state.rules_at(4.999).get("approvals.free_per_event") == 25
    assert state.rules_at(5).get("approvals.free_per_event") == 15
    assert state.rules_at(4.999).get("storage.free_h") == 12
    assert state.rules_at(5).get("storage.free_h") == 8
    assert CostModel(state.rules_at(5)).storage(100, 8) == 0
    assert CostModel(state.rules_at(5)).storage(100, 9) == pytest.approx(10)
    assert CostModel(state.rules_at(4.999)).storage(100, 9) == 0
    assert CostModel(state.rules_at(5)).approvals_cost(16) == (100, 0)
    assert CostModel(state.rules_at(4.999)).approvals_cost(16) == (0, 0)
    planner = Planner(state.network, state.rules, [])
    assert planner._night(21) and not planner._night(6) and not planner._night(20.999)
    assert state.rules.get("perishable.spoilage_limit_h") == 30
    perish = replace(next(s for s in state.network.shipments.values() if s.shipment_class == "perishable"),
                     ready_h=0, due_h=96, weight_kg=10)
    sample_leg = next(iter(state.network.legs.values()))
    at_limit = replace(sample_leg, depart_h=0, arrive_h=30)
    after_limit = replace(sample_leg, depart_h=0, arrive_h=30.01)
    assert not any(line.component == "spoilage" for line in CostModel(state.rules).shipment_lines(perish, [at_limit], 0))
    assert any(line.component == "spoilage" for line in CostModel(state.rules).shipment_lines(perish, [after_limit], 0))
    for h, version, value in ((4.999, "NOH-3.2", "22:00"), (5, "PUM-4", "21:00")):
        answer = client.post(API_PREFIX + "/chat", json={
            "question": "When is dangerous goods road transport banned?", "context": {"h": h}}).json()
        assert answer["used_version"] == version and value in answer["answer"]
    for question, value in (("How many free approval requests per event?", "15"),
                            ("How many hours of free storage?", "8"),
                            ("When is a perishable shipment spoiled?", "30")):
        answer = client.post(API_PREFIX + "/chat", json={"question": question,
                                                           "context": {"h": 5}}).json()
        assert answer["used_version"] == "PUM-4" and value in answer["answer"]
        assert any(c["doc_id"] == "PUM-4" for c in answer["citations"])
    version = client.post(API_PREFIX + "/chat", json={
        "question": "Is the FAQ still valid for free approvals?", "context": {"h": 5}}).json()
    assert version["used_version"] == "PUM-4" and "15" in version["answer"]
    cancelled = client.post(API_PREFIX + "/chat", json={
        "question": "Can S2340 be routed?", "context": {"h": 5}}).json()
    assert "cancelled" in cancelled["answer"].lower() and "shipments_update.csv" in cancelled["answer"]


def test_api_recomputes_impact_and_budget(released):
    client, _, _ = released
    client.post(API_PREFIX + "/clock", json={"hour": 4.99, "playing": False})
    assert client.get(API_PREFIX + "/approvals/budget").json()["free"] == 25
    assert client.get(API_PREFIX + "/meta").json()["rules_version"] == "NOH-3.2/TPS-3.2"
    before = client.get(API_PREFIX + "/impact?h=4.99").json()
    new_id = next(s.shipment_id for s in client.app.state.tower.network.shipments.values()
                  if s.shipment_id not in client.app.state.tower.base_network.shipments)
    assert client.get(f"{API_PREFIX}/shipments/{new_id}").status_code == 404
    client.post(API_PREFIX + "/clock", json={"hour": 5, "playing": False})
    assert client.get(API_PREFIX + "/approvals/budget").json()["free"] == 15
    assert client.get(API_PREFIX + "/meta").json()["rules_version"] == "PUM-4"
    after = client.get(API_PREFIX + "/impact?h=5").json()
    assert client.get(f"{API_PREFIX}/shipments/{new_id}").status_code == 200
    assert before["plan_rev"] == after["plan_rev"]  # both are a view of this release revision
    assert after["service"]["shipments"] >= before["service"]["shipments"]
    actions = client.get(API_PREFIX + "/actions?limit=1000").json()["items"]
    publish = next(a for a in actions if a["title"].startswith("Publish the re-plan"))
    assert "A01" in publish["summary"] and "A04" in publish["summary"]
    assert "all at or above" not in publish["summary"]
    requiring_approval = next(a for a in actions if a["approval"]["required"])
    assert any(c["doc_id"] == "PUM-4" and c["section"] == "§3"
               for c in requiring_approval["rule_citations"])


def test_reset_restores_original_sources(released):
    client, raw, _ = released
    client.post(API_PREFIX + "/admin/reset")
    assert client.get(API_PREFIX + "/releases").json()["applied"] is False
    assert client.get(API_PREFIX + "/health").json()["rules_version"] == "NOH-3.2/TPS-3.2"
    assert len(client.app.state.tower.network.shipments) == 2650
    assert len([e for e in client.app.state.tower.emails.values() if e.source == "hour5"]) == 0
    assert client.post(API_PREFIX + "/releases", files={"file": (ARCHIVE.name, raw, "application/zip")}).status_code == 202
