"""四眼审批：申请人与批准人必须不是同一人。"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from flask import current_app

from app.extensions import db
from app.features import is_enabled
from app.models import User, utcnow
from app.models_v7 import ApprovalRequest
from app.security import audit

SENSITIVE_ACTIONS = {
    "refund_large",
    "payout_address_change",
    "customer_export",
    "security_policy_change",
}

DEFAULT_REFUND_THRESHOLD = Decimal("5000.00")


def refund_threshold() -> Decimal:
    from app.models import SiteSetting

    row = db.session.get(SiteSetting, "four_eyes_refund_threshold")
    if row and row.value:
        try:
            return Decimal(str(row.value))
        except Exception:
            return DEFAULT_REFUND_THRESHOLD
    configured = current_app.config.get("FOUR_EYES_REFUND_THRESHOLD", 5000)
    if configured is None or str(configured).strip() == "":
        return DEFAULT_REFUND_THRESHOLD
    try:
        value = Decimal(str(configured).strip())
    except InvalidOperation:
        raise ValueError("FOUR_EYES_REFUND_THRESHOLD 必须是大于或等于 0 的数字。") from None
    if not value.is_finite() or value < 0:
        raise ValueError("FOUR_EYES_REFUND_THRESHOLD 必须是大于或等于 0 的数字。")
    return value


def needs_refund_approval(amount) -> bool:
    if not is_enabled("four_eyes"):
        return False
    return Decimal(str(amount or 0)) >= refund_threshold()


def enqueue(action: str, requester: User, target: str, payload: dict) -> ApprovalRequest:
    if action not in SENSITIVE_ACTIONS:
        raise ValueError("不支持的审批动作。")
    row = ApprovalRequest(
        action=action,
        target=(target or "")[:120],
        payload=json.dumps(payload, ensure_ascii=False),
        requester_id=requester.id,
        status="pending",
    )
    db.session.add(row)
    audit("approval_request", action, actor=requester, target=target)
    db.session.commit()
    return row


def approve(request_id: int, reviewer: User, note: str = "") -> ApprovalRequest:
    row = db.session.get(ApprovalRequest, request_id)
    if row is None or row.status != "pending":
        raise ValueError("审批单不存在或已处理。")
    if reviewer is None or not getattr(reviewer, "is_admin", False) or not getattr(reviewer, "is_active", True):
        raise ValueError("只有在职管理员可以审批。")
    if row.requester_id == reviewer.id:
        raise ValueError("申请人不能批准自己提交的操作。")
    row.status = "approved"
    row.reviewer_id = reviewer.id
    row.review_note = (note or "")[:255]
    row.reviewed_at = utcnow()
    audit("approval_approve", row.action, actor=reviewer, target=row.target)
    db.session.commit()
    _execute(row, reviewer)
    return row


def reject(request_id: int, reviewer: User, note: str = "") -> ApprovalRequest:
    row = db.session.get(ApprovalRequest, request_id)
    if row is None or row.status != "pending":
        raise ValueError("审批单不存在或已处理。")
    if reviewer is None or not getattr(reviewer, "is_admin", False) or not getattr(reviewer, "is_active", True):
        raise ValueError("只有在职管理员可以审批。")
    if row.requester_id == reviewer.id:
        raise ValueError("申请人不能审批自己提交的操作。")
    row.status = "rejected"
    row.reviewer_id = reviewer.id
    row.review_note = (note or "")[:255]
    row.reviewed_at = utcnow()
    audit("approval_reject", row.action, actor=reviewer, target=row.target)
    db.session.commit()
    return row


def _execute(row: ApprovalRequest, reviewer: User) -> None:
    payload = json.loads(row.payload or "{}")
    if row.action == "refund_large":
        from app.billing import refund_payment
        from app.models import Order

        order = db.session.get(Order, int(payload.get("order_id") or 0))
        requester = db.session.get(User, row.requester_id)
        if order and requester:
            refund_payment(order, reviewer, payload.get("reason") or "四眼审批退款")
            audit("refund", "四眼审批后退款", actor=reviewer, target=order.order_no)
            db.session.commit()
    elif row.action == "customer_export":
        row.review_note = (row.review_note or "") + " 已批准导出"
        db.session.commit()
    elif row.action == "security_policy_change":
        from app.models import SiteSetting

        for key, value in (payload.get("settings") or {}).items():
            setting = db.session.get(SiteSetting, key)
            if setting is None:
                db.session.add(SiteSetting(key=key, value=str(value)))
            else:
                setting.value = str(value)
        db.session.commit()
