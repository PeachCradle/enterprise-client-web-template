"""站内售后工单。不发送邮件。"""
from __future__ import annotations

import uuid

from app.extensions import db
from app.helpers import local_now
from app.models import Order, User, utcnow
from app.models_v7 import InAppNotice, SupportTicket, TicketMessage
from app.services import ServiceError

STATUSES = ("open", "pending", "resolved", "closed")
TRANSITIONS = {
    "open": {"pending", "resolved", "closed"},
    "pending": {"open", "resolved", "closed"},
    "resolved": {"closed", "open"},
    "closed": {"open"},
}


def next_ticket_no() -> str:
    return f"TK{local_now().strftime('%Y%m%d')}{uuid.uuid4().hex[:6].upper()}"


def create_ticket(user: User, subject: str, body: str, order_id: int | None = None) -> SupportTicket:
    subject = (subject or "").strip()
    body = (body or "").strip()
    if len(subject) < 2:
        raise ServiceError("请填写工单标题。")
    if len(body) < 2:
        raise ServiceError("请填写问题说明。")
    order = None
    if order_id:
        order = db.session.get(Order, order_id)
        if order is None or order.user_id != user.id:
            raise ServiceError("只能关联自己的订单。")
    ticket = SupportTicket(
        ticket_no=next_ticket_no(),
        user_id=user.id,
        order_id=order.id if order else None,
        subject=subject[:120],
        status="open",
    )
    db.session.add(ticket)
    db.session.flush()
    db.session.add(TicketMessage(ticket_id=ticket.id, author_id=user.id, body=body[:4000]))
    db.session.add(InAppNotice(user_id=user.id, title="工单已提交", body=ticket.ticket_no))
    db.session.commit()
    return ticket


def reply_ticket(ticket: SupportTicket, author: User, body: str) -> TicketMessage:
    text = (body or "").strip()
    if len(text) < 1:
        raise ServiceError("回复不能为空。")
    if ticket.status == "closed" and not author.is_admin:
        raise ServiceError("工单已关闭。")
    msg = TicketMessage(ticket_id=ticket.id, author_id=author.id, body=text[:4000])
    ticket.updated_at = utcnow()
    if author.is_admin and ticket.status == "open":
        ticket.status = "pending"
    db.session.add(msg)
    notify_id = ticket.user_id if author.is_admin else None
    if notify_id:
        db.session.add(InAppNotice(user_id=notify_id, title="工单有新回复", body=ticket.ticket_no))
    db.session.commit()
    return msg


def set_status(ticket: SupportTicket, status: str, actor: User) -> SupportTicket:
    if not actor.is_admin:
        raise ServiceError("无权修改工单状态。")
    if status not in STATUSES:
        raise ServiceError("状态无效。")
    allowed = TRANSITIONS.get(ticket.status, set())
    if status != ticket.status and status not in allowed:
        raise ServiceError("当前状态不允许该变更。")
    ticket.status = status
    ticket.updated_at = utcnow()
    db.session.add(InAppNotice(user_id=ticket.user_id, title="工单状态已更新", body=f"{ticket.ticket_no} · {status}"))
    db.session.commit()
    return ticket
