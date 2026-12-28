"""支付与发票业务。"""
from __future__ import annotations

import json
import uuid
from datetime import timezone
from decimal import Decimal

from app.constants import (
    INV_ISSUED,
    INV_PENDING,
    INV_REJECTED,
    PAY_EXPIRED,
    PAY_PAID,
    PAY_REFUNDED,
    PAY_UNPAID,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
)
from app.extensions import db
from app.invoice_pdf import render_invoice_pdf
from app.models import Invoice, InvoiceTitle, Order, Payment, User, WebhookEvent, utcnow
from app.payments import get_provider
from app.services import ServiceError, restore_stock_for_order


def next_payment_no() -> str:
    return f"PAY{utcnow().strftime('%Y%m%d')}{uuid.uuid4().hex[:8].upper()}"


def next_invoice_no() -> str:
    return f"INV{utcnow().strftime('%Y%m%d')}{uuid.uuid4().hex[:8].upper()}"


def _aware(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def expire_if_needed(payment: Payment) -> Payment:
    if payment.status != PAY_UNPAID or not payment.expires_at:
        return payment
    if _aware(payment.expires_at) < utcnow():
        payment.status = PAY_EXPIRED
        db.session.commit()
    return payment


def create_payment_for_order(order: Order, provider_code: str | None = None) -> Payment:
    if order.status == STATUS_CANCELLED:
        raise ServiceError("已取消订单无法支付。")
    if order.payment_status == PAY_PAID:
        raise ServiceError("该订单已支付。")
    if order.payment_status == PAY_REFUNDED:
        raise ServiceError("该订单已退款。")

    from app.site_settings import payment_enabled

    provider = get_provider(provider_code)
    if not payment_enabled(provider.code):
        raise ServiceError(f"{provider.name}已停用，请选择其他支付方式或联系管理员。")
    if not provider.is_configured() and provider.sandbox:
        raise ServiceError(f"{provider.name}尚未配置，请改用其他方式或联系管理员。")

    existing = (
        Payment.query.filter_by(order_id=order.id, status=PAY_UNPAID, provider=provider.code)
        .order_by(Payment.id.desc())
        .first()
    )
    if existing:
        expire_if_needed(existing)
        if existing.status == PAY_UNPAID:
            return existing

    payment = Payment(
        payment_no=next_payment_no(),
        order_id=order.id,
        provider=provider.code,
        method=provider.method,
        amount=order.total_amount,
        status=PAY_UNPAID,
        checkout_token=uuid.uuid4().hex,
    )
    db.session.add(payment)
    try:
        db.session.flush()
        provider.create_payment_intent(payment, order)
        order.payment_provider = provider.code
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return payment


def mark_paid(
    payment: Payment,
    provider_trade_no: str = "",
    raw: dict | None = None,
    tx_hash: str = "",
    charge_id: str = "",
    card_brand: str = "",
    card_last4: str = "",
) -> Payment:
    if payment.status == PAY_PAID:
        return payment
    if payment.status == PAY_REFUNDED:
        raise ServiceError("已退款支付单不能再次标记为已支付。")
    expire_if_needed(payment)
    if payment.status == PAY_EXPIRED:
        raise ServiceError("支付已过期，请重新发起。")
    order = payment.order
    if order.status == STATUS_CANCELLED:
        raise ServiceError("订单已取消，无法确认支付。")
    if order.payment_status == PAY_PAID:
        raise ServiceError("该订单已完成支付，无需重复支付。")
    if order.payment_status == PAY_REFUNDED:
        raise ServiceError("该订单已退款，无法再次确认支付。")
    expected = Decimal(str(order.total_amount)).quantize(Decimal("0.01"))
    actual = Decimal(str(payment.amount)).quantize(Decimal("0.01"))
    if expected != actual:
        raise ServiceError("支付金额与订单金额不一致。")
    payment.status = PAY_PAID
    payment.provider_trade_no = provider_trade_no or payment.provider_trade_no
    payment.tx_hash = tx_hash or payment.tx_hash
    payment.charge_id = charge_id or payment.charge_id
    payment.card_brand = card_brand or payment.card_brand
    payment.card_last4 = card_last4 or payment.card_last4
    payment.paid_at = utcnow()
    if raw:
        payment.raw_payload = json.dumps(raw, ensure_ascii=False)
    order.payment_status = PAY_PAID
    order.payment_provider = payment.method or payment.provider
    Payment.query.filter(
        Payment.order_id == order.id,
        Payment.id != payment.id,
        Payment.status == PAY_UNPAID,
    ).update({"status": PAY_EXPIRED}, synchronize_session=False)
    db.session.commit()
    try:
        from app.hooks import hooks
        from app.webhooks_out import enqueue_event

        hooks.emit("after_payment_confirmed", payment=payment, order=order)
        enqueue_event("payment.confirmed", {"order_no": order.order_no, "payment_no": payment.payment_no})
    except Exception:
        from flask import current_app

        current_app.logger.debug("payment hooks skipped", exc_info=True)
    return payment


def confirm_sandbox_payment(payment: Payment, succeed: bool = True, extra: dict | None = None) -> Payment:
    expire_if_needed(payment)
    if payment.status == PAY_EXPIRED:
        raise ServiceError("支付已过期，请重新发起。")
    from app.site_settings import payment_enabled

    provider = get_provider(payment.provider)
    if not payment_enabled(payment.provider):
        raise ServiceError(f"{provider.name}已停用，请选择其他支付方式或联系管理员。")
    result = provider.verify_payment(payment, succeed=succeed, extra=extra)
    if not result.success:
        if result.card_last4:
            payment.card_last4 = result.card_last4
            payment.card_brand = result.card_brand
        payment.status = "failed" if succeed is False and payment.method == "visa" else payment.status
        db.session.commit()
        raise ServiceError(result.message or "支付失败。")
    return mark_paid(
        payment,
        provider_trade_no=result.provider_trade_no,
        raw=result.raw,
        tx_hash=result.tx_hash,
        charge_id=result.charge_id,
        card_brand=result.card_brand,
        card_last4=result.card_last4,
    )


def apply_webhook(provider_code: str, headers: dict, payload: dict) -> Payment:
    token = str(payload.get("token") or "")
    payment = Payment.query.filter_by(checkout_token=token).first()
    if not payment:
        raise ServiceError("支付单不存在。")
    provider = get_provider(payment.provider or provider_code)
    # 无论支付单是否已支付，都必须先校验签名，避免通过响应差异探测支付状态
    if not provider.verify_webhook_signature(headers, payload):
        raise ServiceError("webhook 签名无效。")
    event_key = f"{payment.provider}:{token}:{payload.get('tx_hash') or payload.get('charge_id') or payload.get('status')}"
    existing = WebhookEvent.query.filter_by(event_key=event_key).first()
    if existing or payment.status == PAY_PAID:
        return payment
    result = provider.handle_webhook(headers, payload)
    if not result.success:
        raise ServiceError(result.message or "支付回调未确认。")
    db.session.add(WebhookEvent(event_key=event_key, payment_id=payment.id))
    return mark_paid(
        payment,
        provider_trade_no=result.provider_trade_no,
        raw=result.raw,
        tx_hash=result.tx_hash,
        charge_id=result.charge_id,
        card_last4=result.card_last4,
        card_brand=result.card_brand,
    )


def refund_payment(order: Order, operator: User, reason: str) -> Payment:
    if not operator.is_admin:
        raise ServiceError("无权退款。")
    if order.payment_status != PAY_PAID:
        raise ServiceError("仅已支付订单可退款。")
    payment = (
        Payment.query.filter_by(order_id=order.id, status=PAY_PAID)
        .order_by(Payment.id.desc())
        .first()
    )
    if not payment:
        raise ServiceError("未找到已支付记录。")
    provider = get_provider(payment.provider)
    result = provider.refund(payment, reason=reason)
    if not result.success:
        raise ServiceError(result.message or "退款失败。")
    payment.status = PAY_REFUNDED
    payment.refunded_at = utcnow()
    payment.refund_reason = (reason or "").strip()
    if result.raw.get("refund_hash") and not payment.tx_hash:
        payment.tx_hash = result.raw["refund_hash"]
    order.payment_status = PAY_REFUNDED
    if order.status not in {STATUS_COMPLETED, STATUS_CANCELLED}:
        restore_stock_for_order(order, operator_id=operator.id, note=f"退款回库 {order.order_no}")
        order.status = STATUS_CANCELLED
        order.cancelled_at = utcnow()
        order.cancel_reason = f"退款：{reason}"
    db.session.commit()
    return payment


def save_invoice_title(user: User, data: dict, title: InvoiceTitle | None = None) -> InvoiceTitle:
    title_type = data.get("title_type") or "company"
    name = (data.get("title") or "").strip()
    tax_id = (data.get("tax_id") or "").strip().upper()
    if len(name) < 2:
        raise ServiceError("请填写发票抬头。")
    if title_type == "company" and not tax_id:
        raise ServiceError("企业抬头必须填写税号。")
    if title is None:
        title = InvoiceTitle(user_id=user.id)
        db.session.add(title)
    elif title.user_id != user.id:
        raise ServiceError("无权修改该抬头。")
    title.title_type = title_type
    title.title = name
    title.tax_id = tax_id
    title.address = (data.get("address") or "").strip()
    title.phone = (data.get("phone") or "").strip()
    title.bank_name = (data.get("bank_name") or "").strip()
    title.bank_account = (data.get("bank_account") or "").strip()
    title.is_default = bool(data.get("is_default"))
    db.session.flush()
    if title.is_default:
        InvoiceTitle.query.filter(InvoiceTitle.user_id == user.id, InvoiceTitle.id != title.id).update(
            {"is_default": False}
        )
    db.session.commit()
    return title


def request_invoice(user: User, order: Order, title: InvoiceTitle) -> Invoice:
    if order.user_id != user.id:
        raise ServiceError("无权为该订单开票。")
    if order.payment_status != PAY_PAID:
        raise ServiceError("仅已支付订单可申请发票。")
    if order.status == STATUS_CANCELLED:
        raise ServiceError("已取消订单不能开票。")
    if title.user_id != user.id:
        raise ServiceError("请选择自己的发票抬头。")
    existing = Invoice.query.filter(
        Invoice.order_id == order.id, Invoice.status.in_([INV_PENDING, INV_ISSUED])
    ).first()
    if existing:
        raise ServiceError("该订单已有进行中或已开具的发票。")
    invoice = Invoice(
        invoice_no=next_invoice_no(),
        order_id=order.id,
        user_id=user.id,
        title_type=title.title_type,
        title=title.title,
        tax_id=title.tax_id,
        address=title.address,
        phone=title.phone,
        bank_name=title.bank_name,
        bank_account=title.bank_account,
        amount=Decimal(order.total_amount),
        status=INV_PENDING,
    )
    db.session.add(invoice)
    db.session.commit()
    return invoice


def issue_invoice(invoice: Invoice, operator: User) -> Invoice:
    if not operator.is_admin:
        raise ServiceError("无权开具发票。")
    if invoice.status != INV_PENDING:
        raise ServiceError("仅待审核发票可以开具。")
    if invoice.order.payment_status != PAY_PAID:
        raise ServiceError("订单未支付或已退款，不能开具发票。")
    invoice.status = INV_ISSUED
    invoice.reviewed_at = utcnow()
    invoice.reviewer_id = operator.id
    invoice.pdf_filename = render_invoice_pdf(invoice, invoice.order)
    db.session.commit()
    return invoice


def reject_invoice(invoice: Invoice, operator: User, reason: str) -> Invoice:
    if not operator.is_admin:
        raise ServiceError("无权审核发票。")
    if invoice.status != INV_PENDING:
        raise ServiceError("仅待审核发票可以驳回。")
    reason = (reason or "").strip()
    if len(reason) < 2:
        raise ServiceError("请填写驳回原因。")
    invoice.status = INV_REJECTED
    invoice.reject_reason = reason
    invoice.reviewed_at = utcnow()
    invoice.reviewer_id = operator.id
    db.session.commit()
    return invoice
