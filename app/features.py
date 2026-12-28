"""运行时模块开关。默认开启业务模块，邮件通知始终关闭。"""
from __future__ import annotations

from flask import g, has_app_context

from app.extensions import db

DEFAULT_FLAGS = {
    "coupons": True,
    "tickets": True,
    "bulk_ordering": True,
    "api": True,
    "webhooks": True,
    "four_eyes": True,
    "custom_fields": True,
    "skus": True,
    "favorites": True,
    "tiers": True,
    "recycle_bin": True,
    "command_palette": True,
    "plugins": True,
    "email_notifications": False,
}

FLAG_LABELS = {
    "coupons": "优惠券与促销码",
    "tickets": "售后与支持工单",
    "bulk_ordering": "CSV 批量下单",
    "api": "开放 API",
    "webhooks": "出站 Webhook",
    "four_eyes": "四眼审批",
    "custom_fields": "自定义字段",
    "skus": "多规格 SKU 与阶梯价",
    "favorites": "收藏与常购清单",
    "tiers": "客户等级与等级价",
    "recycle_bin": "回收站",
    "command_palette": "命令面板",
    "plugins": "插件系统",
    "email_notifications": "邮件通知（保持关闭，仅站内提醒）",
}


def _load() -> dict[str, bool]:
    from app.models_v7 import FeatureFlag

    values = dict(DEFAULT_FLAGS)
    try:
        for row in FeatureFlag.query.all():
            if row.key in values:
                values[row.key] = bool(row.enabled)
    except Exception:
        db.session.rollback()
    values["email_notifications"] = False
    return values


def all_flags() -> dict[str, bool]:
    if has_app_context():
        cached = g.get("_feature_flags")
        if cached is not None:
            return dict(cached)
        values = _load()
        g._feature_flags = dict(values)
        return values
    return dict(DEFAULT_FLAGS)


def is_enabled(key: str) -> bool:
    if key == "email_notifications":
        return False
    return bool(all_flags().get(key, DEFAULT_FLAGS.get(key, False)))


def set_flag(key: str, enabled: bool) -> None:
    from app.models_v7 import FeatureFlag

    if key not in DEFAULT_FLAGS:
        raise ValueError(f"未知模块开关：{key}")
    if key == "email_notifications":
        enabled = False
    row = db.session.get(FeatureFlag, key)
    if row is None:
        db.session.add(FeatureFlag(key=key, enabled=bool(enabled)))
    else:
        row.enabled = bool(enabled)
    db.session.commit()
    if has_app_context():
        g.pop("_feature_flags", None)


def init_flags() -> None:
    from app.models_v7 import FeatureFlag

    existing = {row.key for row in FeatureFlag.query.all()}
    changed = False
    for key, enabled in DEFAULT_FLAGS.items():
        if key not in existing:
            db.session.add(FeatureFlag(key=key, enabled=enabled if key != "email_notifications" else False))
            changed = True
    email = db.session.get(FeatureFlag, "email_notifications")
    if email is not None and email.enabled:
        email.enabled = False
        changed = True
    if changed:
        db.session.commit()
    if has_app_context():
        g.pop("_feature_flags", None)
