"""Operator commands. Run `python -m app.cli --help`.

Commands that change the database use OWNER_DATABASE_URL, which the web service never sees.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import sys
import time

import psycopg

from app import db as store
from app.config import Settings
from app.engine.rules import LOCK_FILE, RuleError, RuleVersion, load_payloads
from app.integrations import crm


def lock_rules() -> None:
    """Pin new versions. Refuses to re-pin one that is already published."""
    lock = json.loads(LOCK_FILE.read_text("utf-8")) if LOCK_FILE.exists() else {}
    for payload in load_payloads():
        rule = RuleVersion.from_payload(payload)
        if lock.get(rule.version_id, rule.sha256) != rule.sha256:
            raise RuleError(f"{rule.version_id} is published and was edited; add a new version instead")
        lock[rule.version_id] = rule.sha256
    LOCK_FILE.write_text(json.dumps(dict(sorted(lock.items())), indent=2) + "\n", "utf-8")
    print(f"locked {len(lock)} rule versions")


def owner() -> str:
    return os.environ["OWNER_DATABASE_URL"]


def run_worker(once: bool) -> None:
    settings = Settings.from_env()
    db = store.Database(settings.database_url, size=2)
    while True:
        with db.shared() as conn:
            tenants = conn.execute("SELECT * FROM tenants WHERE crm_url IS NOT NULL").fetchall()
        for tenant in tenants:
            crm.deliver_due(db, tenant, settings.secret_key)
        if once:
            db.close()
            return
        time.sleep(30)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("lock-rules", help="pin new rule versions in the lock file")
    sub.add_parser("migrate", help="apply database migrations")
    sub.add_parser("publish-rules", help="copy locked rules into the database")
    p = sub.add_parser("approve-rule", help="record that a person checked a rule; production ignores unapproved rules")
    p.add_argument("version_id"); p.add_argument("--by", required=True)
    p = sub.add_parser("withdraw-rule", help="switch off a wrong rule and list the estimates it touched")
    p.add_argument("version_id"); p.add_argument("--reason", required=True)
    p = sub.add_parser("create-tenant", help="add an installer; prints the keys once")
    for name in ("name", "timezone", "contact-line"):
        p.add_argument("--" + name, required=True)
    for name in ("mailing-address", "price-low", "price-high"):
        p.add_argument("--" + name)
    p = sub.add_parser("set-calendar", help="store a Google refresh token, typed at a hidden prompt")
    p.add_argument("tenant_id"); p.add_argument("--calendar-id", required=True)
    p = sub.add_parser("set-crm", help="set the CRM webhook; prints the signing secret once")
    p.add_argument("tenant_id"); p.add_argument("--url", required=True)
    p = sub.add_parser("worker", help="deliver queued CRM webhooks")
    p.add_argument("--once", action="store_true")
    a = parser.parse_args(argv)

    if a.command == "lock-rules":
        lock_rules()
    elif a.command == "migrate":
        print("applied:", store.migrate(owner()) or "nothing new")
    elif a.command == "publish-rules":
        print("published:", store.publish_rules(owner()) or "nothing new")
    elif a.command == "approve-rule":
        with psycopg.connect(owner()) as conn:
            conn.execute("INSERT INTO rule_approvals (version_id, approved_by) VALUES (%s, %s)", (a.version_id, a.by))
        print(f"{a.version_id} approved by {a.by}")
    elif a.command == "withdraw-rule":
        with psycopg.connect(owner()) as conn:
            conn.execute("INSERT INTO rule_withdrawals (version_id, reason) VALUES (%s, %s)", (a.version_id, a.reason))
            rows = conn.execute("SELECT t.name, count(*) FROM estimates e JOIN tenants t ON t.id = e.tenant_id "
                                "WHERE rule_version = %s GROUP BY t.name ORDER BY t.name", (a.version_id,)).fetchall()
        print(f"{a.version_id} withdrawn. Estimates to correct:", dict(rows) or "none")
    elif a.command == "create-tenant":
        print(json.dumps(store.create_tenant(owner(), name=a.name, timezone=a.timezone, contact_line=a.contact_line,
                                             mailing_address=a.mailing_address, price_low=a.price_low, price_high=a.price_high), indent=2))
    elif a.command == "set-calendar":
        token = store.encrypt(os.environ["SECRET_KEY"], getpass.getpass("Google refresh token: "))
        with psycopg.connect(owner()) as conn:
            conn.execute("UPDATE tenants SET calendar_id = %s, calendar_token = %s WHERE id = %s", (a.calendar_id, token, a.tenant_id))
    elif a.command == "set-crm":
        crm.public_address(a.url)
        secret = secrets.token_urlsafe(32)
        with psycopg.connect(owner()) as conn:
            conn.execute("UPDATE tenants SET crm_url = %s, crm_secret = %s WHERE id = %s",
                         (a.url, store.encrypt(os.environ["SECRET_KEY"], secret), a.tenant_id))
        print("signing secret:", secret)
    elif a.command == "worker":
        run_worker(a.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
