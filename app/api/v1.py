"""版本化 REST API。"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from app.api.auth import require_scopes
from app.api.openapi import openapi_spec
from app.constants import ROLE_CUSTOMER
from app.extensions import db
from app.models import Category, Order, Product, User
from app.models_v7 import Coupon, ProductSku, SupportTicket
from app.services import ServiceError, add_to_cart, place_order
from app.site_settings import get_settings

api_bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")


def _limit_offset():
    try:
        limit = min(100, max(1, int(request.args.get("limit") or 20)))
    except ValueError:
        limit = 20
    try:
        offset = max(0, min(100_000, int(request.args.get("offset") or 0)))
    except ValueError:
        offset = 0
    cursor = request.args.get("cursor", type=int)
    return limit, offset, cursor


def _fields(item: dict) -> dict:
    raw = (request.args.get("fields") or "").strip()
    if not raw:
        return item
    wanted = {part.strip() for part in raw.split(",") if part.strip()}
    return {key: value for key, value in item.items() if key in wanted}


def _page(query, serializer):
    limit, offset, cursor = _limit_offset()
    if cursor:
        query = query.filter(query.column_descriptions[0]["entity"].id > cursor)
        items = query.limit(limit).all()
    else:
        items = query.offset(offset).limit(limit).all()
    data = [_fields(serializer(item)) for item in items]
    next_cursor = items[-1].id if items else None
    return jsonify({"data": data, "next_cursor": next_cursor, "limit": limit})


def _product_json(product: Product) -> dict:
    return {
        "id": product.id,
        "name": product.name,
        "sku": product.sku,
        "price": float(product.price),
        "stock": product.stock,
        "unit": product.unit,
        "category_id": product.category_id,
        "on_shelf": bool(product.is_on_shelf),
    }


@api_bp.route("/health")
def health():
    return jsonify({"ok": True, "service": "v7", "api": "v1"})


@api_bp.route("/openapi.json")
def openapi():
    return jsonify(openapi_spec(request.url_root.rstrip("/")))


@api_bp.route("/products")
@require_scopes("products:read")
def products():
    query = Product.query.filter(Product.deleted_at.is_(None))
    q = (request.args.get("q") or "").strip()
    if q:
        query = query.filter(Product.name.ilike(f"%{q}%") | Product.sku.ilike(f"%{q}%"))
    sort = request.args.get("sort") or "id"
    if sort == "price":
        query = query.order_by(Product.price.asc(), Product.id.asc())
    elif sort == "-price":
        query = query.order_by(Product.price.desc(), Product.id.desc())
    else:
        query = query.order_by(Product.id.asc())
    return _page(query, _product_json)


@api_bp.route("/products/<int:product_id>")
@require_scopes("products:read")
def product_detail(product_id: int):
    product = db.session.get(Product, product_id)
    if not product or product.deleted_at:
        return jsonify({"error": "not_found"}), 404
    data = _product_json(product)
    data["skus"] = [
        {"id": sku.id, "sku": sku.sku, "price": float(sku.price), "stock": sku.stock, "attributes": sku.attributes}
        for sku in ProductSku.query.filter_by(product_id=product.id, is_active=True).all()
    ]
    return jsonify({"data": _fields(data)})


@api_bp.route("/categories")
@require_scopes("products:read")
def categories():
    query = Category.query.filter(Category.deleted_at.is_(None)).order_by(Category.id.asc())
    return _page(query, lambda c: {"id": c.id, "name": c.name, "slug": c.slug, "active": bool(c.is_active)})


@api_bp.route("/orders")
@require_scopes("orders:read")
def orders():
    query = Order.query.order_by(Order.id.asc())
    status = (request.args.get("status") or "").strip()
    if status:
        query = query.filter_by(status=status)
    return _page(
        query,
        lambda o: {
            "id": o.id,
            "order_no": o.order_no,
            "status": o.status,
            "payment_status": o.payment_status,
            "total_amount": float(o.total_amount),
            "user_id": o.user_id,
        },
    )


@api_bp.route("/orders/<int:order_id>")
@require_scopes("orders:read")
def order_detail(order_id: int):
    order = db.session.get(Order, order_id)
    if not order:
        return jsonify({"error": "not_found"}), 404
    return jsonify(
        {
            "data": _fields(
                {
                    "id": order.id,
                    "order_no": order.order_no,
                    "status": order.status,
                    "payment_status": order.payment_status,
                    "total_amount": float(order.total_amount),
                    "items": [
                        {"sku": item.sku, "name": item.product_name, "qty": item.quantity, "subtotal": float(item.subtotal)}
                        for item in order.items
                    ],
                }
            )
        }
    )


@api_bp.route("/orders", methods=["POST"])
@require_scopes("orders:write")
def create_order():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "malformed_json"}), 400
    try:
        user_id = int(payload.get("user_id") or 0)
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_customer"}), 400
    user = db.session.get(User, user_id)
    if not user or user.role != ROLE_CUSTOMER:
        return jsonify({"error": "invalid_customer"}), 400
    try:
        items = payload.get("items") or []
        if not isinstance(items, list):
            raise ValueError("items 必须是数组。")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("订单行格式无效。")
            add_to_cart(user, int(item.get("product_id")), int(item.get("quantity") or 1))
        order = place_order(
            user,
            payload.get("recipient_name") or user.name,
            payload.get("recipient_phone") or user.phone or "000000",
            payload.get("recipient_address") or user.address or "未填写地址信息",
            payload.get("notes") or "",
        )
    except (ServiceError, TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"data": {"id": order.id, "order_no": order.order_no, "total_amount": float(order.total_amount)}}), 201


@api_bp.route("/customers")
@require_scopes("customers:read")
def customers():
    query = User.query.filter_by(role=ROLE_CUSTOMER).order_by(User.id.asc())
    return _page(query, lambda u: {"id": u.id, "name": u.name, "email": u.email, "company": u.company})


@api_bp.route("/inventory")
@require_scopes("inventory:read")
def inventory():
    query = Product.query.filter(Product.deleted_at.is_(None)).order_by(Product.id.asc())
    return _page(query, lambda p: {"id": p.id, "sku": p.sku, "stock": p.stock, "low": bool(p.is_low_stock)})


@api_bp.route("/coupons")
@require_scopes("coupons:read")
def coupons():
    query = Coupon.query.filter(Coupon.deleted_at.is_(None)).order_by(Coupon.id.asc())
    return _page(query, lambda c: {"id": c.id, "code": c.code, "kind": c.kind, "amount": float(c.amount), "active": c.is_active})


@api_bp.route("/tickets")
@require_scopes("tickets:read")
def tickets():
    query = SupportTicket.query.order_by(SupportTicket.id.asc())
    return _page(query, lambda t: {"id": t.id, "ticket_no": t.ticket_no, "subject": t.subject, "status": t.status})


@api_bp.route("/config")
@require_scopes("config:read")
def config():
    settings = get_settings()
    return jsonify(
        {
            "data": _fields(
                {
                    "site_name": settings["site_name"],
                    "site_tagline": settings["site_tagline"],
                    "currency_symbol": settings["currency_symbol"],
                    "email_notifications": False,
                }
            )
        }
    )
