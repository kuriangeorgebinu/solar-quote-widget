"""Packs in the database: adding files, reading them, and a person's corrections."""
from __future__ import annotations

import json
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from app.db import Conn, Database
from app.packs import reader
from app.packs.intake import MAX_FILE, MAX_FILES, Refused, Scanner, Storage, check_type, safe_name
from app.packs.merge import merge, run_checks
from app.packs.schema import FIELDS, DesignPack, LineItem, Reading, Source, clean_value


class Conflict(Exception):
    pass


def lock_pack(conn: Conn, pack_id: UUID) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM packs WHERE id = %s FOR UPDATE", (pack_id,)).fetchone()
    if row is None:
        raise KeyError("no such pack")
    return row


def add_file(db: Database, tenant: dict[str, Any], pack_id: UUID, name: str, data: bytes, scanner: Scanner, storage: Storage) -> dict[str, Any]:
    if len(data) > MAX_FILE:
        raise Refused("The file is over 25 MB.")
    name = safe_name(name)
    media = check_type(name, data)
    if virus := scanner.scan(data):
        raise Refused(f"The virus scan stopped this file ({virus}).")
    file_id, digest = uuid4(), sha256(data).hexdigest()
    try:
        with db.tenant(tenant["id"]) as conn:
            pack = lock_pack(conn, pack_id)      # one at a time, so ten means ten
            if pack["status"] in ("queued", "reading"):
                raise Conflict("this pack is being read")
            files = conn.execute("SELECT sha256 FROM pack_files WHERE pack_id = %s", (pack_id,)).fetchall()
            if any(f["sha256"] == digest for f in files):
                raise Refused("This file is already in the pack.")
            if len(files) >= MAX_FILES:
                raise Refused(f"A pack holds up to {MAX_FILES} files.")
            conn.execute("INSERT INTO pack_files (id, tenant_id, pack_id, name, media, size_bytes, sha256, scanned_at) "
                         "VALUES (%s, %s, %s, %s, %s, %s, %s, now())", (file_id, tenant["id"], pack_id, name, media, len(data), digest))
            storage.save(tenant["id"], file_id, data)
    except BaseException:
        storage.delete(tenant["id"], file_id)
        raise
    return {"id": str(file_id), "name": name, "media": media, "size_bytes": len(data), "sha256": digest}


def queue(db: Database, tenant: dict[str, Any], pack_id: UUID) -> None:
    with db.tenant(tenant["id"]) as conn:
        pack = lock_pack(conn, pack_id)
        if pack["status"] in ("queued", "reading"):
            return
        if not conn.execute("SELECT 1 FROM pack_files WHERE pack_id = %s LIMIT 1", (pack_id,)).fetchone():
            raise Conflict("add at least one file first")
        conn.execute("UPDATE packs SET status = 'queued', claimed_at = NULL WHERE id = %s", (pack_id,))


def process_next(db: Database, tenant: dict[str, Any], storage: Storage) -> UUID | None:
    """Read one queued pack. A pack left behind by a crashed worker is picked up again after 45 minutes."""
    with db.tenant(tenant["id"]) as conn:
        pack = conn.execute(
            "SELECT * FROM packs WHERE status = 'queued' OR (status = 'reading' AND claimed_at < now() - interval '45 minutes') "
            "ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED").fetchone()
        if pack is None:
            return None
        conn.execute("UPDATE packs SET status = 'reading', claimed_at = now() WHERE id = %s", (pack["id"],))
        files = conn.execute("SELECT * FROM pack_files WHERE pack_id = %s ORDER BY created_at, id", (pack["id"],)).fetchall()

    readings: list[Reading] = []
    items: list[LineItem] = []
    results = []
    for f in files:
        try:
            result = reader.run(storage.path(tenant["id"], f["id"]), f["media"])
        except (reader.ReadFailed, ValueError) as exc:
            results.append((f["id"], "failed", None, {"notes": [str(exc)]}))
            continue
        kind = result["classification"]["kind"]
        source = lambda f=f, kind=kind, **kw: Source(file_id=str(f["id"]), file_name=f["name"], document=kind, **kw)
        for r in result["readings"]:
            confidence = 0.6 if r["method"] == "ocr" else 0.97
            readings.append(Reading(field=r["field"], value=r["value"], tolerance=r["tolerance"], confidence=confidence,
                                    source=source(method=r["method"], page=r["page"], text=r["text"])))
        for i in result["items"]:
            items.append(LineItem(
                code=i["code"], description=i["description"], quantity=i["quantity"], unit=i["unit"],
                                  confidence=0.95 if i["quantity"] else 0.0, source=source(method="spreadsheet", cell=i["cell"], text=i["description"])))
        results.append((f["id"], "read", result["classification"], {"notes": result["notes"], "readings": len(result["readings"]),
                                                                    "items": len(result["items"])}))
    design = merge(readings, items)

    with db.tenant(tenant["id"]) as conn:
        current = lock_pack(conn, pack["id"])
        # A person's answers survive a second read. If the documents now say something else, they are asked again.
        if current["design"]:
            old = DesignPack.model_validate(current["design"])
            for name, state in old.fields.items():
                if state.status == "confirmed":
                    fresh = design.fields[name]
                    if fresh.status == "found" and str(fresh.value) != str(state.value) and str(fresh.value) not in state.candidates:
                        fresh.status, fresh.candidates, fresh.value = "conflict", [str(state.value), str(fresh.value)], None
                        fresh.note = "The documents changed after a person confirmed this value. Choose the right one."
                    else:
                        design.fields[name] = state
            design.checks = run_checks(design)
        for file_id, status, kind, result in results:
            conn.execute("UPDATE pack_files SET status = %s, classification = %s, result = %s WHERE id = %s",
                         (status, json.dumps(kind) if kind else None, json.dumps(result), file_id))
        conn.execute("UPDATE packs SET status = 'ready', design = %s, revision = revision + 1, claimed_at = NULL WHERE id = %s",
                     (design.model_dump_json(), pack["id"]))
    return pack["id"]


def confirm_field(db: Database, tenant: dict[str, Any], pack_id: UUID, name: str, value: Any, by: str) -> DesignPack:
    """A named person sets a value, or accepts the one we read."""
    if name not in FIELDS:
        raise KeyError("no such field")
    value = clean_value(name, value)
    with db.tenant(tenant["id"]) as conn:
        pack = lock_pack(conn, pack_id)
        if pack["status"] != "ready":
            raise Conflict("read the documents first")
        design = DesignPack.model_validate(pack["design"])
        state = design.fields[name]
        before = state.model_dump(mode="json")
        seen = [state.value] if state.value is not None else []
        state.candidates = list(dict.fromkeys([*state.candidates, *(str(v) for v in seen)]))
        state.status, state.value, state.confidence = "confirmed", value, 1.0
        state.note = f"Confirmed by {by}."
        design.checks = run_checks(design)
        conn.execute("INSERT INTO pack_edits (tenant_id, pack_id, field, before, after, edited_by) VALUES (%s, %s, %s, %s, %s, %s)",
                     (tenant["id"], pack_id, name, json.dumps(before), state.model_dump_json(), by))
        conn.execute("UPDATE packs SET design = %s, revision = revision + 1 WHERE id = %s", (design.model_dump_json(), pack_id))
    return design
