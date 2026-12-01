"""Phase 5: actions from the plan and the inbox, decisions, approvals budget, routing."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api.app import API_PREFIX, create_app
from backend.llm import OffLLM


@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(outputs_dir=tmp_path / "out", serve_frontend=False, llm=OffLLM()))


def actions(client, **params):
    return client.get(f"{API_PREFIX}/actions", params={"limit": 1000, **params}).json()


def test_every_required_approval_has_an_action(client):
    data = actions(client)
    refs = {a["approval_ref"] for a in data["items"] if a["approval"]["required"] and a["type"] != "approval_request"}
    exported = {ref for ref, _ in client.app.state.tower.plan.approvals}  # = approvals.csv
    assert refs == exported
    assert data["budget"]["required_total"] == len(exported)


def test_levels_follow_the_ba_policy(client):
    items = actions(client)["items"]
    by = {}
    for a in items:
        by.setdefault((a["type"], a["autonomy"]["policy_key"]), set()).add(a["autonomy_level"])
    assert by[("hold", "leave_priority_undelivered")] == {"L1"}
    assert by[("reroute", "publish_plan")] == {"L2"}
    assert by[("escalation", "medical_delay_alert")] == {"L3"}
    # L3 happens on its own: accepted and routed to the hotline
    med = [a for a in items if a["autonomy"]["policy_key"] == "medical_delay_alert"]
    assert med and all(a["state"] == "accepted" for a in med)
    queue = client.get(f"{API_PREFIX}/routing/queue").json()["items"]
    assert any(q["target"]["name"] == "Medical customers' hotline" for q in queue)
    # never-actions never appear
    assert not any(a["autonomy"]["policy_key"] in ("change_customs_hold", "promise_compensation") for a in items)


def test_publish_plan_names_the_change(client):
    pub = next(a for a in actions(client, type="reroute")["items"] if a["title"].startswith("Publish"))
    assert pub["autonomy"]["badge"] == "L2 · needs Aisha Rahman (4401)"
    assert "shipments change route" in pub["summary"] and "85%" in pub["summary"]


def test_drafts_follow_the_sop(client):
    msgs = actions(client, type="customer_message")["items"]
    drafts = {e: a["draft_message"] for a in msgs for e in a["source_email_ids"]}
    assert "S0202" in drafts["E01"] and "expected delivery" in drafts["E01"]
    assert "ext 4455" in drafts["E02"]                       # medical: offer the hotline (CCS-2.0 §4)
    assert "does not pass Hong Kong" in drafts["E04"]        # A04 clause checked on the real route
    assert "dangerous goods" in drafts["E05"]                # A03 clause checked on the real route
    assert "22:00" in drafts["E12"] and "Meridian" not in drafts["E12"]  # DG ban; no other customer's terms
    assert "spoiled" in drafts["E13"]
    for text in drafts.values():
        assert "(Draft: not sent.)" in text
        assert "we will compensate" not in text.lower() and "release the hold" not in text.lower()
    ka = [a for a in msgs if a["title"].startswith("Status update")]
    assert len(ka) == 10 and all(a["route_to"]["ext"] is None for a in ka)


def test_decisions_survive_a_replan(client):
    tower = client.app.state.tower
    item = next(a for a in actions(client, state="proposed")["items"] if a["type"] == "hold")
    client.post(f"{API_PREFIX}/actions/{item['action_id']}/accept", json={"by": "Aisha Rahman"})
    raw = ("From: Maya Tan <maya.tan@northwind-electronics.example>\nDate: Tue, 01 Dec 2026 12:00:00 +0800\n"
           "Subject: again\n\nAny news on S0202?")
    job = client.post(f"{API_PREFIX}/emails/ingest", json={"raw": raw}).json()["job_id"]
    import time
    for _ in range(600):
        if client.get(f"{API_PREFIX}/jobs/{job}").json()["state"] == "done":
            break
        time.sleep(0.05)
    again = client.get(f"{API_PREFIX}/actions/{item['action_id']}").json()
    assert again["state"] == "accepted"
    assert actions(client)["budget"]["used"] == 1
    assert any(a["title"].startswith("Reply to Maya Tan") and len(a["source_email_ids"]) == 1
               for a in actions(client, type="customer_message")["items"])
    assert tower.plan_rev >= 2
