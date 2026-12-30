"""CSV export and signed webhook. No paid CRM."""
from __future__ import annotations

import csv
import hmac
import io
import ipaddress
import json
import socket
import time
from collections.abc import Iterable, Sequence
from hashlib import sha256
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.db import Conn, Database, decrypt

MAX_ATTEMPTS = 6


class BadUrl(ValueError):
    pass


def to_csv(rows: Iterable[dict[str, Any]], columns: Sequence[str]) -> str:
    def safe(value: Any) -> str:
        text = "" if value is None else str(value)
        # A homeowner could type "=HYPERLINK(...)" as a name. Stop spreadsheets from running it.
        return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    writer.writerows([safe(r.get(c)) for c in columns] for r in rows)
    return "\ufeff" + out.getvalue()


def public_address(url: str) -> tuple[str, str, int]:
    """Host, one resolved public IP, port. Refuses anything that could reach our own network."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise BadUrl("the webhook must be a plain https address")
    port = parts.port or 443
    try:
        found = {str(info[4][0]) for info in socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)}
    except socket.gaierror as exc:
        raise BadUrl("the webhook address does not exist") from exc
    if not found or not all(ipaddress.ip_address(a).is_global for a in found):
        raise BadUrl("the webhook must point to a public address")
    return parts.hostname, sorted(found)[0], port


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, sha256).hexdigest()


def post_signed(url: str, secret: str, delivery_id: str, payload: Any, http: httpx.Client | None = None) -> None:
    host, address, port = public_address(url)
    parts = urlsplit(url)
    ip = f"[{address}]" if ":" in address else address
    # Connect to the address we just checked, so DNS cannot change in between.
    target = f"https://{ip}:{port}{parts.path or '/'}" + (f"?{parts.query}" if parts.query else "")
    body, stamp = json.dumps(payload, sort_keys=True).encode(), str(int(time.time()))
    client = http or httpx.Client(timeout=10, trust_env=False, follow_redirects=False)
    r = client.post(target, content=body, extensions={"sni_hostname": host}, headers={
        "Host": host if port == 443 else f"{host}:{port}", "Content-Type": "application/json",
        "X-SQW-Delivery": delivery_id, "X-SQW-Timestamp": stamp, "X-SQW-Signature": sign(secret, stamp, body)})
    if not 200 <= r.status_code < 300:
        raise RuntimeError(f"the CRM answered {r.status_code}")


def queue_lead(conn: Conn, tenant: dict[str, Any], lead: dict[str, Any]) -> str:
    estimate = None
    if lead["estimate_id"]:
        row = conn.execute("SELECT id, rule_version, result FROM estimates WHERE id = %s", (lead["estimate_id"],)).fetchone()
        if row:
            estimate = {"id": str(row["id"]), "rule_version": row["rule_version"], "card": row["result"]}
    payload = {"event": "lead", "lead": {k: lead[k] for k in ("name", "email", "phone", "address", "language", "status",
                                                             "qualification")}
               | {"id": str(lead["id"]), "created_at": lead["created_at"].isoformat()}, "estimate": estimate}
    row = conn.execute("INSERT INTO crm_deliveries (tenant_id, lead_id, payload) VALUES (%s, %s, %s) RETURNING id",
                       (tenant["id"], lead["id"], json.dumps(payload))).fetchone()
    assert row
    return str(row["id"])


def deliver_due(db: Database, tenant: dict[str, Any], secret_key: str, post: Any = post_signed) -> int:
    """Send what is due for one installer. SKIP LOCKED lets several workers run safely."""
    if not tenant["crm_url"] or not tenant["crm_secret"]:
        return 0
    sent = 0
    while True:
        with db.tenant(tenant["id"]) as conn:
            row = conn.execute("SELECT * FROM crm_deliveries WHERE status = 'queued' AND next_try_at <= now() "
                               "ORDER BY next_try_at LIMIT 1 FOR UPDATE SKIP LOCKED").fetchone()
            if row is None:
                return sent
            attempts = row["attempts"] + 1
            try:
                post(tenant["crm_url"], decrypt(secret_key, tenant["crm_secret"]), str(row["id"]), row["payload"])
            except Exception as exc:
                conn.execute(
                    "UPDATE crm_deliveries SET attempts = %s, last_error = %s, status = %s, "
                    "next_try_at = now() + make_interval(mins => %s) WHERE id = %s",
                    (attempts, str(exc)[:300], "failed" if attempts >= MAX_ATTEMPTS else "queued", 2 ** attempts, row["id"]))
            else:
                conn.execute("UPDATE crm_deliveries SET attempts = %s, status = 'delivered', last_error = NULL "
                             "WHERE id = %s", (attempts, row["id"]))
                sent += 1
