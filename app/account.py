"""修改密码的共用逻辑。"""
from __future__ import annotations

from flask_login import login_user

from app.extensions import db
from app.models import User
from app.security import audit

KNOWN_DEMO_PASSWORDS = {"Admin123!", "User123!"}  # nosec B105


def apply_password_change(user: User, form) -> str | None:
    """校验并修改密码。成功返回 None，失败返回中文错误信息。

    修改成功后递增会话版本，使其他设备上的登录立即失效，并保留当前会话。
    """
    if not user.check_password(form.current_password.data):
        return "当前密码不正确。"
    new_password = form.password.data or ""
    if user.check_password(new_password):
        return "新密码不能与当前密码相同。"
    if new_password in KNOWN_DEMO_PASSWORDS:
        return "新密码不能使用公开的演示密码。"
    if new_password.strip().lower() == (user.email or "").lower():
        return "新密码不能与邮箱相同。"
    user.set_password(new_password)
    user.must_change_password = False
    user.bump_session_version()
    audit("password_change", "修改密码，其他会话已失效", actor=user, target=user.email)
    db.session.commit()
    login_user(user._get_current_object() if hasattr(user, "_get_current_object") else user, remember=False, fresh=True)
    return None
