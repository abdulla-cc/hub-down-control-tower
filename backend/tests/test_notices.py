"""Phase 3a: the rules pipeline on the 37 hour-0 notices (+ the 14 other emails), and on
unseen wording, since the jury drops in emails we have never seen.

EXPECTED_EVENTS is our hand reading of N001-N037 under NHT-1.4 (worked out before the code
ran; see the comments). It is the ground truth for events.json at hour 0.
"""

from __future__ import annotations

import random

import pytest

from backend.emails import RawEmail, load_inbox
from backend.events import export_events
from backend.loader import DATA_DIR, load_network
from backend.notices import NoticeConfig, assess_trust, extract, read_amount
from backend.pipeline import run
from backend.rules import load_rules

EXPECTED_EVENTS = {
    "hub_loss": [
        {"hub": "DAC", "from_h": 6.0, "to_h": 15.0, "factor": 0.5},   # N004 roughly half
        {"hub": "BKK", "from_h": 7.0, "to_h": 25.0, "factor": 0.6},   # N008 range ICT, extended by N024
        {"hub": "SGN", "from_h": 8.0, "to_h": 96.0, "factor": 0.3},   # N003 down 70%, until further notice
        {"hub": "CEB", "from_h": 13.0, "to_h": 26.0, "factor": 0.6},  # N019 replaces N006 (same hub, overlap)
        {"hub": "BOM", "from_h": 15.0, "to_h": 96.0, "factor": 0.6},  # N015 Chhatrapati Shivaji "reduced"
        {"hub": "CGK", "from_h": 16.0, "to_h": 96.0, "factor": 0.5},  # N018 Soekarno-Hatta 4:00PM
        {"hub": "HKG", "from_h": 23.0, "to_h": 35.0, "factor": 0.6},  # N034 about 60% (not the earlier 70%)
        {"hub": "PEN", "from_h": 24.0, "to_h": 39.0, "factor": 0.6},  # N029 Z times
        {"hub": "HAN", "from_h": 31.0, "to_h": 42.0, "factor": 0.6},  # N010 range, Z times
        {"hub": "MNL", "from_h": 65.0, "to_h": 81.0, "factor": 0.8},  # N028
    ],
    "cancellations": [
        {"origin": "BKK", "dest": "BOM", "mode": "road", "from_h": 3.0, "to_h": 13.0},   # N009 no zone = MYT
        {"origin": "SIN", "dest": "DAC", "mode": "road", "from_h": 3.0, "to_h": 20.0},   # N001 SGT
        {"origin": "HAN", "dest": "PEN", "mode": "road", "from_h": 9.0, "to_h": 20.0},   # N004
        {"origin": "HKG", "dest": "SUB", "mode": "air", "from_h": 9.0, "to_h": 20.0},    # N004
        {"origin": "CGK", "dest": "MNL", "mode": "road", "from_h": 11.0, "to_h": 23.0},  # N020 Corridor Alpha x8
        {"origin": "HKG", "dest": "SUB", "mode": "road", "from_h": 11.0, "to_h": 23.0},
        {"origin": "MNL", "dest": "CGK", "mode": "road", "from_h": 11.0, "to_h": 23.0},
        {"origin": "PEN", "dest": "SIN", "mode": "road", "from_h": 11.0, "to_h": 23.0},
        {"origin": "SGN", "dest": "TPE", "mode": "road", "from_h": 11.0, "to_h": 23.0},
        {"origin": "SIN", "dest": "PEN", "mode": "road", "from_h": 11.0, "to_h": 23.0},
        {"origin": "SUB", "dest": "HKG", "mode": "road", "from_h": 11.0, "to_h": 23.0},
        {"origin": "TPE", "dest": "SGN", "mode": "road", "from_h": 11.0, "to_h": 23.0},
        {"origin": "KUL", "dest": "PEN", "mode": "road", "from_h": 13.0, "to_h": 31.0},  # N016 4 h after, 18 h
        {"origin": "CGK", "dest": "MNL", "mode": "air", "from_h": 16.0, "to_h": 38.0},   # N030
        {"origin": "CEB", "dest": "TPE", "mode": "road", "from_h": 18.0, "to_h": 30.0},  # N022 replaces N012 road
        {"origin": "CEB", "dest": "TPE", "mode": "air", "from_h": 21.0, "to_h": 33.0},   # N012 flights part stays
        {"origin": "HKG", "dest": "SUB", "mode": "road", "from_h": 26.0, "to_h": 37.0},  # N034 (no overlap w/ N020)
        {"origin": "PEN", "dest": "KUL", "mode": "air", "from_h": 26.0, "to_h": 37.0},   # N034
        {"origin": "SIN", "dest": "BKK", "mode": "road", "from_h": 28.0, "to_h": 41.0},  # N037 6 h after, 13 h
    ],
}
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
