"""用户端 V7：收藏、地址、优惠券预览、批量下单、工单、会话与命令面板搜索。"""
from __future__ import annotations

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.commerce import add_sku_to_cart, apply_bulk_rows, parse_bulk_csv, preview_coupon, product_skus
from app.custom_fields import values_for
from app.extensions import db
from app.features import is_enabled
from app.helpers import customer_required
from app.models import Order, Product
from app.models_v7 import Favorite, FrequentList, FrequentListItem, ShippingAddress, SupportTicket
from app.services import ServiceError, add_to_cart, cart_summary
from app.sessions import list_sessions, revoke_others, revoke_session
from app.tickets import create_ticket, reply_ticket

shop_v7_bp = Blueprint("shop_v7", __name__)


@shop_v7_bp.route("/search.json")
def search_json():
    q = (request.args.get("q") or "").strip()
    results = []
    nav = [
        {"type": "nav", "title": "选购", "url": url_for("shop.index")},
        {"type": "nav", "title": "购物车", "url": url_for("shop.cart")},
        {"type": "nav", "title": "订单", "url": url_for("shop.orders")},
    ]
    if current_user.is_authenticated and current_user.is_admin:
        nav.append({"type": "nav", "title": "管理后台", "url": url_for("admin.dashboard")})
    if not q:
        return jsonify({"results": nav})
    like = f"%{q}%"
    for product in Product.query.filter(Product.is_on_shelf.is_(True), Product.deleted_at.is_(None)).filter(
        Product.name.ilike(like) | Product.sku.ilike(like)
    ).limit(8):
        results.append({"type": "product", "title": product.name, "subtitle": product.sku, "url": url_for("shop.product_detail", product_id=product.id)})
    if current_user.is_authenticated and current_user.is_customer:
        for order in Order.query.filter_by(user_id=current_user.id).filter(Order.order_no.ilike(like)).limit(6):
            results.append({"type": "order", "title": order.order_no, "subtitle": order.status_label, "url": url_for("shop.order_detail", order_id=order.id)})
    elif current_user.is_authenticated and current_user.is_admin:
        for order in Order.query.filter(Order.order_no.ilike(like)).limit(6):
            results.append({"type": "order", "title": order.order_no, "subtitle": order.status_label, "url": url_for("admin.order_detail", order_id=order.id)})
    results.extend([item for item in nav if q.lower() in item["title"].lower()])
    return jsonify({"results": results[:20]})


@shop_v7_bp.route("/favorites")
@customer_required
def favorites():
    if not is_enabled("favorites"):
        abort(404)
    items = Favorite.query.filter_by(user_id=current_user.id).order_by(Favorite.id.desc()).all()
    lists = FrequentList.query.filter_by(user_id=current_user.id).all()
    return render_template("shop/favorites.html", items=items, lists=lists)


@shop_v7_bp.route("/favorites/<int:product_id>", methods=["POST"])
@customer_required
def favorite_toggle(product_id: int):
    product = db.session.get(Product, product_id)
    if not product or product.deleted_at:
        abort(404)
    row = Favorite.query.filter_by(user_id=current_user.id, product_id=product.id).first()
    if row:
        db.session.delete(row)
        flash("已取消收藏。", "success")
    else:
        db.session.add(Favorite(user_id=current_user.id, product_id=product.id))
        flash("已加入收藏。", "success")
    db.session.commit()
    return redirect(request.form.get("next") or url_for("shop.product_detail", product_id=product.id))


@shop_v7_bp.route("/lists", methods=["POST"])
@customer_required
def frequent_list_create():
    name = (request.form.get("name") or "").strip() or "常购清单"
    row = FrequentList(user_id=current_user.id, name=name[:80])
    db.session.add(row)
    db.session.commit()
    flash("常购清单已创建。", "success")
    return redirect(url_for("shop_v7.favorites"))


@shop_v7_bp.route("/lists/<int:list_id>/add", methods=["POST"])
@customer_required
def frequent_list_add(list_id: int):
    row = db.session.get(FrequentList, list_id)
    if not row or row.user_id != current_user.id:
        abort(404)
    product_id = request.form.get("product_id", type=int)
    qty = request.form.get("quantity", type=int) or 1
    from app.models import Product

    product = db.session.get(Product, product_id) if product_id else None
    if product is None or product.deleted_at or not product.is_on_shelf:
        abort(404)
    db.session.add(FrequentListItem(list_id=row.id, product_id=product.id, quantity=max(1, min(qty, 9999))))
    db.session.commit()
    flash("已加入常购清单。", "success")
    return redirect(url_for("shop_v7.favorites"))


@shop_v7_bp.route("/orders/<int:order_id>/reorder", methods=["POST"])
@customer_required
def reorder(order_id: int):
    order = db.session.get(Order, order_id)
    if not order or order.user_id != current_user.id:
        abort(404)
    try:
        for item in order.items:
            if item.sku_id:
                add_sku_to_cart(current_user, item.sku_id, item.quantity)
            elif item.product_id:
                add_to_cart(current_user, item.product_id, item.quantity)
        flash("已将订单商品重新加入购物车。", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(url_for("shop.cart"))


@shop_v7_bp.route("/cart/sku", methods=["POST"])
@customer_required
def cart_add_sku():
    try:
        add_sku_to_cart(current_user, request.form.get("sku_id", type=int), request.form.get("quantity", type=int) or 1)
        flash("已加入购物车。", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(request.form.get("next") or url_for("shop.cart"))


@shop_v7_bp.route("/bulk-order", methods=["GET", "POST"])
@customer_required
def bulk_order():
    if not is_enabled("bulk_ordering"):
        abort(404)
    preview = None
    raw = ""
    if request.method == "POST":
        raw = request.form.get("csv_text") or ""
        upload = request.files.get("csv_file")
        if upload and upload.filename:
            raw = upload.read().decode("utf-8", errors="replace")
        preview = parse_bulk_csv(raw)
        if request.form.get("action") == "apply":
            try:
                added = apply_bulk_rows(current_user, preview)
                flash(f"已加入 {added} 行商品。", "success")
                return redirect(url_for("shop.cart"))
            except ServiceError as exc:
                flash(str(exc), "error")
    return render_template("shop/bulk_order.html", preview=preview, csv_text=raw)


@shop_v7_bp.route("/addresses", methods=["GET", "POST"])
@customer_required
def addresses():
    if request.method == "POST":
        row = ShippingAddress(
            user_id=current_user.id,
            recipient_name=(request.form.get("recipient_name") or "").strip()[:80],
            phone=(request.form.get("phone") or "").strip()[:20],
            address=(request.form.get("address") or "").strip()[:255],
            is_default=bool(request.form.get("is_default")),
        )
        if len(row.recipient_name) < 2 or len(row.address) < 5 or not row.phone:
            flash("请完整填写收货地址。", "error")
        else:
            if row.is_default:
                ShippingAddress.query.filter_by(user_id=current_user.id).update({"is_default": False})
            db.session.add(row)
            db.session.commit()
            flash("地址已保存。", "success")
            return redirect(url_for("shop_v7.addresses"))
    items = ShippingAddress.query.filter_by(user_id=current_user.id).order_by(ShippingAddress.is_default.desc()).all()
    return render_template("shop/addresses.html", addresses=items)


@shop_v7_bp.route("/checkout/coupon-preview", methods=["POST"])
@customer_required
def coupon_preview():
    summary = cart_summary(current_user)
    try:
        result = preview_coupon(current_user, request.form.get("code") or "", summary["total"])
        return jsonify({"ok": True, "discount": float(result["discount"]), "payable": float(result["payable"])})
    except ServiceError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400


@shop_v7_bp.route("/tickets", methods=["GET", "POST"])
@customer_required
def tickets():
    if not is_enabled("tickets"):
        abort(404)
    if request.method == "POST":
        try:
            ticket = create_ticket(
                current_user,
                request.form.get("subject") or "",
                request.form.get("body") or "",
                request.form.get("order_id", type=int),
            )
            flash("工单已提交，进度会显示在本页。", "success")
            return redirect(url_for("shop_v7.ticket_detail", ticket_id=ticket.id))
        except ServiceError as exc:
            flash(str(exc), "error")
    items = SupportTicket.query.filter_by(user_id=current_user.id).order_by(SupportTicket.id.desc()).all()
    orders = Order.query.filter_by(user_id=current_user.id).order_by(Order.id.desc()).limit(20).all()
    return render_template("shop/tickets.html", tickets=items, orders=orders)


@shop_v7_bp.route("/tickets/<int:ticket_id>", methods=["GET", "POST"])
@customer_required
def ticket_detail(ticket_id: int):
    ticket = db.session.get(SupportTicket, ticket_id)
    if not ticket or ticket.user_id != current_user.id:
        abort(404)
    if request.method == "POST":
        try:
            reply_ticket(ticket, current_user, request.form.get("body") or "")
            flash("回复已提交。", "success")
            return redirect(url_for("shop_v7.ticket_detail", ticket_id=ticket.id))
        except ServiceError as exc:
            flash(str(exc), "error")
    return render_template("shop/ticket_detail.html", ticket=ticket)


@shop_v7_bp.route("/sessions")
@login_required
def sessions_page():
    rows = list_sessions(current_user.id)
    return render_template("shop/sessions.html", sessions=rows)


@shop_v7_bp.route("/sessions/revoke-others", methods=["POST"])
@login_required
def sessions_revoke_others():
    count = revoke_others(current_user.id)
    flash(f"已退出其他 {count} 台设备。", "success")
    return redirect(url_for("shop_v7.sessions_page"))


@shop_v7_bp.route("/sessions/<int:session_id>/revoke", methods=["POST"])
@login_required
def sessions_revoke(session_id: int):
    if not revoke_session(current_user.id, session_id):
        abort(404)
    flash("会话已撤销。", "success")
    return redirect(url_for("shop_v7.sessions_page"))


@shop_v7_bp.app_context_processor
def inject_product_helpers():
    return {"product_skus": product_skus, "custom_field_values": values_for}
