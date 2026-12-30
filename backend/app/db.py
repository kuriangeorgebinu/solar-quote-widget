from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from cryptography.fernet import Fernet
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.engine.rules import LOCK_FILE, RuleBook, RuleVersion, load_payloads, verify_lock

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
Conn = psycopg.Connection[dict[str, Any]]


class Database:
    def __init__(self, url: str, size: int = 8):
        self.pool = ConnectionPool(url, min_size=1, max_size=size, kwargs={"row_factory": dict_row}, open=True)

    def close(self) -> None:
        self.pool.close()

    @contextmanager
    def shared(self) -> Iterator[Conn]:
        """No tenant set, so tenant tables look empty."""
        with self.pool.connection() as conn:
            yield conn

    @contextmanager
    def tenant(self, tenant_id: UUID) -> Iterator[Conn]:
        """One transaction. The setting is local to it, so a pooled connection cannot leak it."""
        with self.pool.connection() as conn:
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
            yield conn


def migrate(owner_url: str) -> list[str]:
    applied = []
    with psycopg.connect(owner_url) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(724001)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                conn.execute(path.read_text("utf-8"))  # type: ignore[arg-type]
                conn.execute("INSERT INTO schema_migrations VALUES (%s)", (path.name,))
                applied.append(path.name)
    return applied


def publish_rules(owner_url: str) -> list[str]:
    """Copy locked rule files into the database. A version already there must match exactly."""
    payloads = load_payloads()
    verify_lock(payloads, json.loads(LOCK_FILE.read_text("utf-8")))
    added = []
    with psycopg.connect(owner_url) as conn:
        stored = dict(conn.execute("SELECT version_id, sha256 FROM rule_versions").fetchall())
        for payload in payloads:
            r = RuleVersion.from_payload(payload)
            if r.version_id in stored:
                if stored[r.version_id] != r.sha256:
                    raise RuntimeError(f"{r.version_id} in the database differs from the file")
                continue
            conn.execute(
                "INSERT INTO rule_versions (version_id, province, effective_from, effective_to, payload, sha256) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (r.version_id, r.province, r.effective_from, r.effective_to, json.dumps(payload), r.sha256))
            added.append(r.version_id)
    return added


def load_rulebook(conn: Conn, require_approval: bool) -> RuleBook:
    rows = conn.execute(
        "SELECT v.payload, v.sha256, a.version_id IS NOT NULL AS approved, w.version_id IS NOT NULL AS withdrawn "
        "FROM rule_versions v LEFT JOIN rule_approvals a USING (version_id) "
        "LEFT JOIN rule_withdrawals w USING (version_id)").fetchall()
    rules, off = [], []
    for row in rows:
        rule = RuleVersion.from_payload(row["payload"])
        if rule.sha256 != row["sha256"]:
            raise RuntimeError(f"stored rule {rule.version_id} fails its checksum")
        rules.append(rule)
        if row["withdrawn"] or (require_approval and not row["approved"]):
            off.append(rule.version_id)
    return RuleBook(rules, off)


def hash_key(key: str) -> str:
    return sha256(key.encode()).hexdigest()


def create_tenant(owner_url: str, *, name: str, timezone: str, contact_line: str, mailing_address: str | None = None,
                  price_low: str | None = None, price_high: str | None = None) -> dict[str, str]:
    widget, admin = "wk_" + secrets.token_urlsafe(18), "ak_" + secrets.token_urlsafe(32)
    with psycopg.connect(owner_url) as conn:
        row = conn.execute(
            "INSERT INTO tenants (name, timezone, contact_line, mailing_address, price_low, price_high, widget_key, "
            "admin_key_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (name, timezone, contact_line, mailing_address, price_low, price_high, widget, hash_key(admin))).fetchone()
    assert row
    return {"id": str(row[0]), "widget_key": widget, "admin_key": admin}


def encrypt(secret_key: str, value: str) -> bytes:
    return Fernet(secret_key).encrypt(value.encode())


def decrypt(secret_key: str, value: bytes) -> str:
    return Fernet(secret_key).decrypt(value).decode()
