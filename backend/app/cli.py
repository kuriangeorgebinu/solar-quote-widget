"""Operator commands. Run `python -m app.cli --help`."""
from __future__ import annotations

import argparse
import json
import sys

from app.engine.rules import LOCK_FILE, RuleError, RuleVersion, canonical_hash, load_payloads


def lock_rules() -> None:
    """Pin new versions. Refuses to re-pin one that is already published."""
    lock = json.loads(LOCK_FILE.read_text("utf-8")) if LOCK_FILE.exists() else {}
    for payload in load_payloads():
        rule = RuleVersion.from_payload(payload)
        if lock.get(rule.version_id, rule.sha256) != canonical_hash(payload):
            raise RuleError(f"{rule.version_id} is published and was edited; add a new version instead")
        lock[rule.version_id] = rule.sha256
    LOCK_FILE.write_text(json.dumps(dict(sorted(lock.items())), indent=2) + "\n", "utf-8")
    print(f"locked {len(lock)} rule versions")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("lock-rules", help="pin new rule versions")
    args = parser.parse_args(argv)
    if args.command == "lock-rules":
        lock_rules()
    return 0


if __name__ == "__main__":
    sys.exit(main())
