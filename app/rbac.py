"""RBAC + ABAC。未分配自定义角色时保持 V6 的 superadmin / ops / customer 行为。"""
from __future__ import annotations

import ipaddress
from datetime import datetime, timezone
from decimal import Decimal

from flask_login import current_user

from app.extensions import db
from app.helpers import local_now
from app.models_v7 import AbacRule, Role, RolePermission, UserRole
from flask import has_request_context

from app.security import client_ip

PERMISSIONS = (
    "products.read",
    "products.write",
    "orders.read",
    "orders.write",
    "orders.refund",
    "customers.read",
    "customers.export",
    "inventory.write",
    "settings.write",
    "security.write",
    "api.manage",
    "webhooks.manage",
    "approvals.review",
    "audit.read",
)


def user_custom_roles(user) -> list[Role]:
    if user is None or not getattr(user, "id", None):
        return []
    rows = (
        db.session.query(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .filter(UserRole.user_id == user.id)
        .all()
    )
    return rows


def user_permissions(user) -> set[str]:
    if user is None:
        return set()
    if getattr(user, "is_superadmin", False):
        return set(PERMISSIONS)
    roles = user_custom_roles(user)
    if not roles:
        if getattr(user, "is_admin", False):
            return set(PERMISSIONS) - {"settings.write"}
        return set()
    perms: set[str] = set()
    for role in roles:
        for row in RolePermission.query.filter_by(role_id=role.id).all():
            perms.add(row.permission)
    return perms


def _ip_allowed(allowlist: str, ip: str) -> bool:
    items = [part.strip() for part in (allowlist or "").split(",") if part.strip()]
    if not items:
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for item in items:
        try:
            if "/" in item:
                if addr in ipaddress.ip_network(item, strict=False):
                    return True
            elif addr == ipaddress.ip_address(item):
                return True
        except ValueError:
            continue
    return False


def abac_allows(permission: str, user, amount=None) -> bool:
    rules = AbacRule.query.filter_by(permission=permission, is_active=True).all()
    if not rules:
        return True
    now = local_now()
    ip = client_ip() if has_request_context() else "unknown"
    department = getattr(user, "department", "") or ""
    for rule in rules:
        if rule.max_amount is not None and amount is not None:
            if Decimal(str(amount)) > Decimal(str(rule.max_amount)):
                return False
        if rule.ip_allowlist and not _ip_allowed(rule.ip_allowlist, ip):
            return False
        if rule.department and rule.department != department:
            return False
        if rule.hour_start is not None and rule.hour_end is not None:
            hour = now.hour
            start, end = int(rule.hour_start), int(rule.hour_end)
            if start <= end:
                if hour < start or hour > end:
                    return False
            elif hour < start and hour > end:
                return False
    return True


def has_permission(user, permission: str, amount=None) -> bool:
    if user is None:
        return False
    if getattr(user, "is_superadmin", False):
        return abac_allows(permission, user, amount=amount) if AbacRule.query.filter_by(permission=permission, is_active=True).count() else True
    if permission not in user_permissions(user):
        return False
    return abac_allows(permission, user, amount=amount)


def require_permission(permission: str, amount=None) -> bool:
    return has_permission(current_user, permission, amount=amount)


def seed_system_roles() -> None:
    if Role.query.filter_by(slug="superadmin").first():
        return
    mapping = {
        "superadmin": list(PERMISSIONS),
        "ops": [p for p in PERMISSIONS if p != "settings.write"],
        "auditor": ["orders.read", "customers.read", "audit.read"],
    }
    for slug, perms in mapping.items():
        role = Role(name=slug, slug=slug, is_system=True, description="系统角色")
        db.session.add(role)
        db.session.flush()
        for perm in perms:
            db.session.add(RolePermission(role_id=role.id, permission=perm))
    db.session.commit()
