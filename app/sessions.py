"""登录设备与会话跟踪。测试里直接写入 _user_id 的旧会话仍然有效。"""
from __future__ import annotations

import secrets

from flask import has_request_context, request, session
from flask_login import current_user

from app.extensions import db
from app.models import utcnow
from app.models_v7 import UserSession
from app.security import client_ip

SESSION_KEY = "v7_sid"
DEFAULT_SESSION_CAP = 0  # 0 表示不限制，避免影响现有流程


def start_session(user) -> UserSession:
    token = secrets.token_hex(24)
    ua = ""
    ip = "unknown"
    if has_request_context():
        ua = (request.headers.get("User-Agent") or "")[:255]
        ip = client_ip()[:64]
        session[SESSION_KEY] = token
    row = UserSession(user_id=user.id, session_token=token, user_agent=ua, ip=ip)
    db.session.add(row)
    _enforce_cap(user.id)
    db.session.commit()
    return row


def _session_cap() -> int:
    from app.models import SiteSetting

    row = db.session.get(SiteSetting, "session_cap")
    if row and str(row.value).isdigit():
        return max(0, int(row.value))
    return DEFAULT_SESSION_CAP


def _enforce_cap(user_id: int) -> None:
    cap = _session_cap()
    if cap <= 0:
        return
    active = (
        UserSession.query.filter_by(user_id=user_id, revoked_at=None)
        .order_by(UserSession.last_seen_at.asc())
        .all()
    )
    extra = len(active) - cap + 1
    for row in active[: max(0, extra)]:
        row.revoked_at = utcnow()


def touch_current() -> None:
    if not has_request_context() or not current_user.is_authenticated:
        return
    token = session.get(SESSION_KEY)
    if not token:
        return
    row = UserSession.query.filter_by(session_token=token, user_id=current_user.id).first()
    if row is None or row.revoked_at is not None:
        return
    row.last_seen_at = utcnow()
    db.session.commit()


def current_revoked() -> bool:
    if not has_request_context():
        return False
    token = session.get(SESSION_KEY)
    if not token:
        return False
    row = UserSession.query.filter_by(session_token=token).first()
    return bool(row and row.revoked_at is not None)


def list_sessions(user_id: int) -> list[UserSession]:
    return (
        UserSession.query.filter_by(user_id=user_id)
        .order_by(UserSession.last_seen_at.desc())
        .limit(50)
        .all()
    )


def revoke_session(user_id: int, session_id: int) -> bool:
    row = db.session.get(UserSession, session_id)
    if row is None or row.user_id != user_id:
        return False
    row.revoked_at = utcnow()
    db.session.commit()
    return True


def revoke_others(user_id: int) -> int:
    token = session.get(SESSION_KEY) if has_request_context() else None
    count = 0
    for row in UserSession.query.filter_by(user_id=user_id, revoked_at=None).all():
        if token and row.session_token == token:
            continue
        row.revoked_at = utcnow()
        count += 1
    db.session.commit()
    return count
