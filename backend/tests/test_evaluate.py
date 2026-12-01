"""Phase 3b: the pipeline against the hand-labelled hour-0 set (tests/fixtures/expected_hour0.json).

What must stay at 100% (rules, deterministic): trust, every entity field, events per email,
applied, events.json, and the category of notices. The category of other mail (customer,
broker, internal questions) is the LLM's job (Phase 3c); it is reported, not enforced yet.
Full report: python -m backend.evaluate
"""

import json

import pytest

from backend.evaluate import FIELDS, FIXTURE, format_report, run_evaluation
from backend.loader import DATA_DIR

RULE_FIELDS = [f for f in FIELDS if f != "category"]


@pytest.fixture(scope="module")
def report():
    return run_evaluation()


def test_fixture_covers_every_hour0_email():
    labels = json.loads(FIXTURE.read_text(encoding="utf-8"))["emails"]
    ids = {p.name.split("_")[0] for p in (DATA_DIR / "inbox").glob("*.eml")}
    assert set(labels) == ids and len(ids) == 51


def test_events_json_exact(report):
    assert report.final_events_match, report.final_events_diff


@pytest.mark.parametrize("field", RULE_FIELDS)
def test_rule_fields_are_exact(report, field):
    assert report.pct(field) == 100.0, format_report(report)


def test_notice_categories_exact(report):
    assert report.pct("category", "notices") == 100.0, format_report(report)


def test_other_mail_category_is_tracked(report):
    ok, n = report.by_group["other mail"]["category"]
    assert n == 10  # baseline 0/10 before the LLM step; Phase 3c raises the bar
    print(f"\nother-mail category accuracy: {ok}/{n}")
