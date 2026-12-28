"""登录、锁定与管理员二次验证。"""
from __future__ import annotations

import hmac
import time

import pyotp
from flask import redirect, session, url_for
from flask_login import login_user

from app.extensions import db
from app.models import User, utcnow
from app.security import audit, clear_failures, is_locked, register_failure, safe_next_url


def complete_login(user: User, password: str, remember: bool, portal: str, next_url: str):
    if password:
        user.upgrade_password_hash(password)
    user.last_login_at = utcnow()
    audit("login", f"{portal} 登录成功", actor=user, target=user.email)
    db.session.commit()
    clear_failures(user.email, portal)
    session.clear()
    login_user(user, remember=remember)
    session.permanent = True
    try:
        from app.hooks import hooks
        from app.sessions import start_session

        start_session(user)
        hooks.emit("on_user_login", user=user, portal=portal)
    except Exception:
        from flask import current_app

        current_app.logger.debug("login hooks skipped", exc_info=True)
    fallback = url_for("admin.dashboard") if portal == "admin" else url_for("shop.index")
    return redirect(safe_next_url(next_url, fallback))


def begin_login(user: User, password: str, remember: bool, portal: str, next_url: str):
    if user.totp_enabled and user.is_admin:
        user.upgrade_password_hash(password)
        db.session.commit()
        session.clear()
        session["pending_2fa_user"] = user.id
        session["pending_2fa_remember"] = bool(remember)
        session["pending_2fa_portal"] = portal
        session["pending_2fa_next"] = next_url
        return redirect(url_for("admin.two_factor"))
    return complete_login(user, password, remember, portal, next_url)


TOTP_VALID_WINDOW = 1
USED_TOTP_KEEP_SECONDS = 600


def consume_totp(user: User, code: str) -> bool:
    """校验 TOTP 验证码，并保证同一个验证码只能使用一次。

    记录“用户 + 时间片”，因此在有效窗口（前后各一个时间片）内，
    同一个 6 位验证码不能在另一个登录会话中再次使用，也不能在绑定后立刻用于登录。
    """
    from datetime import timedelta

    from sqlalchemy.exc import IntegrityError

    from app.models import UsedTotpCode

    code = (code or "").strip()
    if not code or not code.isdigit() or not user.totp_secret:
        return False
    totp = pyotp.TOTP(user.totp_secret)
    now = int(time.time())
    matched = None
    for offset in range(-TOTP_VALID_WINDOW, TOTP_VALID_WINDOW + 1):
        moment = now + offset * totp.interval
        if hmac.compare_digest(str(totp.at(moment)), code):
            matched = moment // totp.interval
            break
    if matched is None:
        return False
    cutoff = utcnow() - timedelta(seconds=USED_TOTP_KEEP_SECONDS)
    UsedTotpCode.query.filter(UsedTotpCode.used_at < cutoff).delete(synchronize_session=False)
    if UsedTotpCode.query.filter_by(user_id=user.id, counter=matched).first():
        db.session.commit()
        return False
    db.session.add(UsedTotpCode(user_id=user.id, counter=matched, used_at=utcnow()))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return False
    return True


def verify_pending_totp(code: str):
    user_id = session.get("pending_2fa_user")
    if not user_id:
        return None, "二次验证已失效，请重新登录。"
    user = db.session.get(User, int(user_id))
    if not user or not user.totp_enabled or not user.totp_secret:
        return None, "二次验证不可用。"
    if is_locked(user.email, "admin-2fa"):
        session.clear()
        return None, "验证失败次数过多，请 15 分钟后再试。"
    if not consume_totp(user, code):
        register_failure(user.email, "admin-2fa")
        if is_locked(user.email, "admin-2fa"):
            session.clear()
            return None, "验证失败次数过多，请重新登录。"
        return None, "验证码不正确。"
    remember = bool(session.get("pending_2fa_remember"))
    portal = session.get("pending_2fa_portal") or "admin"
    next_url = session.get("pending_2fa_next") or ""
    clear_failures(user.email, "admin-2fa")
    return (user, remember, portal, next_url), None


def invalidate_sessions_on_logout() -> None:
    """退出登录时递增会话版本。

    logout_user 只清除当前浏览器的 Cookie；如果会话 Cookie 事先被复制，
    副本仍会被服务器接受。递增版本号后，所有携带旧版本号的会话 Cookie 与
    “记住我”Cookie 都会失效（与修改密码后的处理方式相同）。
    """
    from flask_login import current_user

    if not current_user.is_authenticated:
        return
    user = db.session.get(User, int(current_user.id))
    if user is None:
        return
    user.bump_session_version()
    audit("logout", "退出登录，已签发的会话全部失效", actor=user, target=user.email)
    db.session.commit()
    session.clear()


def guard_login(email: str, portal: str) -> str | None:
    if is_locked(email, portal):
        return "登录失败次数过多，请 15 分钟后再试。"
    return None
