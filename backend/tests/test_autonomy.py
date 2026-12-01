"""config/autonomy.yaml = the BA's Part C table, enforced in the backend."""

from pathlib import Path

import pytest

from backend.autonomy import AutonomyError, BlockedAction, load_autonomy
from backend.rules import load_rules


@pytest.fixture(scope="module")
def rules():
    return load_rules(overrides_path=None)


@pytest.fixture(scope="module")
def policy(rules):
    return load_autonomy(rules)


@pytest.mark.parametrize("key, level", [
    ("tag_email", "L3"), ("ignore_social_media", "L3"), ("report_suspicious", "L3"), ("update_network", "L3"),
    ("recompute_plan", "L3"), ("publish_plan", "L2"), ("request_approval", "L3"),
    ("customer_status_message", "L2"), ("change_customs_hold", "never"), ("promise_compensation", "never"),
    ("apply_rule_change", "L2"), ("leave_priority_undelivered", "L1"), ("medical_delay_alert", "L3"),
])
def test_levels_match_ba_table(policy, key, level):
    assert policy.actions[key]["level"] == level


def test_badge_shows_named_approver(policy):
    assert policy.resolve_type("reroute").badge == "L2 · needs Aisha Rahman (4401)"
    assert policy.resolve("apply_rule_change").badge == "L2 · needs Daniel Ooi (4400)"


def test_uncertain_notice_drops_to_l1(policy):
    assert policy.resolve("update_network").level == "L3"
    d = policy.resolve("update_network", uncertain=True)
    assert d.level == "L1" and d.approver.name == "Aisha Rahman"


def test_customer_message_goes_to_account_manager_without_invented_ext(policy):
    d = policy.resolve_type("customer_message", about="key_account", account="A02")
    assert d.approver.name == "Lina Hashim" and d.approver.ext is None  # ESC-2026 lists none
    assert d.fallback.name == "Aisha Rahman" and d.fallback_after_min == 20
    with pytest.raises(AutonomyError):
        policy.resolve_type("customer_message", about="key_account", account="A40")  # not a key account


def test_never_actions_are_blocked(policy):
    for key in ("change_customs_hold", "promise_compensation"):
        assert policy.resolve(key).blocked
        with pytest.raises(BlockedAction):
            policy.assert_allowed(key)
    # escalating a customs request only alerts the liaison: allowed, the hold is untouched
    d = policy.resolve_type("escalation", about="customs")
    assert d.policy_key == "alert_customs_liaison" and not d.blocked


def test_bad_policy_rejected(rules, tmp_path: Path):
    p = tmp_path / "a.yaml"
    p.write_text("actions:\n  x: { level: L2 }\naction_types: {}\n", encoding="utf-8")
    with pytest.raises(AutonomyError, match="needs an approver"):
        load_autonomy(rules, p)
    p.write_text("actions:\n  x: { level: L2, approver: santa }\naction_types: {}\n", encoding="utf-8")
    with pytest.raises(AutonomyError, match="unknown person"):
        load_autonomy(rules, p)


def test_other_customers_and_undelivered(policy):
    d = policy.resolve_type("customer_message", about="other")
    assert d.level == "L2" and d.approver.name == "Aisha Rahman"
    u = policy.resolve_type("hold", about="undelivered")
    assert u.policy_key == "leave_priority_undelivered" and u.level == "L1"
