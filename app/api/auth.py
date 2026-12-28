"""API Key、作用域、幂等与可选 HMAC 请求签名。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import timedelta, timezone
from functools import wraps

from flask import g, jsonify, request

from app.extensions import db
from app.features import is_enabled
from app.models import utcnow
from app.models_v7 import ApiKey, IdempotencyRecord, RequestNonce
from app.secretbox import open_secret, seal_secret

SCOPES = (
    "products:read",
    "products:write",
    "orders:read",
    "orders:write",
    "customers:read",
    "inventory:read",
    "inventory:write",
    "coupons:read",
    "tickets:read",
    "tickets:write",
    "config:read",
    "webhooks:manage",
)

REPLAY_WINDOW = 300


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_key(name: str, scopes: list[str], created_by=None, expires_days: int | None = None, require_signature: bool = False):
    raw = "v7_" + secrets.token_urlsafe(32)
    signing = secrets.token_urlsafe(32)
    expires = None
    if expires_days:
        expires = utcnow() + timedelta(days=int(expires_days))
    row = ApiKey(
        name=(name or "API Key")[:80],
        prefix=raw[:10],
        key_hash=hash_key(raw),
        scopes=",".join(sorted(set(scopes))),
        signing_secret=seal_secret(signing),
        require_signature=bool(require_signature),
        expires_at=expires,
        created_by=created_by,
    )
    db.session.add(row)
    db.session.commit()
    return row, raw, signing


def rotate_key(row: ApiKey):
    raw = "v7_" + secrets.token_urlsafe(32)
    signing = secrets.token_urlsafe(32)
    row.prefix = raw[:10]
    row.key_hash = hash_key(raw)
    row.signing_secret = seal_secret(signing)
    row.revoked_at = None
    db.session.commit()
    return raw, signing


def revoke_key(row: ApiKey) -> None:
    row.revoked_at = utcnow()
    db.session.commit()


def _aware(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _extract_key() -> str:
    header = request.headers.get("Authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return (request.headers.get("X-API-Key") or "").strip()


def authenticate_request():
    raw = _extract_key()
    if not raw:
        return None, (jsonify({"error": "missing_api_key"}), 401)
    row = ApiKey.query.filter_by(key_hash=hash_key(raw)).first()
    if row is None or row.revoked_at is not None:
        return None, (jsonify({"error": "invalid_api_key"}), 401)
    if row.expires_at and _aware(row.expires_at) < utcnow():
        return None, (jsonify({"error": "expired_api_key"}), 401)
    if row.require_signature:
        error = verify_signature(row)
        if error:
            return None, error
    row.last_used_at = utcnow()
    db.session.commit()
    g.api_key = row
    return row, None


def verify_signature(row: ApiKey):
    timestamp = request.headers.get("X-Timestamp") or ""
    nonce = request.headers.get("X-Nonce") or ""
    signature = request.headers.get("X-Signature") or ""
    if not timestamp or not nonce or not signature:
        return jsonify({"error": "missing_signature"}), 401
    try:
        ts = int(timestamp)
    except ValueError:
        return jsonify({"error": "invalid_timestamp"}), 401
    if abs(int(time.time()) - ts) > REPLAY_WINDOW:
        return jsonify({"error": "timestamp_out_of_window"}), 401
    if RequestNonce.query.filter_by(nonce=nonce[:80]).first():
        return jsonify({"error": "replayed_nonce"}), 401
    secret = open_secret(row.signing_secret)
    body = request.get_data() or b""
    canonical = f"{timestamp}.{nonce}.{request.method}.{request.path}.".encode("utf-8") + body
    expected = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    try:
        signature_ok = hmac.compare_digest(expected, signature)
    except (TypeError, ValueError):
        signature_ok = False
    if not signature_ok:
        return jsonify({"error": "invalid_signature"}), 401
    db.session.add(RequestNonce(nonce=nonce[:80]))
    cutoff = utcnow() - timedelta(seconds=REPLAY_WINDOW * 2)
    RequestNonce.query.filter(RequestNonce.created_at < cutoff).delete(synchronize_session=False)
    db.session.commit()
    return None


def require_scopes(*needed: str):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not is_enabled("api"):
                return jsonify({"error": "api_disabled"}), 403
            row, error = authenticate_request()
            if error:
                return error
            granted = {item.strip() for item in (row.scopes or "").split(",") if item.strip()}
            if "*" not in granted and not set(needed).issubset(granted):
                return jsonify({"error": "insufficient_scope", "needed": list(needed)}), 403
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                replay = check_idempotency(row)
                if replay is not None:
                    return replay
            response = view(*args, **kwargs)
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                store_idempotency(row, response)
            return response

        return wrapped

    return decorator


def _request_hash() -> str:
    payload = request.get_data() or b""
    return hashlib.sha256(request.method.encode() + request.path.encode() + payload).hexdigest()


def check_idempotency(row: ApiKey):
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not key:
        return None
    actor = f"key:{row.id}"
    existing = IdempotencyRecord.query.filter_by(key=key[:128], actor=actor).first()
    if existing is None:
        g.idempotency_key = key[:128]
        g.idempotency_actor = actor
        return None
    if existing.request_hash != _request_hash():
        return jsonify({"error": "idempotency_conflict"}), 409
    return jsonify(__import__("json").loads(existing.response_body or "{}")), existing.status_code


def store_idempotency(row: ApiKey, response) -> None:
    key = getattr(g, "idempotency_key", None)
    if not key:
        return
    status = 200
    body = "{}"
    if isinstance(response, tuple):
        payload, status = response[0], response[1]
        body = payload.get_data(as_text=True) if hasattr(payload, "get_data") else str(payload)
    elif hasattr(response, "get_data"):
        status = response.status_code
        body = response.get_data(as_text=True)
    actor = getattr(g, "idempotency_actor", f"key:{row.id}")
    existing = IdempotencyRecord.query.filter_by(key=key, actor=actor).first()
    if existing is not None:
        return
    db.session.add(
        IdempotencyRecord(
            key=key,
            actor=actor,
            request_hash=_request_hash(),
            status_code=int(status),
            response_body=body,
        )
    )
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app_logger()


def current_app_logger():
    from flask import current_app, has_app_context

    if has_app_context():
        current_app.logger.debug("idempotency store skipped", exc_info=True)
