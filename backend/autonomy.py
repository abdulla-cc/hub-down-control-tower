"""Autonomy policy: the BA's levels (config/autonomy.yaml) applied in the backend.

Why in the backend and not only in the UI (BA question 5): a "never" action must be
impossible through any door: API, automation or Ask the Tower. ``resolve`` is the single
place that turns an action into its level and approver; ``assert_allowed`` refuses the
blocked ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from backend.rules import CONFIG_DIR, Rules

AUTONOMY_PATH = CONFIG_DIR / "autonomy.yaml"
LEVELS = ("L0", "L1", "L2", "L3", "never")


class AutonomyError(ValueError):
    """autonomy.yaml is malformed or points at an unknown person."""


class BlockedAction(PermissionError):
    """The policy says the app must never do this."""

    def __init__(self, key: str, owner: str, why: str):
        super().__init__(f"'{key}' is never done by the app (owner: {owner}). {why}")
        self.key, self.owner, self.why = key, owner, why


@dataclass(frozen=True)
class Person:
    name: str
    role: str
    ext: str | None


@dataclass(frozen=True)
class Decision:
    policy_key: str
    level: str  # L0..L3 or "never"
    approver: Person | None
    fallback: Person | None
    fallback_after_min: int | None
    why: str

    @property
    def blocked(self) -> bool:
        return self.level == "never"

    @property
    def badge(self) -> str:
        """UI badge text, e.g. 'L2 · needs Aisha Rahman (4401)'."""
        if self.blocked:
            return "Never · blocked"
        if self.approver is None:
            return self.level
        ext = f" ({self.approver.ext})" if self.approver.ext else ""
        return f"{self.level} · needs {self.approver.name}{ext}"


ROLE_NAMES = {
    "duty_manager": "Duty manager",
    "network_lead": "Network control lead",
    "customs_liaison": "Customs liaison",
    "security_desk": "Security",
    "medical_hotline": "Medical hotline",
    "account_manager": "Account manager",
}


@dataclass(frozen=True)
class AutonomyPolicy:
    source: str
    actions: dict[str, dict[str, Any]]
    action_types: dict[str, Any]
    rules: Rules

    # ------------------------------------------------------------------ people
    def person(self, key: str, account: str | None = None) -> Person:
        if key == "account_manager":
            managers = self.rules.get("contacts.account_managers")
            if account not in managers:
                raise AutonomyError(f"no account manager for account {account!r} (KAC-2026 covers A00-A09)")
            return Person(managers[account], ROLE_NAMES[key], None)  # ESC-2026 lists no extension
        contact = self.rules.get(f"contacts.{key}")
        return Person(contact["name"], ROLE_NAMES.get(key, key), contact.get("ext"))

    # ------------------------------------------------------------------ lookup
    def policy_key(self, action_type: str, about: str | None = None) -> str:
        target = self.action_types.get(action_type)
        if isinstance(target, dict):
            if about not in target:
                raise AutonomyError(f"{action_type} needs 'about' in {sorted(target)}")
            target = target[about]
        if target is None:
            raise AutonomyError(f"unknown action type {action_type!r}")
        return target

    def resolve(self, key: str, account: str | None = None, uncertain: bool = False) -> Decision:
        entry = self.actions[key]
        if uncertain and "when_uncertain" in entry:
            entry = {**entry, **entry["when_uncertain"]}
        level = entry["level"]
        if level == "never":
            return Decision(key, level, None, None, None, entry.get("why", ""))
        approver = self.person(entry["approver"], account) if entry.get("approver") else None
        fb = entry.get("fallback")
        fallback = self.person(fb["approver"], account) if fb else None
        return Decision(key, level, approver, fallback, fb["after_min"] if fb else None, entry.get("why", ""))

    def resolve_type(self, action_type: str, about: str | None = None, account: str | None = None,
                     uncertain: bool = False) -> Decision:
        return self.resolve(self.policy_key(action_type, about), account, uncertain)

    def assert_allowed(self, key: str) -> None:
        entry = self.actions[key]
        if entry["level"] == "never":
            raise BlockedAction(key, str(entry.get("owner")), entry.get("why", ""))


def _validate(policy: AutonomyPolicy) -> None:
    for key, entry in policy.actions.items():
        if entry.get("level") not in LEVELS:
            raise AutonomyError(f"{key}: level must be one of {LEVELS}")
        if entry["level"] == "never":
            if not entry.get("owner"):
                raise AutonomyError(f"{key}: a 'never' action must name its owner")
            continue
        if entry["level"] in ("L1", "L2") and not entry.get("approver"):
            raise AutonomyError(f"{key}: {entry['level']} needs an approver")
        refs = [entry.get("approver"), entry.get("decided_by"),
                (entry.get("when_uncertain") or {}).get("approver"), (entry.get("fallback") or {}).get("approver")]
        for ref in filter(None, refs):
            if ref != "account_manager" and f"contacts.{ref}" not in policy.rules:
                raise AutonomyError(f"{key}: unknown person '{ref}' (expected a contacts.* key in rules.yaml)")
        if "when_uncertain" in entry and entry["when_uncertain"].get("level") not in LEVELS:
            raise AutonomyError(f"{key}: when_uncertain.level must be one of {LEVELS}")
    for action_type, target in policy.action_types.items():
        for t in (target.values() if isinstance(target, dict) else [target]):
            if t not in policy.actions:
                raise AutonomyError(f"action_types.{action_type} -> unknown policy entry '{t}'")


def load_autonomy(rules: Rules, path: Path = AUTONOMY_PATH) -> AutonomyPolicy:
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    policy = AutonomyPolicy(
        source=str(raw.get("source", "")),
        actions=raw.get("actions") or {},
        action_types=raw.get("action_types") or {},
        rules=rules,
    )
    _validate(policy)
    return policy
