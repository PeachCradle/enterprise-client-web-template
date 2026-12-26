"""通用辅助函数。"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from functools import wraps

from flask import abort, flash, redirect, request, url_for
from flask_login import current_user

from app.security import save_safe_image


def app_timezone():
    """APP_TIMEZONE 指定的显示时区，默认 Asia/Shanghai。数据库仍保存 UTC。"""
    import os
    from zoneinfo import ZoneInfo

    from flask import current_app, has_app_context

    if has_app_context():
        name = current_app.config.get("APP_TIMEZONE") or "Asia/Shanghai"
    else:
        name = os.environ.get("APP_TIMEZONE") or "Asia/Shanghai"
    return ZoneInfo(name)


def local_now() -> datetime:
    return datetime.now(timezone.utc).astimezone(app_timezone())


def to_local_dt(value: datetime | None) -> datetime | None:
    """将数据库中的 UTC 时间（含 SQLite 读出的无 tzinfo 时间）转换为站点时区。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(app_timezone())


def slugify(text: str) -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"\s+", "-", text)
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff\-]+", "", text)
    return text or uuid.uuid4().hex[:8]


def customer_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("shop.login", next=request.path))
        if not current_user.is_customer:
            flash("请使用客户账号访问下单页面。", "warning")
            return redirect(url_for("admin.dashboard"))
        if not current_user.is_active:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("admin.login", next=request.path))
        if not current_user.is_admin:
            abort(403)
        if not current_user.is_active:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def superadmin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("admin.login", next=request.path))
        if not current_user.is_superadmin:
            abort(403)
        if not current_user.is_active:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def save_product_image(file_storage) -> str | None:
    return save_safe_image(file_storage)


def paginate_query(query, page: int, per_page: int = 12):
    try:
        page = int(page)
    except (TypeError, ValueError, OverflowError):
        page = 1
    # 限制页码范围，避免超大 offset 触发数据库整数溢出
    page = max(1, min(page, 1_000_000))
    total = query.count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()
    pages = max(1, (total + per_page - 1) // per_page)
    return {
        "items": items,
        "page": page,
        "pages": pages,
        "total": total,
        "has_prev": page > 1,
        "has_next": page < pages,
        "prev_num": page - 1,
        "next_num": page + 1,
    }
