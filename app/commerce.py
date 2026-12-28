"""SKU、阶梯价、客户等级与优惠券计价。无扩展数据时价格与 V6 完全一致。"""
from __future__ import annotations

import json
from datetime import timezone
from decimal import Decimal

from app.extensions import db
from app.features import is_enabled
from app.hooks import hooks
from app.models import Product, User, utcnow
from app.models_v7 import (
    CartSkuItem,
    Coupon,
    CouponRedemption,
    CustomerTier,
    PriceTier,
    ProductSku,
    TierPrice,
)
from app.services import ServiceError, _as_decimal


def _aware(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def product_skus(product: Product) -> list[ProductSku]:
    if not is_enabled("skus"):
        return []
    return ProductSku.query.filter_by(product_id=product.id, is_active=True).order_by(ProductSku.id).all()


def sku_label(sku: ProductSku) -> str:
    try:
        data = json.loads(sku.attributes or "{}")
    except json.JSONDecodeError:
        data = {}
    if isinstance(data, dict) and data:
        return " / ".join(f"{k}:{v}" for k, v in data.items())
    return sku.sku


def wholesale_price(product: Product, quantity: int, sku: ProductSku | None = None) -> Decimal:
    base = _as_decimal(sku.price if sku is not None else product.price)
    if not is_enabled("skus"):
        return base
    query = PriceTier.query.filter_by(product_id=product.id).filter(PriceTier.min_qty <= quantity)
    if sku is not None:
        query = query.filter((PriceTier.sku_id == sku.id) | (PriceTier.sku_id.is_(None)))
    else:
        query = query.filter(PriceTier.sku_id.is_(None))
    tier = query.order_by(PriceTier.min_qty.desc()).first()
    if tier:
        return _as_decimal(tier.unit_price)
    return base


def tier_adjusted_price(user: User | None, product: Product, unit_price: Decimal) -> Decimal:
    if not user or not is_enabled("tiers") or not getattr(user, "tier_id", None):
        return unit_price
    special = TierPrice.query.filter_by(tier_id=user.tier_id, product_id=product.id).first()
    if special:
        return _as_decimal(special.unit_price)
    tier = db.session.get(CustomerTier, user.tier_id)
    if tier and tier.is_active and Decimal(str(tier.discount_percent or 0)) > 0:
        factor = (Decimal("100") - Decimal(str(tier.discount_percent))) / Decimal("100")
        return _as_decimal(unit_price * factor)
    return unit_price


def unit_price_for(user: User | None, product: Product, quantity: int, sku: ProductSku | None = None) -> Decimal:
    price = wholesale_price(product, quantity, sku)
    price = tier_adjusted_price(user, product, price)
    price = hooks.apply("before_price_calculate", price, user=user, product=product, quantity=quantity, sku=sku)
    return _as_decimal(price)


def find_coupon(code: str) -> Coupon | None:
    text = (code or "").strip().upper()
    if not text or not is_enabled("coupons"):
        return None
    return Coupon.query.filter_by(code=text).filter(Coupon.deleted_at.is_(None)).first()


def coupon_discount(coupon: Coupon, user: User, subtotal: Decimal) -> Decimal:
    if coupon is None or not coupon.is_active or coupon.deleted_at is not None:
        raise ServiceError("优惠券无效。")
    now = utcnow()
    if coupon.starts_at and _aware(coupon.starts_at) > now:
        raise ServiceError("优惠券尚未生效。")
    if coupon.ends_at and _aware(coupon.ends_at) < now:
        raise ServiceError("优惠券已过期。")
    if Decimal(str(coupon.min_spend or 0)) > subtotal:
        raise ServiceError("未达到优惠券最低消费金额。")
    if coupon.max_uses and coupon.used_count >= coupon.max_uses:
        raise ServiceError("优惠券已达使用上限。")
    used = CouponRedemption.query.filter_by(coupon_id=coupon.id, user_id=user.id).count()
    if coupon.per_user_limit and used >= coupon.per_user_limit:
        raise ServiceError("您已达到该优惠券的使用次数上限。")
    if coupon.kind == "percent":
        discount = _as_decimal(subtotal * Decimal(str(coupon.amount)) / Decimal("100"))
    else:
        discount = _as_decimal(coupon.amount)
    if discount > subtotal:
        discount = subtotal
    if discount < 0:
        discount = Decimal("0.00")
    return discount


def preview_coupon(user: User, code: str, subtotal: Decimal) -> dict:
    coupon = find_coupon(code)
    if coupon is None:
        raise ServiceError("优惠券不存在。")
    discount = coupon_discount(coupon, user, subtotal)
    return {"code": coupon.code, "discount": discount, "payable": _as_decimal(subtotal - discount)}


def add_sku_to_cart(user: User, sku_id: int, quantity: int) -> CartSkuItem:
    if quantity < 1:
        raise ServiceError("数量至少为 1。")
    sku = db.session.get(ProductSku, sku_id)
    if not sku or not sku.is_active or not sku.product or not sku.product.is_on_shelf:
        raise ServiceError("规格不存在或已下架。")
    if getattr(sku.product, "deleted_at", None):
        raise ServiceError("商品不存在或已下架。")
    item = CartSkuItem.query.filter_by(user_id=user.id, sku_id=sku.id).first()
    new_qty = quantity if item is None else item.quantity + quantity
    if new_qty > sku.stock:
        raise ServiceError(f"库存不足，当前仅剩 {sku.stock}。")
    if item is None:
        item = CartSkuItem(user_id=user.id, sku_id=sku.id, quantity=new_qty)
        db.session.add(item)
    else:
        item.quantity = new_qty
    db.session.commit()
    return item


def parse_bulk_csv(text: str) -> list[dict]:
    rows = []
    errors = []
    lines = [line.strip() for line in (text or "").replace("\r\n", "\n").split("\n") if line.strip()]
    if lines and lines[0].lower().replace(" ", "") in {"sku,qty", "sku,quantity"}:
        lines = lines[1:]
    for index, line in enumerate(lines, start=1):
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            errors.append(f"第 {index} 行格式应为 sku,qty")
            continue
        sku_code, qty_raw = parts[0], parts[1]
        if sku_code[:1] in {"=", "+", "-", "@"} or any(ord(ch) < 32 for ch in sku_code):
            errors.append(f"第 {index} 行 SKU 含有非法字符")
            continue
        try:
            qty = int(qty_raw)
        except ValueError:
            errors.append(f"第 {index} 行数量无效")
            continue
        if qty < 1:
            errors.append(f"第 {index} 行数量至少为 1")
            continue
        product = Product.query.filter_by(sku=sku_code).first()
        sku = ProductSku.query.filter_by(sku=sku_code).first()
        if product and getattr(product, "deleted_at", None):
            product = None
        if not product and not sku:
            errors.append(f"第 {index} 行 SKU 不存在：{sku_code}")
            continue
        rows.append({"sku": sku_code, "qty": qty, "product": product, "variant": sku})
    return {"rows": rows, "errors": errors}


def apply_bulk_rows(user: User, parsed: dict) -> int:
    from app.services import add_to_cart

    if parsed["errors"]:
        raise ServiceError("；".join(parsed["errors"]))
    added = 0
    for row in parsed["rows"]:
        if row["variant"] is not None:
            add_sku_to_cart(user, row["variant"].id, row["qty"])
        else:
            add_to_cart(user, row["product"].id, row["qty"])
        added += 1
    return added
