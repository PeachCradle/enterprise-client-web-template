"""用户端：目录、购物车、下单、订单与账户。"""
from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, send_from_directory, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import or_

from app.auth_flow import begin_login, guard_login, invalidate_sessions_on_logout
from app.constants import ROLE_CUSTOMER
from app.security import (
    audit,
    note_register_attempt,
    register_failure,
    register_rate_limited,
    safe_next_url,
)
from app.extensions import db
from app.billing import (
    apply_webhook,
    confirm_sandbox_payment,
    create_payment_for_order,
    expire_if_needed,
    request_invoice,
    save_invoice_title,
)
from app.constants import USDT_NETWORK_WARNING
from app.account import apply_password_change
from app.crypto import dummy_verify_password
from app.forms import (
    CheckoutForm,
    InvoiceRequestForm,
    InvoiceTitleForm,
    LoginForm,
    PasswordForm,
    ProfileForm,
    RegisterForm,
)
from app.helpers import customer_required, paginate_query
from app.invoice_pdf import invoice_dir
from app.models import Category, Invoice, InvoiceTitle, Order, Payment, Product, User, utcnow
from app.payments import get_provider, list_providers
from app.payments.qr import address_qr_png
from flask import Response
from app.features import is_enabled
from app.services import (
    ServiceError,
    add_to_cart,
    cart_summary,
    customer_cancel_order,
    place_order,
    update_cart_item,
)
shop_bp = Blueprint("shop", __name__)


def _safe_next(default_endpoint: str) -> str:
    nxt = request.args.get("next") or request.form.get("next") or ""
    return safe_next_url(nxt, url_for(default_endpoint))


def sandbox_mode_active() -> bool:
    """是否为沙箱（演示）支付模式，用于显示「测试模式」横幅。"""
    from flask import current_app

    return str(current_app.config.get("PAYMENT_MODE", "sandbox")).lower() != "live"


def sandbox_self_confirm_allowed() -> bool:
    """客户能否在页面上自行把演示支付标记为成功。

    正式模式永远不允许。沙箱模式下默认只允许本机（127.0.0.1 / ::1）访问；
    只有显式设置 SANDBOX_SELF_CONFIRM=1 时，才允许其他设备（如同一局域网）自助确认。
    """
    from flask import current_app

    if str(current_app.config.get("PAYMENT_MODE", "sandbox")).lower() == "live":
        return False
    flag = str(current_app.config.get("SANDBOX_SELF_CONFIRM") or "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        return True
    from app.security import client_ip

    return client_ip() in {"127.0.0.1", "::1"}


@shop_bp.route("/")
def index():
    q = (request.args.get("q") or "").strip()
    category_slug = (request.args.get("category") or "").strip()
    page = request.args.get("page", 1, type=int)

    categories = Category.query.filter_by(is_active=True).filter(Category.deleted_at.is_(None)).order_by(Category.sort_order, Category.id).all()
    query = Product.query.filter_by(is_on_shelf=True).filter(Product.deleted_at.is_(None)).join(Category).filter(Category.is_active.is_(True), Category.deleted_at.is_(None))
    active_category = None
    if category_slug:
        active_category = Category.query.filter_by(slug=category_slug, is_active=True).first()
        if active_category:
            query = query.filter(Product.category_id == active_category.id)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Product.name.ilike(like), Product.sku.ilike(like), Product.description.ilike(like)))
    query = query.order_by(Product.updated_at.desc(), Product.id.desc())
    pagination = paginate_query(query, page, per_page=12)
    featured = (
        Product.query.filter_by(is_on_shelf=True)
        .filter(Product.deleted_at.is_(None))
        .join(Category)
        .filter(Category.is_active.is_(True), Category.deleted_at.is_(None))
        .order_by(Product.stock.desc())
        .limit(4)
        .all()
        if not q and not category_slug and page == 1
        else []
    )
    return render_template(
        "shop/index.html",
        categories=categories,
        products=pagination["items"],
        pagination=pagination,
        q=q,
        active_category=active_category,
        featured=featured,
    )


@shop_bp.route("/p/<int:product_id>")
def product_detail(product_id: int):
    product = db.session.get(Product, product_id)
    if not product or not product.is_on_shelf or product.deleted_at or not product.category or not product.category.is_active:
        abort(404)
    related = (
        Product.query.filter(
            Product.category_id == product.category_id,
            Product.id != product.id,
            Product.is_on_shelf.is_(True),
        )
        .limit(4)
        .all()
    )
    return render_template("shop/product.html", product=product, related=related)


@shop_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        if current_user.is_admin:
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("shop.index"))
    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        locked = guard_login(email, "shop")
        if locked:
            flash(locked, "error")
            return render_template("auth/login.html", form=form, portal="shop")
        user = User.query.filter_by(email=email).first()
        if user is None:
            dummy_verify_password(form.password.data)
        if not user or not user.check_password(form.password.data) or not user.is_customer:
            register_failure(email, "shop")
            audit("login_failed", "客户登录失败", target=email)
            db.session.commit()
            flash("邮箱或密码不正确。", "error")
        elif not user.is_active:
            flash("该账号已被停用，请联系企业管理员。", "error")
        else:
            flash("欢迎回来。", "success")
            return begin_login(user, form.password.data, form.remember.data, "shop", request.args.get("next") or request.form.get("next") or "")
    return render_template("auth/login.html", form=form, portal="shop")


@shop_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("shop.index"))
    form = RegisterForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if register_rate_limited():
            flash("注册请求过于频繁，请 15 分钟后再试。", "error")
            return render_template("auth/register.html", form=form), 429
        note_register_attempt()
        if User.query.filter_by(email=email).first():
            # 不透露该邮箱是否已注册
            flash("无法完成注册。如果您已有账号，请直接登录或更换邮箱后再试。", "error")
        else:
            user = User(
                email=email,
                name=form.name.data.strip(),
                phone=(form.phone.data or "").strip(),
                company=(form.company.data or "").strip(),
                role=ROLE_CUSTOMER,
            )
            user.set_password(form.password.data)
            db.session.add(user)
            db.session.commit()
            session.clear()
            login_user(user)
            session.permanent = True
            flash("注册成功，开始选购吧。", "success")
            return redirect(url_for("shop.index"))
    return render_template("auth/register.html", form=form)


@shop_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    invalidate_sessions_on_logout()
    logout_user()
    flash("已退出登录。", "success")
    return redirect(url_for("shop.index"))


@shop_bp.route("/cart")
@customer_required
def cart():
    summary = cart_summary(current_user)
    return render_template("shop/cart.html", **summary)


@shop_bp.route("/cart/add", methods=["POST"])
@customer_required
def cart_add():
    product_id = request.form.get("product_id", type=int)
    raw_qty = (request.form.get("quantity") if "quantity" in request.form else "1") or ""
    text = raw_qty.strip()
    quantity = int(text) if text.isascii() and text.isdigit() else 0
    if quantity < 1:
        flash("请输入有效的购买数量（至少为 1）。", "error")
    else:
        try:
            add_to_cart(current_user, product_id, quantity)
            flash("已加入购物车。", "success")
        except ServiceError as exc:
            flash(str(exc), "error")
    nxt = safe_next_url(request.form.get("next") or "", url_for("shop.cart"))
    return redirect(nxt)


@shop_bp.route("/cart/update", methods=["POST"])
@customer_required
def cart_update():
    product_id = request.form.get("product_id", type=int)
    quantity = request.form.get("quantity", type=int)
    try:
        update_cart_item(current_user, product_id, quantity if quantity is not None else 0)
        flash("购物车已更新。", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(url_for("shop.cart"))


@shop_bp.route("/checkout", methods=["GET", "POST"])
@customer_required
def checkout():
    summary = cart_summary(current_user)
    if not summary["items"] and not summary.get("sku_items"):
        flash("购物车是空的。", "warning")
        return redirect(url_for("shop.cart"))
    form = CheckoutForm()
    if request.method == "GET":
        form.recipient_name.data = current_user.name
        form.recipient_phone.data = current_user.phone
        form.recipient_address.data = current_user.address
    if form.validate_on_submit():
        try:
            order = place_order(
                current_user,
                form.recipient_name.data,
                form.recipient_phone.data,
                form.recipient_address.data,
                form.notes.data or "",
                coupon_code=(request.form.get("coupon_code") or "") if is_enabled("coupons") else "",
            )
            if not current_user.address:
                current_user.address = form.recipient_address.data.strip()
            if not current_user.phone:
                current_user.phone = form.recipient_phone.data.strip()
            db.session.commit()
            flash("订单已提交，请完成支付。", "success")
            return redirect(url_for("shop.pay_order", order_id=order.id))
        except ServiceError as exc:
            flash(str(exc), "error")
    return render_template("shop/checkout.html", form=form, **summary)


@shop_bp.route("/orders")
@customer_required
def orders():
    page = request.args.get("page", 1, type=int)
    status = (request.args.get("status") or "").strip()
    query = Order.query.filter_by(user_id=current_user.id)
    if status:
        query = query.filter_by(status=status)
    query = query.order_by(Order.created_at.desc())
    pagination = paginate_query(query, page, per_page=10)
    return render_template("shop/orders.html", orders=pagination["items"], pagination=pagination, status=status)


@shop_bp.route("/orders/<int:order_id>")
@customer_required
def order_detail(order_id: int):
    order = db.session.get(Order, order_id)
    if not order or order.user_id != current_user.id:
        abort(404)
    return render_template("shop/order_detail.html", order=order)


@shop_bp.route("/orders/<int:order_id>/cancel", methods=["POST"])
@customer_required
def order_cancel(order_id: int):
    order = db.session.get(Order, order_id)
    if not order or order.user_id != current_user.id:
        abort(404)
    try:
        customer_cancel_order(order, current_user, request.form.get("reason") or "")
        flash("订单已取消，库存已回退。", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(url_for("shop.order_detail", order_id=order.id))


@shop_bp.route("/profile", methods=["GET", "POST"])
@customer_required
def profile():
    form = ProfileForm(obj=current_user)
    password_form = PasswordForm()
    if form.submit.data and form.validate_on_submit():
        current_user.name = form.name.data.strip()
        current_user.phone = (form.phone.data or "").strip()
        current_user.company = (form.company.data or "").strip()
        current_user.address = (form.address.data or "").strip()
        db.session.commit()
        flash("资料已保存。", "success")
        return redirect(url_for("shop.profile"))
    return render_template("shop/profile.html", form=form, password_form=password_form)


@shop_bp.route("/profile/password", methods=["POST"])
@customer_required
def profile_password():
    form = ProfileForm(obj=current_user)
    password_form = PasswordForm()
    if password_form.validate_on_submit():
        error = apply_password_change(current_user, password_form)
        if error:
            flash(error, "error")
        else:
            flash("密码已更新，其他设备上的登录已退出。", "success")
            return redirect(url_for("shop.profile"))
    return render_template("shop/profile.html", form=form, password_form=password_form)


@shop_bp.route("/account/password", methods=["GET", "POST"])
@login_required
def force_password():
    if current_user.is_admin:
        return redirect(url_for("admin.force_password"))
    form = PasswordForm()
    if form.validate_on_submit():
        error = apply_password_change(current_user, form)
        if error:
            flash(error, "error")
        else:
            flash("密码已更新。", "success")
            return redirect(url_for("shop.index"))
    return render_template("auth/force_password.html", form=form, portal="shop")


@shop_bp.route("/orders/<int:order_id>/pay", methods=["GET", "POST"])
@customer_required
def pay_order(order_id: int):
    order = db.session.get(Order, order_id)
    if not order or order.user_id != current_user.id:
        abort(404)
    if order.status == "cancelled":
        flash("已取消订单无法支付。", "warning")
        return redirect(url_for("shop.order_detail", order_id=order.id))
    if order.payment_status == "paid":
        flash("该订单已支付。", "success")
        return redirect(url_for("shop.order_detail", order_id=order.id))
    providers = list_providers()
    if request.method == "POST":
        code = (request.form.get("provider") or "").strip()
        if not code:
            from app.site_settings import enabled_payment_methods

            enabled = enabled_payment_methods()
            code = enabled[0] if enabled else "usdt"
        try:
            payment = create_payment_for_order(order, code)
            target = (
                url_for("shop.pay_card", token=payment.checkout_token)
                if payment.method == "visa"
                else url_for("shop.pay_crypto", token=payment.checkout_token)
            )
            return redirect(target)
        except (ServiceError, RuntimeError, NotImplementedError, ValueError) as exc:
            flash(str(exc), "error")
    return render_template(
        "shop/pay.html",
        order=order,
        providers=providers,
        usdt_warning=USDT_NETWORK_WARNING,
    )


@shop_bp.route("/pay/crypto/<token>", methods=["GET", "POST"])
@customer_required
def pay_crypto(token: str):
    payment = Payment.query.filter_by(checkout_token=token).first()
    if not payment or payment.order.user_id != current_user.id:
        abort(404)
    expire_if_needed(payment)
    order = payment.order
    if request.method == "POST":
        if not sandbox_self_confirm_allowed():
            abort(403)
        try:
            confirm_sandbox_payment(payment, succeed=True)
            flash("链上支付已确认。", "success")
            return redirect(url_for("shop.order_detail", order_id=order.id))
        except ServiceError as exc:
            flash(str(exc), "error")
    return render_template(
        "shop/pay_crypto.html",
        payment=payment,
        order=order,
        usdt_warning=USDT_NETWORK_WARNING,
        self_confirm=sandbox_self_confirm_allowed(),
        sandbox_mode=sandbox_mode_active(),
    )


@shop_bp.route("/pay/crypto/<token>/qr.png")
@customer_required
def pay_crypto_qr(token: str):
    payment = Payment.query.filter_by(checkout_token=token).first()
    if not payment or payment.order.user_id != current_user.id or not payment.pay_address:
        abort(404)
    return Response(address_qr_png(payment.pay_address), mimetype="image/png")


@shop_bp.route("/pay/card/<token>", methods=["GET", "POST"])
@customer_required
def pay_card(token: str):
    payment = Payment.query.filter_by(checkout_token=token).first()
    if not payment or payment.order.user_id != current_user.id:
        abort(404)
    order = payment.order
    if request.method == "POST":
        if not sandbox_self_confirm_allowed():
            abort(403)
        extra = {
            "card_number": request.form.get("card_number") or "",
            "exp": request.form.get("exp") or "",
            "cvc": request.form.get("cvc") or "",
            "holder": request.form.get("holder") or "",
        }
        try:
            confirm_sandbox_payment(payment, succeed=True, extra=extra)
            flash("银行卡支付成功。", "success")
            return redirect(url_for("shop.order_detail", order_id=order.id))
        except ServiceError as exc:
            flash(str(exc), "error")
        finally:
            extra.clear()
    return render_template(
        "shop/pay_card.html",
        payment=payment,
        order=order,
        self_confirm=sandbox_self_confirm_allowed(),
        sandbox_mode=sandbox_mode_active(),
    )


@shop_bp.route("/pay/webhook/<provider>", methods=["POST"])
def pay_webhook(provider: str):
    payload = request.get_json(silent=True) or {}
    try:
        apply_webhook(provider, dict(request.headers), payload)
        return {"ok": True}
    except ServiceError as exc:
        return {"ok": False, "message": str(exc)}, 400


@shop_bp.route("/invoices/titles", methods=["GET", "POST"])
@customer_required
def invoice_titles():
    form = InvoiceTitleForm()
    if form.validate_on_submit():
        try:
            save_invoice_title(
                current_user,
                {
                    "title_type": form.title_type.data,
                    "title": form.title.data,
                    "tax_id": form.tax_id.data,
                    "address": form.address.data,
                    "phone": form.phone.data,
                    "bank_name": form.bank_name.data,
                    "bank_account": form.bank_account.data,
                    "is_default": form.is_default.data,
                },
            )
            flash("发票抬头已保存。", "success")
            return redirect(url_for("shop.invoice_titles"))
        except ServiceError as exc:
            flash(str(exc), "error")
    titles = (
        InvoiceTitle.query.filter_by(user_id=current_user.id)
        .order_by(InvoiceTitle.is_default.desc(), InvoiceTitle.id.desc())
        .all()
    )
    return render_template("shop/invoice_titles.html", form=form, titles=titles)


@shop_bp.route("/invoices/titles/<int:title_id>/delete", methods=["POST"])
@customer_required
def invoice_title_delete(title_id: int):
    title = db.session.get(InvoiceTitle, title_id)
    if not title or title.user_id != current_user.id:
        abort(404)
    db.session.delete(title)
    db.session.commit()
    flash("抬头已删除。", "success")
    return redirect(url_for("shop.invoice_titles"))


@shop_bp.route("/orders/<int:order_id>/invoice", methods=["GET", "POST"])
@customer_required
def request_order_invoice(order_id: int):
    order = db.session.get(Order, order_id)
    if not order or order.user_id != current_user.id:
        abort(404)
    titles = InvoiceTitle.query.filter_by(user_id=current_user.id).order_by(InvoiceTitle.is_default.desc()).all()
    form = InvoiceRequestForm()
    form.title_id.choices = [(t.id, f"{t.type_label} · {t.title}") for t in titles]
    if form.validate_on_submit():
        title = db.session.get(InvoiceTitle, form.title_id.data)
        try:
            request_invoice(current_user, order, title)
            flash("开票申请已提交，等待企业审核。", "success")
            return redirect(url_for("shop.order_detail", order_id=order.id))
        except ServiceError as exc:
            flash(str(exc), "error")
    return render_template("shop/invoice_request.html", order=order, form=form, titles=titles)


@shop_bp.route("/invoices")
@customer_required
def invoices():
    items = Invoice.query.filter_by(user_id=current_user.id).order_by(Invoice.requested_at.desc()).all()
    return render_template("shop/invoices.html", invoices=items)


@shop_bp.route("/invoices/<int:invoice_id>/download")
@customer_required
def invoice_download(invoice_id: int):
    invoice = db.session.get(Invoice, invoice_id)
    if not invoice or invoice.user_id != current_user.id:
        abort(404)
    if invoice.status != "issued" or not invoice.pdf_filename:
        abort(404)
    filename = invoice.pdf_filename
    if filename != f"{invoice.invoice_no}.pdf" or "/" in filename or "\\" in filename:
        abort(404)
    return send_from_directory(invoice_dir(), filename, as_attachment=True, download_name=filename)
