"""登录防护、审计、安全响应头与上传校验。"""
from __future__ import annotations

import io
import os
import secrets
import uuid
from datetime import timedelta

from flask import Request, current_app, g, has_request_context, request
from PIL import Image, UnidentifiedImageError

from app.extensions import db
from app.models import AuditLog, LoginThrottle, User, utcnow

MAX_FAILURES = 5
LOCK_MINUTES = 15
WINDOW_MINUTES = 15


def client_ip() -> str:
    """客户端 IP。默认只信任 TCP 对端地址。

    X-Forwarded-For 可以被客户端随意伪造，因此只有显式设置 TRUST_PROXY=<代理层数>
    时，才由 werkzeug ProxyFix 解析并改写 remote_addr。
    """
    return request.remote_addr or "unknown"


def _aware(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        from datetime import timezone

        return dt.replace(tzinfo=timezone.utc)
    return dt


# 账号维度：与 IP 无关，防止更换 IP / 伪造来源绕过锁定
ACCOUNT_MAX_FAILURES = 10
# IP 维度：同一 IP 对任意账号的失败总数
IP_MAX_FAILURES = 30
# 注册：同一 IP 在窗口内的注册提交次数
REGISTER_MAX_ATTEMPTS = 10


def throttle_key(email: str, portal: str) -> str:
    return f"{portal}:{(email or '').strip().lower()}:{client_ip()}"


def account_key(email: str, portal: str) -> str:
    return f"acct:{portal}:{(email or '').strip().lower()}"


def ip_key(scope: str) -> str:
    return f"ip:{scope}:{client_ip()}"


def _row(key: str):
    from app.models import LoginThrottle

    return LoginThrottle.query.filter_by(key=key).first()


def _locked(key: str) -> bool:
    row = _row(key)
    if not row or not row.locked_until:
        return False
    return _aware(row.locked_until) > utcnow()


def _hit(key: str, limit: int) -> None:
    from app.models import LoginThrottle

    row = _row(key)
    now = utcnow()
    if row is None:
        row = LoginThrottle(key=key, failures=0, window_started_at=now)
        db.session.add(row)
    started = _aware(row.window_started_at) or now
    if now - started > timedelta(minutes=WINDOW_MINUTES):
        row.failures = 0
        row.window_started_at = now
        row.locked_until = None
    row.failures = int(row.failures or 0) + 1
    if row.failures >= limit:
        row.locked_until = now + timedelta(minutes=LOCK_MINUTES)


def _clear(key: str) -> None:
    row = _row(key)
    if row:
        db.session.delete(row)


def is_locked(email: str, portal: str) -> bool:
    return (
        _locked(throttle_key(email, portal))
        or _locked(account_key(email, portal))
        or _locked(ip_key(f"login:{portal}"))
    )


def register_failure(email: str, portal: str) -> None:
    _hit(throttle_key(email, portal), MAX_FAILURES)
    _hit(account_key(email, portal), ACCOUNT_MAX_FAILURES)
    _hit(ip_key(f"login:{portal}"), IP_MAX_FAILURES)
    db.session.commit()


def clear_failures(email: str, portal: str) -> None:
    _clear(throttle_key(email, portal))
    _clear(account_key(email, portal))
    db.session.commit()


def register_rate_limited() -> bool:
    return _locked(ip_key("register"))


def note_register_attempt() -> None:
    _hit(ip_key("register"), REGISTER_MAX_ATTEMPTS)
    db.session.commit()


def audit(action: str, detail: str = "", actor: User | None = None, target: str = "") -> None:
    entry = AuditLog(
        actor_id=actor.id if actor else None,
        actor_email=(actor.email if actor else "")[:120],
        action=action[:60],
        target=(target or "")[:120],
        detail="".join(ch for ch in (detail or "") if ord(ch) >= 32 and ord(ch) != 127)[:500],
        ip=client_ip()[:64] if has_request_context() else "system",
    )
    db.session.add(entry)
    try:
        from app.audit_chain import seal_entry

        seal_entry(entry)
    except Exception:
        from flask import current_app, has_app_context

        if has_app_context():
            current_app.logger.debug("audit chain seal skipped", exc_info=True)


def apply_security_headers(response):
    nonce = getattr(g, "csp_nonce", "")
    csp = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    response.headers["Content-Security-Policy"] = csp
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if current_app.config.get("SESSION_COOKIE_SECURE"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers.pop("Server", None)
    return response


def new_csp_nonce() -> str:
    nonce = secrets.token_urlsafe(16)
    g.csp_nonce = nonce
    return nonce


ALLOWED_IMAGE_FORMATS = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "GIF": ".gif"}


def save_safe_image(file_storage) -> str | None:
    if not file_storage or not file_storage.filename:
        return None
    raw = file_storage.read()
    if not raw:
        raise ValueError("上传文件为空。")
    if len(raw) > current_app.config["MAX_CONTENT_LENGTH"]:
        raise ValueError("图片超过大小限制。")
    try:
        image = Image.open(io.BytesIO(raw))
        image.verify()
        image = Image.open(io.BytesIO(raw))
        image.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("文件不是有效图片。") from exc
    fmt = (image.format or "").upper()
    if fmt not in ALLOWED_IMAGE_FORMATS:
        raise ValueError("仅支持 png / jpg / jpeg / webp / gif 图片。")
    if image.width * image.height > 20_000_000:
        raise ValueError("图片尺寸过大。")
    ext = ALLOWED_IMAGE_FORMATS[fmt]
    stored = f"{uuid.uuid4().hex}{ext}"
    folder = os.path.realpath(os.path.join(current_app.static_folder, "uploads"))
    os.makedirs(folder, exist_ok=True)
    dest = os.path.realpath(os.path.join(folder, stored))
    if not dest.startswith(folder + os.sep):
        raise ValueError("非法文件路径。")
    # 重新编码，去掉潜在附加载荷
    converted = image.convert("RGBA") if fmt == "PNG" else image.convert("RGB")
    converted.save(dest, format="PNG" if fmt == "PNG" else ("JPEG" if fmt == "JPEG" else fmt))
    return f"uploads/{stored}"


def safe_next_url(candidate: str, fallback: str) -> str:
    from urllib.parse import unquote

    nxt = candidate or ""
    decoded = unquote(unquote(nxt))
    lowered = nxt.lower()
    if (
        nxt.startswith("/")
        and not nxt.startswith("//")
        and not decoded.startswith("//")
        and "\\" not in nxt
        and "\\" not in decoded
        and "%2f" not in lowered
        and "%5c" not in lowered
        and "%252f" not in lowered
        and "%255c" not in lowered
        and "%0d" not in lowered
        and "%0a" not in lowered
        and not any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in nxt)
        and "://" not in nxt
        and "://" not in decoded
    ):
        return nxt
    return fallback
