"""IP 黑名单与可选的后台白名单。"""
from __future__ import annotations

import ipaddress

from flask import abort, request

from app.models_v7 import IpRule, RiskEvent
from app.extensions import db
from app.security import client_ip


def _match(cidr: str, ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
        if "/" in cidr:
            return addr in ipaddress.ip_network(cidr, strict=False)
        return addr == ipaddress.ip_address(cidr)
    except ValueError:
        return False


def log_risk(kind: str, detail: str, user_id=None) -> None:
    db.session.add(RiskEvent(kind=kind[:40], detail=(detail or "")[:500], ip=client_ip()[:64], user_id=user_id))
    db.session.commit()


def enforce_ip_policy():
    ip = client_ip()
    path = request.path or ""
    try:
        rules = IpRule.query.all()
    except Exception:
        db.session.rollback()
        return None
    for rule in rules:
        if rule.kind == "block" and _match(rule.cidr, ip):
            log_risk("ip_block", f"blocked {path}", None)
            abort(403)
    if path.startswith("/admin"):
        allows = [rule for rule in rules if rule.kind == "admin_allow"]
        if allows and not any(_match(rule.cidr, ip) for rule in allows):
            log_risk("admin_allow_miss", f"denied {path}", None)
            abort(403)
    return None
