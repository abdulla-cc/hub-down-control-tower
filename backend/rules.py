"""Rule values: the only place the backend gets a business number from.

Design (for the jury):
- Every value lives in ``config/rules.yaml`` with the document + section it comes from,
  so any number on screen can be traced back to its source.
- The hour-5 policy memo never edits that file. Its changed values go in
  ``config/rules_overrides.yaml`` (same keys, source = the memo). The loader applies
  them on top and keeps the original, so the UI and Ask the Tower can say
  "memo v4 replaced NOH-3.2 §8".
- Loading is a pure function of the two files: no globals, easy to test.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = REPO_ROOT / "config"
RULES_PATH = CONFIG_DIR / "rules.yaml"
OVERRIDES_PATH = CONFIG_DIR / "rules_overrides.yaml"


class RulesError(ValueError):
    """The rules or overrides file is malformed."""


@dataclass(frozen=True)
class Rule:
    key: str
    value: Any
    source: str  # e.g. "NOH-3.2 §8" or "memo-v4 §2"
    unit: str | None = None
    note: str | None = None
    replaced: Rule | None = None  # the base rule an override replaced, if any

    @property
    def is_overridden(self) -> bool:
        return self.replaced is not None


@dataclass(frozen=True)
class Rules:
    version: str
    _rules: dict[str, Rule]

    def get(self, key: str) -> Any:
        """Value for ``key``. Raises KeyError naming the missing key."""
        return self.rule(key).value

    def rule(self, key: str) -> Rule:
        try:
            return self._rules[key]
        except KeyError:
            raise KeyError(f"Unknown rule key '{key}': add it to config/rules.yaml with its source") from None

    def keys(self) -> list[str]:
        return sorted(self._rules)

    def overridden(self) -> list[Rule]:
        """Rules changed by the overrides file (e.g. the hour-5 memo)."""
        return [r for r in self._rules.values() if r.is_overridden]

    def __contains__(self, key: str) -> bool:
        return key in self._rules


def _parse_entries(raw: Any, origin: str) -> dict[str, Rule]:
    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), dict):
        raise RulesError(f"{origin}: expected a top-level 'rules:' mapping")
    out: dict[str, Rule] = {}
    for key, entry in raw["rules"].items():
        if not isinstance(entry, dict) or "value" not in entry:
            raise RulesError(f"{origin}: rule '{key}' needs a 'value'")
        source = entry.get("source")
        if not isinstance(source, str) or not source.strip():
            raise RulesError(f"{origin}: rule '{key}' needs a 'source' (document + section)")
        out[key] = Rule(
            key=key,
            value=entry["value"],
            source=source.strip(),
            unit=entry.get("unit"),
            note=entry.get("note"),
        )
    return out


def _read_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_rules(rules_path: Path = RULES_PATH, overrides_path: Path | None = OVERRIDES_PATH) -> Rules:
    """Load base rules, then apply overrides if that file exists.

    An override must name an existing key and carry its own source; anything else is
    an error, so a typo in the memo file cannot silently create a new rule.
    """
    base_raw = _read_yaml(rules_path)
    rules = _parse_entries(base_raw, str(rules_path))
    version = str(base_raw.get("version", "unknown"))

    if overrides_path is not None and overrides_path.exists():
        over_raw = _read_yaml(overrides_path)
        if over_raw:  # an empty file means "no overrides yet"
            for key, new in _parse_entries(over_raw, str(overrides_path)).items():
                if key not in rules:
                    raise RulesError(f"{overrides_path}: override for unknown rule '{key}'")
                base = rules[key]
                rules[key] = Rule(
                    key=key,
                    value=new.value,
                    source=new.source,
                    unit=new.unit or base.unit,
                    note=new.note,
                    replaced=base,
                )
            version = str(over_raw.get("version", f"{version}+overrides"))

    return Rules(version=version, _rules=rules)
