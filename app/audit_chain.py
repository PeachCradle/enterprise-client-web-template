"""防篡改审计哈希链。每条记录绑定前一条的 SHA-256。"""
from __future__ import annotations

import hashlib
import json
from datetime import timezone

from app.extensions import db
from app.models import AuditLog

GENESIS = "0" * 64


def _created_stamp(value) -> str:
    if value is None:
        return ""
    dt = value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _canonical(entry: AuditLog, prev_hash: str) -> str:
    created = _created_stamp(entry.created_at)
    payload = {
        "id": entry.id,
        "actor_id": entry.actor_id,
        "actor_email": entry.actor_email or "",
        "action": entry.action or "",
        "target": entry.target or "",
        "detail": entry.detail or "",
        "ip": entry.ip or "",
        "created_at": created,
        "prev_hash": prev_hash,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def hash_entry(entry: AuditLog, prev_hash: str) -> str:
    return hashlib.sha256(_canonical(entry, prev_hash).encode("utf-8")).hexdigest()


def last_hash() -> str:
    row = (
        AuditLog.query.filter(AuditLog.entry_hash.isnot(None), AuditLog.entry_hash != "")
        .order_by(AuditLog.id.desc())
        .first()
    )
    if row and row.entry_hash:
        return row.entry_hash
    return GENESIS


def seal_entry(entry: AuditLog) -> None:
    prev = last_hash()
    entry.prev_hash = prev
    db.session.flush()
    entry.entry_hash = hash_entry(entry, prev)


def seal_unhashed_entries() -> int:
    rows = AuditLog.query.order_by(AuditLog.id.asc()).all()
    prev = GENESIS
    sealed = 0
    for row in rows:
        if row.entry_hash:
            prev = row.entry_hash
            continue
        row.prev_hash = prev
        db.session.flush()
        row.entry_hash = hash_entry(row, prev)
        prev = row.entry_hash
        sealed += 1
    if sealed:
        db.session.commit()
    return sealed


def verify_chain() -> dict:
    rows = AuditLog.query.order_by(AuditLog.id.asc()).all()
    prev = GENESIS
    for row in rows:
        expected_prev = prev
        actual_prev = row.prev_hash or GENESIS
        if actual_prev != expected_prev:
            return {"ok": False, "broken_id": row.id, "reason": "prev_hash 不匹配"}
        expected = hash_entry(row, expected_prev)
        if (row.entry_hash or "") != expected:
            return {"ok": False, "broken_id": row.id, "reason": "entry_hash 不匹配"}
        prev = row.entry_hash
    return {"ok": True, "count": len(rows), "head": prev}
