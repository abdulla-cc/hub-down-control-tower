"""Phase 1 tests: every timestamp format in the data → hours from 1 Dec 00:00 MYT."""

import pytest

from backend.rules import load_rules
from backend.timeutil import TimeConfig, hours, to_iso


@pytest.fixture(scope="module")
def cfg():
    return TimeConfig.from_rules(load_rules(overrides_path=None))


@pytest.mark.parametrize("text, expected", [
    ("2026-12-01T00:00:00+08:00", 0.0),          # window start
    ("2026-12-01T02:00:00+08:00", 2.0),          # ISO with offset (most legs, all shipments)
    ("2026-12-03T09:00:00Z", 65.0),              # Z = UTC (237 legs): 09:00Z = 17:00 MYT on 3 Dec
    ("2026-12-01T02:00:00", 2.0),                # no zone label = MYT (Team Handbook §5)
    ("01/12/2026 18:00", 18.0),                  # day-first: 1 Dec, not 12 Jan
    ("03/12/2026 14:00", 62.0),                  # Team Handbook §5 example: 3 December
    ("01/12/2026 18:00 SGT", 18.0),              # NHT-1.4 §4: SGT = UTC+8
    ("01/12/2026 18:00 ICT", 19.0),              # ICT = UTC+7 -> one hour later in MYT
    ("01/12/2026 18:00 IST", 20.5),              # IST = UTC+5:30
    ("05/12/2026 00:00", 96.0),                  # window end
])
def test_formats(cfg, text, expected):
    assert hours(text, cfg) == pytest.approx(expected)


@pytest.mark.parametrize("bad", ["", "tomorrow", "2026-13-01T00:00", "01/12/2026 18:00 XYZ"])
def test_rejects_unreadable(cfg, bad):
    with pytest.raises(ValueError):
        hours(bad, cfg)


def test_iso_round_trip(cfg):
    assert to_iso(18.0, cfg) == "2026-12-01T18:00:00+08:00"
    assert hours(to_iso(65.5, cfg), cfg) == pytest.approx(65.5)
