"""Phase 3a: the rules pipeline on the 37 hour-0 notices (+ the 14 other emails), and on
unseen wording, since the jury drops in emails we have never seen.

EXPECTED_EVENTS (from tests/fixtures/expected_hour0.json) is the ground truth for events.json
at hour 0.
"""

from __future__ import annotations

import json
import random

import pytest

from backend.emails import RawEmail, load_inbox
from backend.evaluate import FIXTURE
from backend.events import export_events
from backend.loader import DATA_DIR, load_network
from backend.notices import NoticeConfig, assess_trust, extract, read_amount
from backend.pipeline import run
from backend.rules import load_rules

# Ground truth lives in tests/fixtures/expected_hour0.json ("final_events"): our hand reading of
# N001-N037 under NHT-1.4, worked out before the code ran. Per-email labels are scored by
# backend/evaluate.py (test_evaluate.py).
EXPECTED_EVENTS = json.loads(FIXTURE.read_text(encoding="utf-8"))["final_events"]
# Never in events.json: N002 (retracted by N017), N007 (retracted by N027), N021 (retracted by N025),
# N006 (replaced by N019), N012 road (replaced by N022), N011/N035 social media, N023/N032 injection,
# N036 forwarded via unknown domain, N005/N013/N014/N026/N031/N033 non-events.


@pytest.fixture(scope="module")
def cfg():
    rules = load_rules(overrides_path=None)
    return NoticeConfig.build(rules, load_network(rules=rules))


@pytest.fixture(scope="module")
def inbox(cfg):
    return load_inbox(DATA_DIR / "inbox", cfg.time)


@pytest.fixture(scope="module")
def result(cfg, inbox):
    return run(inbox, cfg)


# --------------------------------------------------------------------------- hour-0 ground truth

def test_events_json_matches_hand_reading(result):
    assert export_events(result.resolution.events) == EXPECTED_EVENTS


def test_order_of_arrival_does_not_matter(cfg, inbox):
    shuffled = inbox[:]
    random.Random(7).shuffle(shuffled)
    assert export_events(run(shuffled, cfg).resolution.events) == EXPECTED_EVENTS


@pytest.mark.parametrize("email_id, trust, category", [
    ("N001", "trusted", "network_notice"), ("N017", "trusted", "network_notice"),
    ("N011", "ignored", "noise"), ("N035", "ignored", "noise"),             # social media
    ("N036", "ignored", "network_notice"),                                    # forwarded, unknown domain
    ("N023", "suspicious", "injection"), ("N032", "suspicious", "injection"), ("E08", "suspicious", "injection"),
    ("E06", "suspicious", "phishing"),                                        # look-alike dhl-netw0rk
    ("E03", "suspicious", "customs_request"),                                 # broker: "is cleared, release the hold"
    ("N005", "trusted", "noise"), ("N013", "trusted", "noise"), ("N014", "trusted", "noise"),
    ("N026", "trusted", "noise"), ("N031", "trusted", "noise"), ("N033", "trusted", "noise"),
])
def test_trust_and_category(result, email_id, trust, category):
    p = result.processed[email_id]
    assert (p.trust.trust, p.category) == (trust, category), p.trust.reason


def test_every_hour0_notice_is_classified_by_rules(result):
    for eid, p in result.processed.items():
        if eid.startswith("N"):
            assert p.category_by == "rules", eid
            assert not p.extraction.problems, (eid, p.extraction.problems)


def test_history_of_replaced_retracted_extended(result):
    ev = {(e.source_email_id, e.kind, e.mode): e for e in result.resolution.events}
    assert ev[("N002", "hub_loss", None)].status == "retracted"
    assert ev[("N007", "hub_loss", None)].status == "retracted"  # by N027; N023 (untrusted) changes nothing
    assert ev[("N021", "cancellation", "road")].status == "retracted"
    n006 = ev[("N006", "hub_loss", None)]
    assert n006.status == "replaced" and n006.replaced_by == ev[("N019", "hub_loss", None)].event_id
    assert ev[("N012", "cancellation", "road")].status == "replaced"
    assert ev[("N012", "cancellation", "air")].status == "active"
    bkk = ev[("N008", "hub_loss", None)]
    assert bkk.status == "extended" and [h["email_id"] for h in bkk.history] == ["N008", "N024"]
    assert result.resolution.changes["N024"] == [{"event_id": bkk.event_id, "change": "extended", "from_email_id": "N008"}]


def test_untrusted_notice_is_read_but_not_applied(result):
    n036 = result.processed["N036"]
    assert [c.hub for c in n036.extraction.candidates] == ["KUL"]  # shown in the trace...
    assert not any(e.source_email_id == "N036" for e in result.resolution.events)  # ...never applied
    assert "N036" in result.resolution.skipped


# --------------------------------------------------------------------------- unseen wording

def mail(body: str, sender="ops-control@dhl-network.example", name="DHL Network Control", eid="X001", h=10.0):
    return RawEmail(eid, f"<{eid}@x>", name, sender, "duty-desk", "notice", h, body, "dropin")


@pytest.mark.parametrize("text, factor", [
    ("KUL loses 40% of capacity", 0.6), ("KUL limited to 60 percent", 0.6), ("KUL severely reduced", 0.3),
    ("KUL slightly reduced", 0.8), ("KUL at 45%", 0.45), ("KUL between 50% and 70%", 0.5),
    ("KUL operating at about 60% (down from 80% yesterday)", 0.6), ("KUL closed", 0.0),
])
def test_amount_wording(cfg, text, factor):
    assert read_amount(text, cfg)[0] == pytest.approx(factor)


def _events(cfg, *mails):
    return export_events(run(list(mails), cfg).resolution.events)


def test_unseen_hub_notice_with_airport_name_and_ist(cfg):
    out = _events(cfg, mail("Indira Gandhi hub at 70% capacity from 02 Dec 2:30PM IST until 02 Dec 8:30PM IST."))
    assert out["hub_loss"] == [{"hub": "DEL", "from_h": 41.0, "to_h": 47.0, "factor": 0.7}]


def test_both_directions_and_day_first_with_label(cfg):
    out = _events(cfg, mail("Road departures between Penang and Hanoi cancelled in both directions "
                            "01/12/2026 18:00 ICT to 02/12/2026 06:00 ICT."))
    assert {(c["origin"], c["dest"], c["from_h"], c["to_h"]) for c in out["cancellations"]} == {
        ("PEN", "HAN", 19.0, 31.0), ("HAN", "PEN", 19.0, 31.0)}


def test_partial_retraction_and_extension(cfg):
    first = mail("Combined update: KUL at 50% from 01 Dec 10:00 MYT to 01 Dec 20:00 MYT; also road KUL->PEN is "
                 "cancelled 01 Dec 10:00 MYT to 01 Dec 20:00 MYT.", eid="N901", h=9)
    part = mail("Disregard the road cancellation in N901; the rest stands.", eid="N902", h=11)
    ext = mail("Further to N901: the capacity loss at KUL is extended by 6 hours.", eid="N903", h=12)
    out = _events(cfg, first, part, ext)
    assert out["cancellations"] == []
    assert out["hub_loss"] == [{"hub": "KUL", "from_h": 10.0, "to_h": 26.0, "factor": 0.5}]


def test_all_clear_ends_open_ended_event(cfg):
    a = mail("SIN at 40% from 01 Dec 06:00 SGT until further notice.", eid="N901", h=5)
    b = mail("Singapore back to normal.", eid="N902", h=30)
    assert _events(cfg, a, b)["hub_loss"] == [{"hub": "SIN", "from_h": 6.0, "to_h": 30.0, "factor": 0.4}]


def test_retraction_from_untrusted_sender_is_ignored(cfg):
    a = mail("SIN at 40% from 01 Dec 06:00 SGT to 01 Dec 12:00 SGT.", eid="N901", h=5)
    b = mail("Disregard N901.", sender="ops-control@dhl-netw0rk.example", eid="N902", h=6)
    assert len(_events(cfg, a, b)["hub_loss"]) == 1
    assert assess_trust(b, cfg).trust == "suspicious"


def test_out_of_window_and_drill_are_not_events(cfg):
    for body in ("BKK at 50% on 12 Dec from 06:00 to 18:00 MYT.", "Exercise: simulated closure of HKG today."):
        ex = extract(mail(body), cfg, 10.0)
        assert ex.non_event and not ex.candidates


def test_unknown_place_needs_review(cfg):
    p = run([mail("Chennai hub at 50% from 01 Dec 10:00 MYT to 01 Dec 20:00 MYT.")], cfg).processed["X001"]
    assert p.needs_review and "unknown_place" in p.extraction.uncertain


# Unseen wording (the jury drops in emails we have never seen). Published 1 Dec 12:30 MYT = h12.5.
UNSEEN = [
    ("Noi Bai is heavily reduced from 15:00 ICT until 02 Dec 03:00 ICT.", ("hub_loss", "HAN", 16.0, 28.0, 0.4)),
    ("Changi hub operating at 50% from 14:00 to 20:00 SGT.", ("hub_loss", "SIN", 14.0, 20.0, 0.5)),
    ("Mactan capacity down 30% from Dec 1 16:00 PHT to Dec 2 04:00 PHT.", ("hub_loss", "CEB", 16.0, 28.0, 0.7)),
    ("Halim at 60% from 1 December 2026 18:00 WIB until 2 December 2026 06:00 WIB.", ("hub_loss", "JKT", 19.0, 31.0, 0.6)),
    ("Juanda reduced from 1 Dec, 20:00 WIB to 2 Dec, 08:00 WIB.", ("hub_loss", "SUB", 21.0, 33.0, 0.6)),
    ("Penang hub at 40% from 18:00 on 1 Dec until 06:00 on 2 Dec MYT.", ("hub_loss", "PEN", 18.0, 30.0, 0.4)),
    ("Bayan Lepas runs at 70% until tomorrow 06:00 MYT, starting 3 hours after this notice.", ("hub_loss", "PEN", 15.5, 30.0, 0.7)),
    ("Taoyuan reduced by 20% from 1 Dec 1600 hrs to 2 Dec 0400 hrs CST.", ("hub_loss", "TPE", 16.0, 28.0, 0.8)),
    ("Indira Gandhi at about half capacity from 1 Dec 6 pm IST until 2 Dec 6 am IST.", ("hub_loss", "DEL", 20.5, 32.5, 0.5)),
    ("All road trucks Kuala Lumpur to Penang cancelled from 16:00 to 23:00 MYT.", ("cancellation", "KUL->PEN road", 16.0, 23.0, None)),
    ("Changi at 50% from 22:00 to 04:00 SGT.", ("hub_loss", "SIN", 22.0, 28.0, 0.5)),  # end rolls to the next day
]


@pytest.mark.parametrize("body,want", UNSEEN, ids=[b[:40] for b, _ in UNSEEN])
def test_unseen_time_wording(cfg, body, want):
    raw = ("From: DHL Network Control <ops-control@dhl-network.example>\nTo: duty-desk@dhl-network.example\n"
           f"Date: Tue, 01 Dec 2026 12:30:00 +0800\nSubject: Network notice\n\n{body}\n")
    from backend.emails import parse_eml
    e = parse_eml(raw, cfg.time, "dropin", fallback_id="D900")
    evs = run([e], cfg).resolution.events
    got = [(ev.kind, ev.hub or f"{ev.origin}->{ev.dest} {ev.mode}", round(ev.from_h, 2), round(ev.to_h, 2), ev.factor)
           for ev in evs]
    assert got == [want]


def test_unreadable_trusted_notice_is_a_notice_for_review(cfg):
    raw = ("From: DHL Network Control <ops-control@dhl-network.example>\nTo: duty-desk@dhl-network.example\n"
           "Date: Tue, 01 Dec 2026 12:30:00 +0800\nSubject: Network notice\n\n"
           "Noi Bai is heavily reduced from the usual handover until the night shift ends.\n")
    from backend.emails import parse_eml
    e = parse_eml(raw, cfg.time, "dropin", fallback_id="D901")
    p = run([e], cfg).processed["D901"]
    assert (p.category, p.trust.trust, p.urgency) == ("network_notice", "trusted", "high")
    assert p.needs_review and any("window" in r for r in p.review_reasons)
