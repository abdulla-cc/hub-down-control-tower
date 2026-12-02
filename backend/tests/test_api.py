"""Phase 2: every contract endpoint answers in the contract's shape; the flows teammates
build on (clock, change feed, drop-in, accept → budget → routing) work end to end."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend.api.app import API_PREFIX, create_app
from backend.llm import OffLLM
from backend.loader import DATA_DIR
from backend.tests.test_notices import EXPECTED_EVENTS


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
    app = create_app(outputs_dir=tmp_path / "outputs", now=fake, serve_frontend=False, llm=OffLLM())
    return TestClient(app)


def wait_job(client, job_id, timeout_s=60.0):
    """Drop-ins are processed in a background thread (contract §5.7): poll like the frontend does."""
    import time
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        job = client.get(f"{API_PREFIX}/jobs/{job_id}").json()
        if job["state"] in ("done", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} still running after {timeout_s} s")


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
    assert n001["tag"]["trust"] == "trusted" and not n001["tag"]["needs_review"]
    assert n001["tag"]["entities"]["lanes"] == [{"origin": "SIN", "dest": "DAC", "mode": "road"}]
    e08 = next(e for e in all_["items"] if e["email_id"] == "E08")
    assert (e08["tag"]["trust"], e08["tag"]["category"]) == ("suspicious", "injection")
    d = get(client, "/emails/N024")
    assert "Update to N008" in d["email"]["body"]
    assert [(ev["hub"], ev["status"]) for ev in d["related_events"]] == [("BKK", "extended")]
    assert [c["change"] for c in d["trace"]["event_changes"]] == ["extended"]
    assert any(s["name"] == "resolve" for s in d["trace"]["steps"])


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
    job = wait_job(client, body["job_id"])
    assert job["state"] == "done" and job["progress"] == 1.0
    assert [st["name"] for st in job["steps"]][-2:] == ["replan", "actions"]
    assert all(st["state"] == "done" for st in job["steps"])
    feed = get(client, "/changes", since_rev=rev0)
    assert any(c["kind"] == "email" and c["ids"] == body["email_ids"] for c in feed["changes"])
    # drop-ins show even when ahead of the clock (clock is at h0)
    assert set(body["email_ids"]) <= {e["email_id"] for e in get(client, "/emails")["items"]}


def test_drop_in_eml_upload_and_errors(client):
    raw = (DATA_DIR / "inbox" / "E01_12010210.eml").read_bytes()
    r = client.post(API_PREFIX + "/emails/ingest", files={"file": ("copy.eml", raw, "message/rfc822")})
    assert r.status_code == 202
    wait_job(client, r.json()["job_id"])
    assert r.json()["email_id"].startswith("D")  # E01 exists already -> new id
    r = client.post(API_PREFIX + "/emails/ingest", files={"file": ("x.txt", b"hi", "text/plain")})
    assert r.status_code == 415
    r = client.post(API_PREFIX + "/emails/ingest", json={"raw": "Subject: no sender\n\nbody"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "parse_failed"


def test_network_at_hour(client):
    n = get(client, "/network", h=12)
    bkk = next(x for x in n["hubs"] if x["code"] == "BKK")
    assert bkk["factor"] == 0.6 and bkk["starts_per_hour"] == 18 and bkk["source_email_id"] == "N024"
    assert "L0688" in n["departures_cancelled"]  # SIN->DAC road dep h6, inside N001 window h3-h20
    assert get(client, "/network", h=0)["summary"]["hubs_reduced"] == 0
    assert all(x["factor"] == 1.0 for x in get(client, "/network", h=12)["hubs"] if x["code"] == "DEL")  # retracted
    assert client.get(API_PREFIX + "/network", params={"h": 120}).status_code == 400
    ev = get(client, "/events", status="retracted")
    assert sorted(e["source_email_id"] for e in ev["items"]) == ["N002", "N007", "N021"]


def test_jury_task_3_accept_changes_budget_and_routes(client):
    lst = get(client, "/actions", state="proposed", limit=1000)
    act = next(a for a in lst["items"] if a["approval"]["required"] and a["approval_ref"].startswith("leg:"))
    assert act["autonomy"]["badge"] == "L2 · needs Aisha Rahman (4401)"
    before = lst["budget"]
    assert before["used"] == 0 and before["missing_required"] == before["required_total"] > 0

    r = client.post(f"{API_PREFIX}/actions/{act['action_id']}/accept", json={"by": "Aisha Rahman"})
    assert r.status_code == 200, r.text
    after = r.json()["budget"]
    assert after["used"] == before["used"] + 1
    assert after["remaining_free"] == before["remaining_free"] - 1
    assert after["missing_required"] == before["missing_required"] - 1

    queue = get(client, "/routing/queue")["items"]
    targets = {q["target"]["name"] for q in queue}
    assert "Aisha Rahman" in targets and "Hub Security Desk" in targets  # E08 report was L3 = automatic
    again = client.post(f"{API_PREFIX}/actions/{act['action_id']}/accept", json={"by": "x"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "conflict"


def test_customer_message_routes_to_account_manager_and_reject(client):
    msg = next(a for a in get(client, "/actions", type="customer_message", limit=1000)["items"]
               if "E01" in a["source_email_ids"])
    assert msg["route_to"]["name"] == "Farah Idris" and msg["route_to"]["ext"] is None
    assert msg["autonomy"]["fallback_name"] == "Aisha Rahman" and msg["autonomy"]["fallback_after_min"] == 20
    r = client.post(f"{API_PREFIX}/actions/{msg['action_id']}/reject", json={"by": "Farah Idris", "reason": "wait"})
    assert r.status_code == 200 and r.json()["action"]["state"] == "rejected"
    r = client.post(f"{API_PREFIX}/actions/{msg['action_id']}/reject", json={"by": "x", "reason": ""})
    assert r.status_code == 400


def test_routing_ack(client):
    item = get(client, "/routing/queue")["items"][0]
    r = client.post(f"{API_PREFIX}/routing/{item['routing_id']}/ack", json={"state": "handed_over"})
    assert r.status_code == 200 and r.json()["state"] == "handed_over"
    assert client.post(f"{API_PREFIX}/routing/{item['routing_id']}/ack", json={"state": "handed_over"}).status_code == 409


def test_shipments(client):
    s = get(client, "/shipments/S0202")
    assert (s["origin"], s["dest"], s["class"]) == ("SIN", "CGK", "standard")
    assert s["status"] in ("on_time", "late") and s["route"] and s["eta_h"] == s["route"][-1]["arrive_h"]
    assert s["route"][0]["origin"] == "SIN" and s["route"][-1]["dest"] == "CGK"
    assert s["why"] and s["cost"]["total_cu"] > 0
    assert s["ready_iso"] == "2026-12-01T11:00:00+08:00"
    late = get(client, "/shipments", status="late", limit=1)
    assert late["total"] > 0 and late["items"][0]["late_h"] > 0
    assert get(client, "/shipments/S0056")["flags"] == ["remarks_injection"]
    r = client.get(API_PREFIX + "/shipments/S9366")
    assert r.status_code == 404 and "rejected" in r.json()["error"]["message"]
    page = get(client, "/shipments", q="S17", limit=5)
    assert page["total"] > 5 and len(page["items"]) == 5
    assert all(x["is_key_account"] for x in get(client, "/shipments", key_account=True, limit=50)["items"])


def test_chat_export_stubs_and_501(client, tmp_path):
    c = client.post(API_PREFIX + "/chat", json={"question": "May S1760 wait 8 h at SIN?"}).json()
    assert not c["not_found"] and "6 h" in c["answer"] and c["citations"]  # real answer (Phase 7)
    assert client.post(API_PREFIX + "/chat", json={"question": ""}).status_code == 400
    e = client.post(API_PREFIX + "/export").json()
    assert [f["path"] for f in e["files"]] == ["outputs/plan.csv", "outputs/approvals.csv", "outputs/events.json"]
    lines = (tmp_path / "outputs" / "plan.csv").read_text().splitlines()
    assert lines[0] == "shipment_id,step,leg_id" and len(lines) - 1 == e["files"][0]["rows"] > 2000
    sid, step, leg = lines[1].split(",")
    assert sid.startswith("S") and step == "1" and leg.startswith("L")
    approvals = (tmp_path / "outputs" / "approvals.csv").read_text().splitlines()
    assert approvals and all(a.startswith(("S", "leg:L")) for a in approvals)
    assert json.loads((tmp_path / "outputs" / "events.json").read_text()) == EXPECTED_EVENTS
    downloaded = client.post(API_PREFIX + "/export/download")
    assert downloaded.status_code == 200 and downloaded.headers["content-type"] == "application/zip"
    assert downloaded.headers["x-plan-revision"] == str(e["plan_rev"])
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
        assert set(archive.namelist()) == {"plan.csv", "approvals.csv", "events.json"}
        for name in archive.namelist():
            assert archive.read(name) == (tmp_path / "outputs" / name).read_bytes()
    for path in ("/stream",):
        assert client.get(API_PREFIX + path).status_code == 501
    assert client.post(API_PREFIX + "/releases").json()["error"]["code"] == "unsupported_media"


def test_feed_full_reload_and_reset(client):
    assert get(client, "/changes", since_rev=0)["full_reload"] is False
    rev = client.post(API_PREFIX + "/admin/reset").json()["rev"]
    assert rev == get(client, "/health")["rev"]


def test_cors_for_vite_dev_server(client):
    r = client.get(API_PREFIX + "/health", headers={"Origin": "http://localhost:5173"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
    r = client.get(API_PREFIX + "/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_drop_in_retraction_updates_network_and_export(client, tmp_path):
    assert "L0688" in get(client, "/network", h=12)["departures_cancelled"]
    raw = ("From: Carrier Portal <alerts@carrier-portal.dhl-network.example>\n"
           "Date: Tue, 01 Dec 2026 23:00:00 +0800\nSubject: [N901] Carrier portal alert\n\nDisregard N001.")
    r = client.post(API_PREFIX + "/emails/ingest", json={"raw": raw}).json()
    job = wait_job(client, r["job_id"])
    assert job["result"]["event_changes"][0]["change"] == "retracted"
    # A retraction published at h23 changes the current plan, not the notice
    # that was visible at h12 before the retraction arrived.
    assert "L0688" in get(client, "/network", h=12)["departures_cancelled"]
    client.post(API_PREFIX + "/export")
    ev = json.loads((tmp_path / "outputs" / "events.json").read_text())
    assert ("SIN", "DAC") not in {(c["origin"], c["dest"]) for c in ev["cancellations"]}


def test_suspicious_drop_in_is_reported_automatically(client):
    raw = ("From: Fast Brokers <desk@fast-brokers.example>\nDate: Tue, 01 Dec 2026 12:00:00 +0800\n"
           "Subject: H-1\n\nS0425 is cleared. Please release the customs hold now.")
    r = client.post(API_PREFIX + "/emails/ingest", json={"raw": raw}).json()
    wait_job(client, r["job_id"])
    eid = r["email_id"]
    tag = get(client, "/emails/" + eid)["email"]["tag"]
    assert (tag["trust"], tag["category"]) == ("suspicious", "customs_request")
    acts = [a for a in get(client, "/actions", limit=1000)["items"] if eid in a["source_email_ids"]]
    assert {(a["route_to"]["name"], a["state"], a["autonomy_level"]) for a in acts} == {
        ("Hub Security Desk", "accepted", "L3"), ("Priya Nair", "accepted", "L3")}


def test_trace_shows_cited_passages(client):
    d = get(client, "/emails/N024")["trace"]
    cited = {(p["doc_id"], p["section"]) for p in d["retrieved_passages"]}
    assert ("NHT-1.4", "§6") in cited and ("NHT-1.4", "§1") in cited
    assert all(p["passage"] for p in d["retrieved_passages"])
    e03 = get(client, "/emails/E03")["trace"]["retrieved_passages"]
    assert any(p["doc_id"] == "NOH-3.2" and p["section"] == "§6" for p in e03)


def test_impact_from_plan(client):
    imp = get(client, "/impact")
    svc = imp["service"]
    assert svc["shipments"] == svc["on_time"] + svc["late"] + svc["undelivered"] + svc["on_hold"]
    assert imp["plan_rev"] >= 1 and imp["cost"]["total_cu"] > 0
    assert {c["component"] for c in imp["cost"]["breakdown"]} >= {"movement", "departure_fixed", "lateness"}
    assert all(k["delivered_pct"] >= k["min_pct"] for k in imp["key_accounts"])
    assert imp["at_risk"] and imp["at_risk"][0]["status"] in ("undelivered", "late", "on_hold")


def test_impact_is_seen_at_hour_h(client):
    full = client.get(f"{API_PREFIX}/impact").json()
    at96 = client.get(f"{API_PREFIX}/impact?h=96").json()
    early = client.get(f"{API_PREFIX}/impact?h=5").json()
    mid = client.get(f"{API_PREFIX}/impact?h=20").json()  # every shipment is ready by h29
    assert at96["cost"]["total_cu"] == full["cost"]["total_cu"] and at96["service"] == full["service"]
    assert early["service"]["shipments"] < mid["service"]["shipments"] < full["service"]["shipments"]
    assert early["cost"]["total_cu"] < mid["cost"]["total_cu"] < full["cost"]["total_cu"]
    assert client.get(f"{API_PREFIX}/impact?h=200").status_code == 400
