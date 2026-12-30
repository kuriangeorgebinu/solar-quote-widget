"""Versioned provincial rules.

A rule version is a JSON file that is never edited after it is published. Its SHA-256 is
pinned in published.lock.json, and the database refuses to update or delete it. To change a
rule, add a new file with a new version_id and run `python -m app.cli lock-rules`.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
VERSIONS_DIR = RULES_DIR / "versions"
LOCK_FILE = RULES_DIR / "published.lock.json"
STATUSES = {"verified", "secondary", "assumption"}


class RuleError(Exception):
    pass


def canonical_hash(payload: Mapping[str, Any]) -> str:
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


@dataclass(frozen=True)
class RuleVersion:
    version_id: str
    province: str
    effective_from: date
    effective_to: date | None
    review_by: date
    params: Mapping[str, Any]
    sha256: str

    @classmethod
    def from_payload(cls, raw: dict[str, Any]) -> RuleVersion:
        end = raw["effective_to"]
        rule = cls(
            version_id=raw["version_id"],
            province=raw["province"],
            effective_from=date.fromisoformat(raw["effective_from"]),
            effective_to=date.fromisoformat(end) if end else None,
            review_by=date.fromisoformat(raw["review_by"]),
            params=_freeze(raw["params"]),
            sha256=canonical_hash(raw),
        )
        for shape in ("monthly_production_shape", "monthly_load_shape"):
            values = [Decimal(v) for v in rule.value(shape)]
            if len(values) != 12 or sum(values) != 1:
                raise RuleError(f"{rule.version_id}: {shape} must be 12 shares that add up to 1")
        return rule

    def value(self, name: str) -> Any:
        return self.params[name]["value"]

    def dec(self, name: str) -> Decimal:
        return Decimal(str(self.value(name)))

    def pair(self, name: str) -> tuple[Decimal, Decimal]:
        v = self.value(name)
        return Decimal(str(v["low"])), Decimal(str(v["high"]))

    def is_effective(self, on: date) -> bool:
        return self.effective_from <= on and (self.effective_to is None or on <= self.effective_to)

    def is_stale(self, on: date) -> bool:
        return on > self.review_by


def load_payloads(directory: Path = VERSIONS_DIR) -> list[dict[str, Any]]:
    return [json.loads(p.read_text("utf-8")) for p in sorted(directory.glob("*.json"))]


def verify_lock(payloads: Iterable[dict[str, Any]], lock: Mapping[str, str]) -> None:
    """Fail if a published version was edited, removed, or added without being locked."""
    actual = {p["version_id"]: canonical_hash(p) for p in payloads}
    for version_id, digest in lock.items():
        if version_id not in actual:
            raise RuleError(f"published rule {version_id} is missing")
        if actual[version_id] != digest:
            raise RuleError(f"published rule {version_id} was edited; add a new version instead")
    unlocked = set(actual) - set(lock)
    if unlocked:
        raise RuleError(f"not locked: {sorted(unlocked)}; run `python -m app.cli lock-rules`")


class RuleBook:
    def __init__(self, rules: Iterable[RuleVersion], withdrawn: Iterable[str] = ()):
        self._withdrawn = frozenset(withdrawn)
        self._rules = {r.version_id: r for r in rules}

    @classmethod
    def from_files(cls, withdrawn: Iterable[str] = ()) -> RuleBook:
        payloads = load_payloads()
        verify_lock(payloads, json.loads(LOCK_FILE.read_text("utf-8")))
        return cls((RuleVersion.from_payload(p) for p in payloads), withdrawn)

    def get(self, version_id: str) -> RuleVersion:
        return self._rules[version_id]

    def select(self, province: str, on: date) -> RuleVersion | None:
        """Newest effective, non-withdrawn version. None means the widget offers booking only."""
        found = [
            r for r in self._rules.values()
            if r.province == province and r.version_id not in self._withdrawn and r.is_effective(on)
        ]
        return max(found, key=lambda r: (r.effective_from, r.version_id), default=None)
