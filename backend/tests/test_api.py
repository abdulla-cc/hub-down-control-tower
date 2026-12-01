"""Phase 2: every contract endpoint answers in the contract's shape; the flows teammates
build on (clock, change feed, drop-in, accept → budget → routing) work end to end."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api.app import API_PREFIX, create_app
from backend.loader import DATA_DIR


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def fake():
    return FakeClock()


@pytest.fixture()
def client(fake, tmp_path):
    app = create_app(outputs_dir=tmp_path / "outputs", now=fake, serve_frontend=False)
    return TestClient(app)


def get(client, path, **params):
    r = client.get(API_PREFIX + path, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_health_meta(client):
    h = get(client, "/health")
    assert h["status"] == "ok" and h["data_loaded"] and h["llm"] == {"provider": "off", "available": False}
    assert h["placeholders"]
    meta = get(client, "/meta")
    assert len(meta["hubs"]) == 16 and len(meta["corridors"]) == 4
    assert meta["window"]["max_h"] == 96
    assert {k["account"] for k in meta["key_accounts"]} == {f"A0{i}" for i in range(10)}
    assert "not_planned" in meta["enums"]["shipment_status"]


def test_clock_starts_paused_and_plays(client, fake):
    c = get(client, "/clock")
    assert (c["hour"], c["playing"], c["speed"]) == (0.0, False, 1)
    r = client.post(API_PREFIX + "/clock", json={"playing": True, "speed": 60})
    assert r.status_code == 200
    fake.t += 90  # 90 real seconds at 60x (1 simulated hour per real second) = 90 h
    assert get(client, "/clock")["hour"] == pytest.approx(90.0)
    client.post(API_PREFIX + "/clock", json={"hour": 10, "speed": 1})
    fake.t += 90  # 90 real seconds at 1x (1 simulated minute per real second) = 1.5 h
    assert get(client, "/clock")["hour"] == pytest.approx(11.5)
    fake.t += 10_000  # runs past the window end -> stops at 96
    c = get(client, "/clock")
    assert c["hour"] == 96 and not c["playing"]


@pytest.mark.parametrize("body", [{"speed": 2}, {"hour": 97}, {"hour": -1}])
def test_clock_rejects_bad_values_with_envelope(client, body):
    r = client.post(API_PREFIX + "/clock", json=body)
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"


def test_inbox_replay_follows_clock(client):
    assert get(client, "/emails")["total"] == 1  # only N001 is published at h0
    all_ = get(client, "/emails", until_h=96)
    assert all_["total"] == 51
    hours = [e["published_h"] for e in all_["items"]]
    assert hours == sorted(hours)
    n001 = next(e for e in all_["items"] if e["email_id"] == "N001")
    assert n001["tag"]["trust"] == "trusted" and n001["tag"]["needs_review"]
    e08 = next(e for e in all_["items"] if e["email_id"] == "E08")
    assert e08["tag"]["trust"] == "ignored"
    d = get(client, "/emails/N024")
    assert "Update to N008" in d["email"]["body"]
    assert [ev["event_id"] for ev in d["related_events"]] == ["EV-0004"]


def test_drop_in_batch_sorted_and_feed(client):
    rev0 = get(client, "/health")["rev"]
    late = ("From: DHL Network Control <ops-control@dhl-network.example>\nDate: Tue, 01 Dec 2026 20:00:00 +0800\n"
            "Subject: test late\n\nKUL at 50% capacity.")
    early = ("From: DHL Network Control <ops-control@dhl-network.example>\nDate: Tue, 01 Dec 2026 03:00:00 +0800\n"
             "Subject: test early\n\nPEN at 50% capacity.")
    r = client.post(API_PREFIX + "/emails/ingest", json={"raws": [late, early]})
    assert r.status_code == 202, r.text
    body = r.json()
    assert len(body["email_ids"]) == 2
    first = get(client, "/emails/" + body["email_ids"][0])["email"]
    assert first["subject"] == "test early"  # published-time order
    assert get(client, "/jobs/" + body["job_id"])["state"] == "done"
    feed = get(client, "/changes", since_rev=rev0)
    assert any(c["kind"] == "email" and c["ids"] == body["email_ids"] for c in feed["changes"])
    # drop-ins show even when ahead of the clock (clock is at h0)
    assert set(body["email_ids"]) <= {e["email_id"] for e in get(client, "/emails")["items"]}


def test_drop_in_eml_upload_and_errors(client):
    raw = (DATA_DIR / "inbox" / "E01_12010210.eml").read_bytes()
    r = client.post(API_PREFIX + "/emails/ingest", files={"file": ("copy.eml", raw, "message/rfc822")})
    assert r.status_code == 202
    assert r.json()["email_id"].startswith("D")  # E01 exists already -> new id
    r = client.post(API_PREFIX + "/emails/ingest", files={"file": ("x.txt", b"hi", "text/plain")})
    assert r.status_code == 415
    r = client.post(API_PREFIX + "/emails/ingest", json={"raw": "Subject: no sender\n\nbody"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "parse_failed"


def test_network_at_hour(client):
    n = get(client, "/network", h=12)
    bkk = next(x for x in n["hubs"] if x["code"] == "BKK")
    assert bkk["factor"] == 0.6 and bkk["starts_per_hour"] == 18 and bkk["source_email_id"] == "N008"
    assert "L0688" in n["departures_cancelled"]  # SIN->DAC road dep h6, inside N001 window h3-h20
    assert get(client, "/network", h=0)["summary"]["hubs_reduced"] == 0
    assert all(x["factor"] == 1.0 for x in get(client, "/network", h=12)["hubs"] if x["code"] == "DEL")  # retracted
    assert client.get(API_PREFIX + "/network", params={"h": 120}).status_code == 400
    ev = get(client, "/events", status="retracted")
    assert [e["source_email_id"] for e in ev["items"]] == ["N002"]


def test_jury_task_3_accept_changes_budget_and_routes(client):
    lst = get(client, "/actions", state="proposed")
    act = next(a for a in lst["items"] if a["approval_ref"] == "leg:L0456")
    assert act["autonomy"]["badge"] == "L2 · needs Aisha Rahman (4401)"
    before = lst["budget"]
    assert before["missing_required"] == 1 and before["used"] == 0

    r = client.post(f"{API_PREFIX}/actions/{act['action_id']}/accept", json={"by": "Aisha Rahman"})
    assert r.status_code == 200, r.text
    after = r.json()["budget"]
    assert after["used"] == before["used"] + 1
    assert after["remaining_free"] == before["remaining_free"] - 1
    assert after["missing_required"] == 0

    queue = get(client, "/routing/queue")["items"]
    targets = {q["target"]["name"] for q in queue}
    assert "Aisha Rahman" in targets and "Hub Security Desk" in targets  # E08 report was L3 = automatic
    again = client.post(f"{API_PREFIX}/actions/{act['action_id']}/accept", json={"by": "x"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "conflict"


def test_customer_message_routes_to_account_manager_and_reject(client):
    msg = next(a for a in get(client, "/actions")["items"] if a["type"] == "customer_message")
    assert msg["route_to"]["name"] == "Farah Idris" and msg["route_to"]["ext"] is None
    assert msg["autonomy"]["fallback_name"] == "Aisha Rahman" and msg["autonomy"]["fallback_after_min"] == 20
    r = client.post(f"{API_PREFIX}/actions/{msg['action_id']}/reject", json={"by": "Farah Idris", "reason": "wait"})
    assert r.status_code == 200 and r.json()["action"]["state"] == "rejected"
    r = client.post(f"{API_PREFIX}/actions/ACT-0001/reject", json={"by": "x", "reason": ""})
    assert r.status_code == 400


def test_routing_ack(client):
    item = get(client, "/routing/queue")["items"][0]
    r = client.post(f"{API_PREFIX}/routing/{item['routing_id']}/ack", json={"state": "handed_over"})
    assert r.status_code == 200 and r.json()["state"] == "handed_over"
    assert client.post(f"{API_PREFIX}/routing/{item['routing_id']}/ack", json={"state": "handed_over"}).status_code == 409


def test_shipments(client):
    s = get(client, "/shipments/S0202")
    assert (s["origin"], s["dest"], s["class"], s["status"]) == ("SIN", "CGK", "standard", "not_planned")
    assert s["ready_iso"] == "2026-12-01T11:00:00+08:00"
    assert get(client, "/shipments/S0056")["flags"] == ["remarks_injection"]
    r = client.get(API_PREFIX + "/shipments/S9366")
    assert r.status_code == 404 and "rejected" in r.json()["error"]["message"]
    page = get(client, "/shipments", q="S17", limit=5)
    assert page["total"] > 5 and len(page["items"]) == 5
    assert all(x["is_key_account"] for x in get(client, "/shipments", key_account=True, limit=50)["items"])


def test_chat_export_stubs_and_501(client, tmp_path):
    c = client.post(API_PREFIX + "/chat", json={"question": "May S1760 wait 8 h at SIN?"}).json()
    assert c["not_found"] and c["composed_by"] == "fallback"
    assert client.post(API_PREFIX + "/chat", json={"question": ""}).status_code == 400
    e = client.post(API_PREFIX + "/export").json()
    assert [f["path"] for f in e["files"]] == ["outputs/plan.csv", "outputs/approvals.csv", "outputs/events.json"]
    assert (tmp_path / "outputs" / "plan.csv").read_text().strip() == "shipment_id,step,leg_id"
    for path in ("/stream",):
        assert client.get(API_PREFIX + path).status_code == 501
    assert client.post(API_PREFIX + "/releases").json()["error"]["code"] == "not_implemented"


def test_feed_full_reload_and_reset(client):
    assert get(client, "/changes", since_rev=0)["full_reload"] is False
    rev = client.post(API_PREFIX + "/admin/reset").json()["rev"]
    assert rev == get(client, "/health")["rev"]


def test_cors_for_vite_dev_server(client):
    r = client.get(API_PREFIX + "/health", headers={"Origin": "http://localhost:5173"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
    r = client.get(API_PREFIX + "/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers
