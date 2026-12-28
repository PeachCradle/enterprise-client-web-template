"""订单、库存与统计业务逻辑。"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.constants import (
    ADMIN_TRANSITIONS,
    CUSTOMER_CANCELABLE,
    PAY_PAID,
    PAY_UNPAID,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_CONFIRMED,
    STATUS_PENDING,
    STATUS_SHIPPING,
    STOCK_REASON_ADJUST,
    STOCK_REASON_CANCEL,
    STOCK_REASON_ORDER,
)
from app.extensions import db
from app.helpers import local_now
from app.models import CartItem, Category, Order, OrderItem, Product, StockMovement, User, utcnow


class ServiceError(Exception):
    """业务规则错误。"""


def _as_decimal(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def next_order_no() -> str:
    today = local_now().strftime("%Y%m%d")
    return f"CX{today}{uuid.uuid4().hex[:6].upper()}"


def record_stock(product: Product, delta: int, reason: str, operator_id=None, order_id=None, note="") -> None:
    product.stock = int(product.stock) + int(delta)
    if product.stock < 0:
        raise ServiceError(f"「{product.name}」库存不足。")
    db.session.add(
        StockMovement(
            product_id=product.id,
            delta=delta,
            stock_after=product.stock,
            reason=reason,
            operator_id=operator_id,
            order_id=order_id,
            note=note,
        )
    )


def add_to_cart(user: User, product_id: int, quantity: int) -> CartItem:
    if quantity < 1:
        raise ServiceError("数量至少为 1。")
    product = db.session.get(Product, product_id)
    if not product or not product.is_on_shelf or not product.category or not product.category.is_active:
        raise ServiceError("商品不存在或已下架。")
    if getattr(product, "deleted_at", None):
        raise ServiceError("商品不存在或已下架。")
    from app.commerce import product_skus

    if product_skus(product):
        raise ServiceError("请选择商品规格后再加入购物车。")
    item = CartItem.query.filter_by(user_id=user.id, product_id=product.id).first()
    new_qty = quantity if item is None else item.quantity + quantity
    if new_qty > product.stock:
        raise ServiceError(f"库存不足，当前仅剩 {product.stock} {product.unit}。")
    if item is None:
        item = CartItem(user_id=user.id, product_id=product.id, quantity=new_qty)
        db.session.add(item)
    else:
        item.quantity = new_qty
    db.session.commit()
    return item


def update_cart_item(user: User, product_id: int, quantity: int) -> None:
    item = CartItem.query.filter_by(user_id=user.id, product_id=product_id).first()
    if not item:
        raise ServiceError("购物车中没有该商品。")
    if quantity <= 0:
        db.session.delete(item)
        db.session.commit()
        return
    product = item.product
    if not product or not product.is_on_shelf or not product.category or not product.category.is_active:
        raise ServiceError("商品已下架，请从购物车移除。")
    if quantity > product.stock:
        raise ServiceError(f"库存不足，当前仅剩 {product.stock} {product.unit}。")
    item.quantity = quantity
    db.session.commit()


def cart_summary(user: User) -> dict:
    from app.commerce import sku_label, unit_price_for
    from app.models_v7 import CartSkuItem

    items = (
        CartItem.query.filter_by(user_id=user.id)
        .join(Product)
        .order_by(CartItem.updated_at.desc())
        .all()
    )
    sku_items = CartSkuItem.query.filter_by(user_id=user.id).order_by(CartSkuItem.updated_at.desc()).all()
    total = Decimal("0.00")
    count = 0
    for item in items:
        price = unit_price_for(user, item.product, item.quantity)
        item.display_price = price
        item.display_name = item.product.name
        item.line_subtotal = price * item.quantity
        total += item.line_subtotal
        count += item.quantity
    sku_rows = []
    for item in sku_items:
        sku = item.sku
        product = sku.product if sku else None
        if not sku or not product:
            continue
        price = unit_price_for(user, product, item.quantity, sku)
        sku_rows.append(
            {
                "item": item,
                "sku": sku,
                "product": product,
                "name": f"{product.name} · {sku_label(sku)}",
                "price": price,
                "quantity": item.quantity,
                "subtotal": price * item.quantity,
                "stock": sku.stock,
            }
        )
        total += price * item.quantity
        count += item.quantity
    return {"items": items, "sku_items": sku_rows, "total": total, "count": count}


def place_order(user: User, recipient_name: str, recipient_phone: str, recipient_address: str, notes: str = "", coupon_code: str = "") -> Order:
    from app.commerce import coupon_discount, find_coupon, sku_label, unit_price_for
    from app.hooks import hooks
    from app.models_v7 import CartSkuItem, CouponRedemption

    items = CartItem.query.filter_by(user_id=user.id).all()
    sku_items = CartSkuItem.query.filter_by(user_id=user.id).all()
    if not items and not sku_items:
        raise ServiceError("购物车是空的。")
    hooks.emit("before_order_create", user=user, items=items, sku_items=sku_items)

    recipient_name = (recipient_name or "").strip()
    recipient_phone = (recipient_phone or "").strip()
    recipient_address = (recipient_address or "").strip()
    notes = (notes or "").strip()
    if len(recipient_name) < 2:
        raise ServiceError("请填写收货人。")
    if len(recipient_address) < 5:
        raise ServiceError("请填写完整收货地址。")
    if not recipient_phone:
        raise ServiceError("请填写联系电话。")

    try:
        order = Order(
            order_no=next_order_no(),
            user_id=user.id,
            status=STATUS_PENDING,
            recipient_name=recipient_name,
            recipient_phone=recipient_phone,
            recipient_address=recipient_address,
            notes=notes,
            total_amount=Decimal("0.00"),
            payment_status=PAY_UNPAID,
        )
        db.session.add(order)
        db.session.flush()

        total = Decimal("0.00")
        for cart_item in items:
            product = db.session.get(Product, cart_item.product_id)
            if not product or not product.is_on_shelf or not product.category or not product.category.is_active:
                pname = product.name if product else (cart_item.product.name if cart_item.product else "商品")
                raise ServiceError(f"「{pname}」已下架，请返回购物车调整。")
            # 原子扣减库存，避免 SQLite 并发下超卖
            updated = db.session.execute(
                db.update(Product)
                .where(
                    Product.id == product.id,
                    Product.is_on_shelf.is_(True),
                    Product.stock >= cart_item.quantity,
                )
                .values(stock=Product.stock - cart_item.quantity)
            ).rowcount
            if updated != 1:
                db.session.expire(product)
                product = db.session.get(Product, cart_item.product_id)
                left = product.stock if product else 0
                unit = product.unit if product else "件"
                raise ServiceError(f"「{product.name if product else '商品'}」库存不足，当前仅剩 {left} {unit}。")
            db.session.expire(product)
            product = db.session.get(Product, cart_item.product_id)
            unit_price = unit_price_for(user, product, cart_item.quantity)
            subtotal = unit_price * cart_item.quantity
            db.session.add(
                OrderItem(
                    order_id=order.id,
                    product_id=product.id,
                    product_name=product.name,
                    sku=product.sku,
                    unit_price=unit_price,
                    quantity=cart_item.quantity,
                    subtotal=subtotal,
                )
            )
            db.session.add(
                StockMovement(
                    product_id=product.id,
                    delta=-cart_item.quantity,
                    stock_after=int(product.stock),
                    reason=STOCK_REASON_ORDER,
                    operator_id=user.id,
                    order_id=order.id,
                    note=f"订单 {order.order_no} 扣减库存",
                )
            )
            total += subtotal
            db.session.delete(cart_item)

        for sku_item in sku_items:
            sku = sku_item.sku
            product = sku.product if sku else None
            if not sku or not sku.is_active or not product or not product.is_on_shelf:
                raise ServiceError("购物车中含有无效规格，请返回购物车调整。")
            updated = db.session.execute(
                db.update(type(sku))
                .where(type(sku).id == sku.id, type(sku).stock >= sku_item.quantity)
                .values(stock=type(sku).stock - sku_item.quantity)
            ).rowcount
            if updated != 1:
                raise ServiceError(f"「{product.name}」规格库存不足。")
            db.session.expire(sku)
            sku = db.session.get(type(sku), sku_item.sku_id)
            unit_price = unit_price_for(user, product, sku_item.quantity, sku)
            subtotal = unit_price * sku_item.quantity
            db.session.add(
                OrderItem(
                    order_id=order.id,
                    product_id=product.id,
                    product_name=product.name,
                    sku=sku.sku,
                    sku_id=sku.id,
                    variant_label=sku_label(sku),
                    unit_price=unit_price,
                    quantity=sku_item.quantity,
                    subtotal=subtotal,
                )
            )
            total += subtotal
            db.session.delete(sku_item)

        discount = Decimal("0.00")
        coupon = find_coupon(coupon_code) if coupon_code else None
        if coupon_code and coupon is None:
            raise ServiceError("优惠券不存在。")
        if coupon is not None:
            discount = coupon_discount(coupon, user, total)
            coupon.used_count = int(coupon.used_count or 0) + 1
            db.session.add(CouponRedemption(coupon_id=coupon.id, user_id=user.id, order_id=order.id))
            order.coupon_code = coupon.code
        order.discount_amount = discount
        order.total_amount = total - discount
        db.session.commit()
        hooks.emit("after_order_create", order=order, user=user)
        try:
            from app.webhooks_out import enqueue_event

            enqueue_event("order.created", {"order_no": order.order_no, "total": float(order.total_amount)})
        except Exception:
            from flask import current_app

            current_app.logger.debug("order webhooks skipped", exc_info=True)
        return order
    except ServiceError:
        db.session.rollback()
        raise
    except IntegrityError:
        db.session.rollback()
        raise ServiceError("下单失败，请稍后重试。")
    except Exception:
        db.session.rollback()
        raise


def restore_stock_for_order(order: Order, operator_id=None, note="") -> None:
    from app.models_v7 import ProductSku

    for item in order.items:
        if getattr(item, "sku_id", None):
            sku = db.session.get(ProductSku, item.sku_id)
            if sku:
                sku.stock = int(sku.stock) + int(item.quantity)
            continue
        if not item.product_id:
            continue
        product = db.session.get(Product, item.product_id)
        if not product:
            continue
        record_stock(
            product,
            item.quantity,
            STOCK_REASON_CANCEL,
            operator_id=operator_id,
            order_id=order.id,
            note=note or f"订单 {order.order_no} 取消回库",
        )


def change_order_status(order: Order, new_status: str, operator: User, cancel_reason: str = "") -> Order:
    if not operator.is_admin:
        raise ServiceError("无权修改订单状态。")
    allowed = ADMIN_TRANSITIONS.get(order.status, set())
    if new_status not in allowed:
        raise ServiceError("当前状态不允许该操作。")
    if new_status == STATUS_CONFIRMED and order.payment_status != PAY_PAID:
        raise ServiceError("订单尚未支付，确认前请等待客户完成付款。")
    if new_status == STATUS_CANCELLED and order.payment_status == PAY_PAID:
        raise ServiceError("已支付订单不能直接取消，请使用下方「退款」功能完成退款并取消订单。")
    now = utcnow()
    if new_status == STATUS_CANCELLED:
        restore_stock_for_order(order, operator_id=operator.id)
        order.cancelled_at = now
        order.cancel_reason = (cancel_reason or "").strip() or "后台取消"
    elif new_status == STATUS_CONFIRMED:
        order.confirmed_at = now
    elif new_status == STATUS_SHIPPING:
        order.shipped_at = now
    elif new_status == STATUS_COMPLETED:
        order.completed_at = now
    order.status = new_status
    order.updated_at = now
    db.session.commit()
    return order


def customer_cancel_order(order: Order, user: User, reason: str = "") -> Order:
    if order.user_id != user.id:
        raise ServiceError("无权取消该订单。")
    if order.status not in CUSTOMER_CANCELABLE:
        raise ServiceError("仅待确认订单可由客户取消。")
    if order.payment_status == PAY_PAID:
        raise ServiceError("已支付订单请联系企业办理退款。")
    restore_stock_for_order(order, operator_id=user.id, note=f"客户取消订单 {order.order_no}")
    order.status = STATUS_CANCELLED
    order.cancelled_at = utcnow()
    order.cancel_reason = (reason or "").strip() or "客户取消"
    db.session.commit()
    return order


def adjust_stock(product: Product, delta: int, operator: User, note: str = "") -> Product:
    if delta == 0:
        raise ServiceError("调整数量不能为 0。")
    record_stock(
        product,
        delta,
        STOCK_REASON_ADJUST,
        operator_id=operator.id,
        note=note or "后台库存调整",
    )
    db.session.commit()
    return product


def dashboard_stats() -> dict:
    local_now_value = local_now()
    local_today = local_now_value.replace(hour=0, minute=0, second=0, microsecond=0)
    local_month = local_today.replace(day=1)
    start_today = local_today.astimezone(timezone.utc)
    start_month = local_month.astimezone(timezone.utc)

    orders_today = Order.query.filter(Order.created_at >= start_today).count()
    pending_count = Order.query.filter_by(status=STATUS_PENDING).count()
    revenue_today = (
        db.session.query(func.coalesce(func.sum(Order.total_amount), 0))
        .filter(Order.created_at >= start_today, Order.status != STATUS_CANCELLED, Order.payment_status == PAY_PAID)
        .scalar()
    )
    revenue_month = (
        db.session.query(func.coalesce(func.sum(Order.total_amount), 0))
        .filter(Order.created_at >= start_month, Order.status != STATUS_CANCELLED, Order.payment_status == PAY_PAID)
        .scalar()
    )
    low_stock_count = Product.query.filter(
        Product.is_on_shelf.is_(True), Product.stock <= Product.low_stock_threshold
    ).count()
    customer_count = User.query.filter_by(role="customer").count()

    top_rows = (
        db.session.query(
            OrderItem.product_name,
            func.sum(OrderItem.quantity).label("qty"),
            func.sum(OrderItem.subtotal).label("amount"),
        )
        .join(Order)
        .filter(Order.status != STATUS_CANCELLED)
        .group_by(OrderItem.product_name)
        .order_by(func.sum(OrderItem.quantity).desc())
        .limit(6)
        .all()
    )

    days = []
    for i in range(6, -1, -1):
        local_day = local_today - timedelta(days=i)
        day = local_day.date()
        day_start = local_day.astimezone(timezone.utc)
        day_end = (local_day + timedelta(days=1)).astimezone(timezone.utc)
        count = Order.query.filter(Order.created_at >= day_start, Order.created_at < day_end).count()
        amount = (
            db.session.query(func.coalesce(func.sum(Order.total_amount), 0))
            .filter(
                Order.created_at >= day_start,
                Order.created_at < day_end,
                Order.status != STATUS_CANCELLED,
            )
            .scalar()
        )
        days.append({"label": day.strftime("%m-%d"), "count": int(count), "amount": float(amount or 0)})

    max_count = max((d["count"] for d in days), default=1) or 1
    max_amount = max((d["amount"] for d in days), default=1) or 1
    max_qty = max((int(r.qty) for r in top_rows), default=1) or 1

    return {
        "orders_today": orders_today,
        "pending_count": pending_count,
        "revenue_today": float(revenue_today or 0),
        "revenue_month": float(revenue_month or 0),
        "low_stock_count": low_stock_count,
        "customer_count": customer_count,
        "top_products": [
            {"name": r.product_name, "qty": int(r.qty), "amount": float(r.amount), "pct": int(int(r.qty) / max_qty * 100)}
            for r in top_rows
        ],
        "days": days,
        "max_count": max_count,
        "max_amount": max_amount,
        "on_shelf_count": Product.query.filter_by(is_on_shelf=True).count(),
        "category_count": Category.query.filter_by(is_active=True).count(),
    }
