"""企业后台：概览、商品、订单、客户、库存、支付、发票。"""
from __future__ import annotations

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for
from flask_login import login_required
from flask_login import current_user, login_user, logout_user
from sqlalchemy import or_

from app.billing import issue_invoice, refund_payment, reject_invoice
from app.constants import (
    ADMIN_TRANSITIONS,
    INV_PENDING,
    ORDER_STATUS_LABELS,
    PAYMENT_STATUS_LABELS,
    ROLE_ADMIN,
    ROLE_CUSTOMER,
    PAY_PAID,
    ROLE_SUPERADMIN,
    STATUS_CANCELLED,
    STOCK_REASON_ADJUST,
)
from app.export import export_orders_csv, export_orders_xlsx
from app.extensions import db
from app.forms import (
    CategoryForm,
    InvoiceReviewForm,
    LoginForm,
    PasswordForm,
    OrderStatusForm,
    ProductForm,
    RefundForm,
    StaffForm,
    StockAdjustForm,
)
from app.account import apply_password_change
from app.auth_flow import begin_login, complete_login, guard_login, invalidate_sessions_on_logout, verify_pending_totp
from app.crypto import dummy_verify_password
from app.helpers import admin_required, paginate_query, save_product_image, slugify, superadmin_required
from app.models import AuditLog
from app.security import audit, register_failure
from app.invoice_pdf import invoice_dir
from app.models import Category, Invoice, Order, Payment, Product, StockMovement, User, utcnow
from app.site_settings import get_settings
from app.services import ServiceError, adjust_stock, change_order_status, dashboard_stats, record_stock

admin_bp = Blueprint("admin", __name__)


def _flash_form_errors(form) -> None:
    """表单校验失败时把每个字段的错误提示出来，避免保存失败却没有任何提示。"""
    for field in form:
        if field.type in ("CSRFTokenField", "SubmitField", "HiddenField"):
            continue
        for err in field.errors:
            flash(f"{field.label.text}：{err}" if field.label and field.label.text else str(err), "error")


@admin_bp.route("/account/password", methods=["GET", "POST"])
@login_required
def force_password():
    if not current_user.is_admin:
        return redirect(url_for("shop.force_password"))
    form = PasswordForm()
    if form.validate_on_submit():
        error = apply_password_change(current_user, form)
        if error:
            flash(error, "error")
        else:
            flash("密码已更新。", "success")
            return redirect(url_for("admin.dashboard"))
    return render_template("auth/force_password.html", form=form, portal="admin")


@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated and current_user.is_admin:
        return redirect(url_for("admin.dashboard"))
    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        locked = guard_login(email, "admin")
        if locked:
            flash(locked, "error")
            return render_template("admin/login.html", form=form)
        user = User.query.filter_by(email=email).first()
        if user is None:
            dummy_verify_password(form.password.data)
        if not user or not user.check_password(form.password.data) or not user.is_admin:
            register_failure(email, "admin")
            audit("login_failed", "管理员登录失败", target=email)
            db.session.commit()
            flash("管理员账号或密码不正确。", "error")
        elif not user.is_active:
            flash("该管理员账号已停用。", "error")
        else:
            flash("已进入企业管理后台。", "success")
            return begin_login(user, form.password.data, form.remember.data, "admin", request.args.get("next") or request.form.get("next") or "")
    return render_template("admin/login.html", form=form)


@admin_bp.route("/2fa", methods=["GET", "POST"])
def two_factor():
    if request.method == "POST":
        result, error = verify_pending_totp(request.form.get("code") or "")
        if error:
            flash(error, "error")
        else:
            user, remember, portal, next_url = result
            return complete_login(user, "", remember, portal, next_url)
    return render_template("admin/two_factor.html")


@admin_bp.route("/logout", methods=["POST"])
@admin_required
def logout():
    invalidate_sessions_on_logout()
    logout_user()
    flash("已退出后台。", "success")
    return redirect(url_for("admin.login"))


@admin_bp.route("/")
@admin_required
def dashboard():
    stats = dashboard_stats()
    recent = Order.query.order_by(Order.created_at.desc()).limit(8).all()
    low_stock = (
        Product.query.filter(Product.is_on_shelf.is_(True), Product.stock <= Product.low_stock_threshold)
        .order_by(Product.stock.asc())
        .limit(6)
        .all()
    )
    pending_invoices = Invoice.query.filter_by(status=INV_PENDING).count()
    unpaid_orders = Order.query.filter_by(payment_status="unpaid").filter(Order.status != STATUS_CANCELLED).count()
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        recent=recent,
        low_stock=low_stock,
        pending_invoices=pending_invoices,
        unpaid_orders=unpaid_orders,
    )


@admin_bp.route("/products")
@admin_required
def products():
    q = (request.args.get("q") or "").strip()
    shelf = request.args.get("shelf") or ""
    page = request.args.get("page", 1, type=int)
    query = Product.query.join(Category).filter(Product.deleted_at.is_(None))
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Product.name.ilike(like), Product.sku.ilike(like)))
    if shelf == "on":
        query = query.filter(Product.is_on_shelf.is_(True))
    elif shelf == "off":
        query = query.filter(Product.is_on_shelf.is_(False))
    query = query.order_by(Product.updated_at.desc())
    pagination = paginate_query(query, page, per_page=12)
    return render_template("admin/products.html", products=pagination["items"], pagination=pagination, q=q, shelf=shelf)


def _product_form(product=None) -> ProductForm:
    form = ProductForm(obj=product)
    form.category_id.choices = [(c.id, c.name) for c in Category.query.order_by(Category.sort_order, Category.id).all()]
    return form


@admin_bp.route("/products/new", methods=["GET", "POST"])
@admin_required
def product_new():
    form = _product_form()
    if form.validate_on_submit():
        if Product.query.filter_by(sku=form.sku.data.strip()).first():
            flash("SKU 已存在。", "error")
        else:
            try:
                image = save_product_image(form.image.data) or ""
            except ValueError as exc:
                flash(str(exc), "error")
                return render_template("admin/product_form.html", form=form, product=None)
            product = Product(
                name=form.name.data.strip(),
                slug=slugify(form.name.data) + "-" + form.sku.data.strip().lower(),
                sku=form.sku.data.strip(),
                category_id=form.category_id.data,
                price=form.price.data,
                stock=form.stock.data,
                unit=form.unit.data.strip() or "件",
                low_stock_threshold=form.low_stock_threshold.data,
                description=form.description.data or "",
                image_filename=image,
                is_on_shelf=form.is_on_shelf.data,
            )
            db.session.add(product)
            db.session.commit()
            flash("商品已创建。", "success")
            return redirect(url_for("admin.products"))
    elif request.method == "POST":
        _flash_form_errors(form)
    return render_template("admin/product_form.html", form=form, product=None)


@admin_bp.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
@admin_required
def product_edit(product_id: int):
    product = db.session.get(Product, product_id)
    if not product:
        abort(404)
    form = _product_form(product)
    if request.method == "GET":
        form.category_id.data = product.category_id
        form.is_on_shelf.data = product.is_on_shelf
    if form.validate_on_submit():
        clash = Product.query.filter(Product.sku == form.sku.data.strip(), Product.id != product.id).first()
        if clash:
            flash("SKU 已存在。", "error")
        else:
            try:
                image = save_product_image(form.image.data)
            except ValueError as exc:
                flash(str(exc), "error")
                return render_template("admin/product_form.html", form=form, product=product)
            product.name = form.name.data.strip()
            product.sku = form.sku.data.strip()
            product.category_id = form.category_id.data
            product.price = form.price.data
            stock_delta = int(form.stock.data) - int(product.stock)
            if stock_delta != 0:
                record_stock(
                    product,
                    stock_delta,
                    STOCK_REASON_ADJUST,
                    operator_id=current_user.id,
                    note="商品编辑页修改库存",
                )
            product.unit = form.unit.data.strip() or "件"
            product.low_stock_threshold = form.low_stock_threshold.data
            product.description = form.description.data or ""
            product.is_on_shelf = form.is_on_shelf.data
            if image:
                product.image_filename = image
            db.session.commit()
            flash("商品已更新。", "success")
            return redirect(url_for("admin.products"))
    elif request.method == "POST":
        _flash_form_errors(form)
    return render_template("admin/product_form.html", form=form, product=product)


@admin_bp.route("/products/<int:product_id>/toggle", methods=["POST"])
@admin_required
def product_toggle(product_id: int):
    product = db.session.get(Product, product_id)
    if not product:
        abort(404)
    product.is_on_shelf = not product.is_on_shelf
    db.session.commit()
    flash("已上架。" if product.is_on_shelf else "已下架。", "success")
    return redirect(url_for("admin.products"))


@admin_bp.route("/categories", methods=["GET", "POST"])
@admin_required
def categories():
    form = CategoryForm()
    if form.validate_on_submit():
        name = form.name.data.strip()
        slug = slugify(form.slug.data or name)
        if Category.query.filter(or_(Category.name == name, Category.slug == slug)).first():
            flash("分类名称或标识已存在。", "error")
        else:
            db.session.add(
                Category(
                    name=name,
                    slug=slug,
                    description=form.description.data or "",
                    sort_order=form.sort_order.data or 0,
                    is_active=form.is_active.data,
                )
            )
            db.session.commit()
            flash("分类已创建。", "success")
            return redirect(url_for("admin.categories"))
    elif request.method == "POST":
        _flash_form_errors(form)
    items = Category.query.filter(Category.deleted_at.is_(None)).order_by(Category.sort_order, Category.id).all()
    return render_template("admin/categories.html", form=form, categories=items)


@admin_bp.route("/categories/<int:category_id>/edit", methods=["GET", "POST"])
@admin_required
def category_edit(category_id: int):
    category = db.session.get(Category, category_id)
    if not category:
        abort(404)
    form = CategoryForm(obj=category)
    if form.validate_on_submit():
        name = form.name.data.strip()
        slug = slugify(form.slug.data or name)
        clash = Category.query.filter(or_(Category.name == name, Category.slug == slug), Category.id != category.id).first()
        if clash:
            flash("分类名称或标识已存在。", "error")
        else:
            category.name = name
            category.slug = slug
            category.description = form.description.data or ""
            category.sort_order = form.sort_order.data or 0
            category.is_active = form.is_active.data
            db.session.commit()
            flash("分类已更新。", "success")
            return redirect(url_for("admin.categories"))
    elif request.method == "POST":
        _flash_form_errors(form)
    return render_template("admin/category_form.html", form=form, category=category)


@admin_bp.route("/categories/<int:category_id>/delete", methods=["POST"])
@admin_required
def category_delete(category_id: int):
    category = db.session.get(Category, category_id)
    if not category:
        abort(404)
    live_products = category.products.filter(Product.deleted_at.is_(None)).count()
    if live_products:
        flash("该分类下仍有商品，无法删除。", "error")
    else:
        from app.features import is_enabled
        from app.recycle import soft_delete_category

        if is_enabled("recycle_bin"):
            soft_delete_category(category)
            flash("分类已移入回收站。", "success")
        else:
            db.session.delete(category)
            db.session.commit()
            flash("分类已删除。", "success")
    return redirect(url_for("admin.categories"))


def _order_query():
    q = (request.args.get("q") or "").strip()
    status = (request.args.get("status") or "").strip()
    pay = (request.args.get("pay") or "").strip()
    query = Order.query.join(User)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Order.order_no.ilike(like), User.name.ilike(like), User.email.ilike(like), Order.recipient_phone.ilike(like)))
    if status:
        query = query.filter(Order.status == status)
    if pay:
        query = query.filter(Order.payment_status == pay)
    return query.order_by(Order.created_at.desc()), q, status, pay


@admin_bp.route("/orders")
@admin_required
def orders():
    page = request.args.get("page", 1, type=int)
    query, q, status, pay = _order_query()
    pagination = paginate_query(query, page, per_page=15)
    return render_template(
        "admin/orders.html",
        orders=pagination["items"],
        pagination=pagination,
        q=q,
        status=status,
        pay=pay,
        status_labels=ORDER_STATUS_LABELS,
        pay_labels=PAYMENT_STATUS_LABELS,
    )


@admin_bp.route("/orders/<int:order_id>", methods=["GET", "POST"])
@admin_required
def order_detail(order_id: int):
    order = db.session.get(Order, order_id)
    if not order:
        abort(404)
    form = OrderStatusForm()
    allowed = set(ADMIN_TRANSITIONS.get(order.status, set()))
    if order.payment_status == PAY_PAID:
        allowed.discard(STATUS_CANCELLED)
    form.status.choices = [(s, ORDER_STATUS_LABELS[s]) for s in allowed]
    refund_form = RefundForm()
    if request.method == "POST" and request.form.get("status"):
        try:
            change_order_status(order, request.form.get("status"), current_user, request.form.get("cancel_reason") or "")
            audit("order_status", f"订单状态改为 {request.form.get('status')}", actor=current_user, target=order.order_no)
            db.session.commit()
            flash("订单状态已更新。", "success")
            return redirect(url_for("admin.order_detail", order_id=order.id))
        except ServiceError as exc:
            flash(str(exc), "error")
    return render_template(
        "admin/order_detail.html",
        order=order,
        form=form,
        refund_form=refund_form,
        allowed=allowed,
    )


@admin_bp.route("/orders/<int:order_id>/refund", methods=["POST"])
@admin_required
def order_refund(order_id: int):
    order = db.session.get(Order, order_id)
    if not order:
        abort(404)
    form = RefundForm()
    if form.validate_on_submit():
        try:
            from app.approvals import enqueue, needs_refund_approval

            if needs_refund_approval(order.total_amount):
                enqueue(
                    "refund_large",
                    current_user,
                    order.order_no,
                    {"order_id": order.id, "reason": form.reason.data},
                )
                flash("大额退款已提交四眼审批，需另一位管理员批准后才会执行。", "warning")
            else:
                refund_payment(order, current_user, form.reason.data)
                audit("refund", "管理员退款", actor=current_user, target=order.order_no)
                db.session.commit()
                flash("退款已完成。", "success")
        except (ServiceError, NotImplementedError, ValueError) as exc:
            flash(str(exc), "error")
    else:
        flash("请填写退款原因。", "error")
    return redirect(url_for("admin.order_detail", order_id=order.id))


@admin_bp.route("/orders/export.<fmt>")
@admin_required
def orders_export(fmt: str):
    query, *_ = _order_query()
    orders = query.all()
    if fmt == "csv":
        return export_orders_csv(orders)
    if fmt in {"xlsx", "excel"}:
        return export_orders_xlsx(orders)
    abort(404)


@admin_bp.route("/payments")
@admin_required
def payments():
    page = request.args.get("page", 1, type=int)
    status = (request.args.get("status") or "").strip()
    query = Payment.query.join(Order)
    if status:
        query = query.filter(Payment.status == status)
    query = query.order_by(Payment.created_at.desc())
    pagination = paginate_query(query, page, per_page=15)
    return render_template(
        "admin/payments.html",
        payments=pagination["items"],
        pagination=pagination,
        status=status,
        pay_labels=PAYMENT_STATUS_LABELS,
    )


@admin_bp.route("/customers")
@admin_required
def customers():
    q = (request.args.get("q") or "").strip()
    page = request.args.get("page", 1, type=int)
    query = User.query.filter_by(role=ROLE_CUSTOMER)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(User.name.ilike(like), User.email.ilike(like), User.company.ilike(like), User.phone.ilike(like)))
    query = query.order_by(User.created_at.desc())
    pagination = paginate_query(query, page, per_page=15)
    return render_template("admin/customers.html", customers=pagination["items"], pagination=pagination, q=q)


@admin_bp.route("/customers/<int:user_id>")
@admin_required
def customer_detail(user_id: int):
    user = db.session.get(User, user_id)
    if not user or user.role != ROLE_CUSTOMER:
        abort(404)
    orders = user.orders.order_by(Order.created_at.desc()).limit(20).all()
    return render_template("admin/customer_detail.html", customer=user, orders=orders)


@admin_bp.route("/customers/<int:user_id>/toggle", methods=["POST"])
@admin_required
def customer_toggle(user_id: int):
    user = db.session.get(User, user_id)
    if not user or user.role != ROLE_CUSTOMER:
        abort(404)
    user.is_active = not user.is_active
    if not user.is_active:
        user.bump_session_version()
    audit("customer_toggle", "启用客户账号" if user.is_active else "停用客户账号并注销会话", actor=current_user, target=user.email)
    db.session.commit()
    flash("客户状态已更新。", "success")
    return redirect(url_for("admin.customer_detail", user_id=user.id))


@admin_bp.route("/inventory")
@admin_required
def inventory():
    q = (request.args.get("q") or "").strip()
    low = request.args.get("low") == "1"
    query = Product.query
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Product.name.ilike(like), Product.sku.ilike(like)))
    if low:
        query = query.filter(Product.stock <= Product.low_stock_threshold)
    products = query.order_by(Product.stock.asc()).all()
    movements = StockMovement.query.order_by(StockMovement.created_at.desc()).limit(20).all()
    return render_template("admin/inventory.html", products=products, movements=movements, q=q, low=low, form=StockAdjustForm())


@admin_bp.route("/inventory/<int:product_id>/adjust", methods=["POST"])
@admin_required
def inventory_adjust(product_id: int):
    product = db.session.get(Product, product_id)
    if not product:
        abort(404)
    form = StockAdjustForm()
    # mode=set：把库存直接改成输入的数量；mode=delta（默认，兼容旧页面）：在现有库存上增减。
    mode = "set" if request.form.get("mode") == "set" else "delta"
    if form.validate_on_submit():
        value = int(form.delta.data)
        before = int(product.stock)
        if mode == "set" and value < 0:
            flash("库存数量不能小于 0。", "error")
        elif mode == "set" and value == before:
            flash(f"「{product.name}」库存已经是 {before} {product.unit}，没有变化。", "warning")
        else:
            delta = value - before if mode == "set" else value
            try:
                adjust_stock(product, delta, current_user, form.note.data or "")
                if mode == "set":
                    flash(f"「{product.name}」库存已设为 {product.stock} {product.unit}（原 {before}）。", "success")
                else:
                    flash(
                        f"「{product.name}」库存已{'增加' if delta > 0 else '减少'} {abs(delta)}，"
                        f"由 {before} 变为 {product.stock} {product.unit}。",
                        "success",
                    )
            except ServiceError as exc:
                flash(str(exc), "error")
    else:
        errors = [e for f in form if f.type != "CSRFTokenField" for e in f.errors]
        flash("调整数量无效：" + "；".join(errors) if errors else "请输入有效的调整数量。", "error")
    return redirect(url_for("admin.inventory"))


@admin_bp.route("/invoices")
@admin_required
def invoices():
    status = (request.args.get("status") or "").strip()
    query = Invoice.query
    if status:
        query = query.filter_by(status=status)
    items = query.order_by(Invoice.requested_at.desc()).all()
    return render_template("admin/invoices.html", invoices=items, status=status)


@admin_bp.route("/invoices/<int:invoice_id>", methods=["GET", "POST"])
@admin_required
def invoice_detail(invoice_id: int):
    invoice = db.session.get(Invoice, invoice_id)
    if not invoice:
        abort(404)
    form = InvoiceReviewForm()
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "issue":
                issue_invoice(invoice, current_user)
                audit("invoice_issue", "开具发票", actor=current_user, target=invoice.invoice_no)
                db.session.commit()
                flash("发票已开具。", "success")
            elif action == "reject":
                reason = form.reject_reason.data or request.form.get("reject_reason") or ""
                reject_invoice(invoice, current_user, reason)
                audit("invoice_reject", f"驳回发票：{reason}", actor=current_user, target=invoice.invoice_no)
                db.session.commit()
                flash("发票申请已驳回。", "success")
            return redirect(url_for("admin.invoice_detail", invoice_id=invoice.id))
        except ServiceError as exc:
            flash(str(exc), "error")
    return render_template("admin/invoice_detail.html", invoice=invoice, form=form)


@admin_bp.route("/invoices/<int:invoice_id>/download")
@admin_required
def invoice_download(invoice_id: int):
    invoice = db.session.get(Invoice, invoice_id)
    if not invoice or invoice.status != "issued" or not invoice.pdf_filename:
        abort(404)
    filename = invoice.pdf_filename
    if filename != f"{invoice.invoice_no}.pdf" or "/" in filename or "\\" in filename:
        abort(404)
    return send_from_directory(invoice_dir(), filename, as_attachment=True, download_name=filename)


@admin_bp.route("/staff", methods=["GET", "POST"])
@superadmin_required
def staff():
    form = StaffForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if User.query.filter_by(email=email).first():
            flash("该邮箱已存在。", "error")
        else:
            user = User(email=email, name=form.name.data.strip(), role=form.role.data)
            user.set_password(form.password.data)
            user.must_change_password = True
            db.session.add(user)
            audit("staff_create", f"创建管理员账号（{user.role_label}）", actor=current_user, target=user.email)
            db.session.commit()
            flash("管理员账号已创建。", "success")
            return redirect(url_for("admin.staff"))
    elif request.method == "POST":
        _flash_form_errors(form)
    admins = User.query.filter(User.role.in_([ROLE_ADMIN, ROLE_SUPERADMIN])).order_by(User.id).all()
    return render_template("admin/staff.html", form=form, admins=admins)


@admin_bp.route("/staff/<int:user_id>/toggle", methods=["POST"])
@superadmin_required
def staff_toggle(user_id: int):
    user = db.session.get(User, user_id)
    if not user or not user.is_admin:
        abort(404)
    if user.id == current_user.id:
        flash("不能停用当前正在使用的管理员账号。", "error")
        return redirect(url_for("admin.staff"))
    user.is_active = not user.is_active
    if not user.is_active:
        user.bump_session_version()
    audit("staff_toggle", "启用管理员账号" if user.is_active else "停用管理员账号并注销会话", actor=current_user, target=user.email)
    db.session.commit()
    flash("已启用该管理员账号。" if user.is_active else "已停用该管理员账号。", "success")
    return redirect(url_for("admin.staff"))


@admin_bp.route("/audit")
@admin_required
def audit_logs():
    logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(200).all()
    return render_template("admin/audit.html", logs=logs)


@admin_bp.route("/security", methods=["GET", "POST"])
@admin_required
def security():
    import io
    import pyotp
    from app.payments.qr import address_qr_png
    from flask import Response

    if request.method == "POST":
        action = request.form.get("action")
        if action == "start":
            if not current_user.totp_enabled:
                secret = pyotp.random_base32()
                current_user.totp_secret = secret
                current_user.totp_enabled = False
                db.session.commit()
                flash("请使用验证器扫描二维码并输入验证码以启用。", "success")
        elif action == "enable":
            code = (request.form.get("code") or "").strip()
            from app.auth_flow import consume_totp

            if current_user.totp_secret and not current_user.totp_enabled and consume_totp(current_user, code):
                current_user.totp_enabled = True
                audit("totp_enable", "启用二次验证", actor=current_user, target=current_user.email)
                db.session.commit()
                flash("二次验证已启用。", "success")
            else:
                flash("验证码不正确。", "error")
        elif action == "disable" and current_app.config.get("REQUIRE_ADMIN_2FA"):
            flash("系统要求管理员启用二次验证，不能关闭。", "error")
        elif action == "disable":
            if current_user.check_password(request.form.get("password") or ""):
                current_user.totp_enabled = False
                current_user.totp_secret = None
                audit("totp_disable", "关闭二次验证", actor=current_user, target=current_user.email)
                db.session.commit()
                flash("二次验证已关闭。", "success")
            else:
                flash("密码不正确。", "error")
        if action == "enable" and current_user.totp_enabled:
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("admin.security"))
    required = bool(current_app.config.get("REQUIRE_ADMIN_2FA"))
    if required and not current_user.totp_enabled and not current_user.totp_secret:
        current_user.totp_secret = pyotp.random_base32()
        db.session.commit()
    uri = ""
    if current_user.totp_secret and not current_user.totp_enabled:
        uri = pyotp.TOTP(current_user.totp_secret).provisioning_uri(name=current_user.email, issuer_name=get_settings()["site_name"])
    return render_template(
        "admin/security.html",
        provisioning_uri=uri,
        setup_required=required and not current_user.totp_enabled,
        require_2fa=required,
    )


@admin_bp.route("/security/qr.png")
@admin_required
def security_qr():
    import pyotp
    from flask import Response, abort
    from app.payments.qr import address_qr_png

    if not current_user.totp_secret or current_user.totp_enabled:
        abort(404)
    uri = pyotp.TOTP(current_user.totp_secret).provisioning_uri(name=current_user.email, issuer_name=get_settings()["site_name"])
    return Response(address_qr_png(uri), mimetype="image/png")


from app.site_routes import register_admin_settings  # noqa: E402

register_admin_settings(admin_bp)
