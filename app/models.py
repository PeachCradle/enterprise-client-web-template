"""数据模型。"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from flask_login import UserMixin
from sqlalchemy import UniqueConstraint, func
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.types import Text, TypeDecorator

from app.crypto import decrypt_text, encrypt_text, hash_password, needs_rehash, verify_password

from app.constants import (
    ADMIN_ROLES,
    PAY_UNPAID,
    PAYMENT_STATUS_LABELS,
    ROLE_CUSTOMER,
    ROLE_LABELS,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_PENDING,
)
from app.extensions import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EncryptedText(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt_text(value)

    def process_result_value(self, value, dialect):
        return decrypt_text(value)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    totp_secret = db.Column(EncryptedText, default="")
    totp_enabled = db.Column(db.Boolean, nullable=False, default=False)
    session_version = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    must_change_password = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    name = db.Column(db.String(80), nullable=False)
    phone = db.Column(db.String(20), default="")
    company = db.Column(db.String(120), default="")
    address = db.Column(db.String(255), default="")
    role = db.Column(db.String(20), nullable=False, default=ROLE_CUSTOMER, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    department = db.Column(db.String(80), default="")
    tier_id = db.Column(db.Integer)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    last_login_at = db.Column(db.DateTime(timezone=True))

    cart_items = db.relationship("CartItem", back_populates="user", cascade="all, delete-orphan")
    orders = db.relationship("Order", back_populates="user", lazy="dynamic")
    invoice_titles = db.relationship("InvoiceTitle", back_populates="user", cascade="all, delete-orphan")

    def set_password(self, password: str) -> None:
        self.password_hash = hash_password(password)

    def check_password(self, password: str) -> bool:
        return verify_password(self.password_hash, password)

    def upgrade_password_hash(self, password: str) -> None:
        if needs_rehash(self.password_hash):
            self.set_password(password)

    @property
    def is_admin(self) -> bool:
        return self.role in ADMIN_ROLES

    @property
    def is_superadmin(self) -> bool:
        return self.role == "superadmin"

    @property
    def is_customer(self) -> bool:
        return self.role == ROLE_CUSTOMER

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role)

    @property
    def cart_quantity(self) -> int:
        total = (
            db.session.query(func.coalesce(func.sum(CartItem.quantity), 0))
            .filter(CartItem.user_id == self.id)
            .scalar()
        )
        return int(total or 0)

    def get_id(self) -> str:
        # 带上会话版本：修改密码后版本号递增，旧会话与“记住我”Cookie 立即失效
        return f"{self.id}:{int(self.session_version or 1)}"

    def bump_session_version(self) -> None:
        self.session_version = int(self.session_version or 1) + 1


class UsedTotpCode(db.Model):
    """已使用过的二次验证码（按用户与 TOTP 时间片记录），防止验证码在有效期内被重放。"""

    __tablename__ = "used_totp_codes"
    __table_args__ = (UniqueConstraint("user_id", "counter", name="uq_used_totp_user_counter"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    counter = db.Column(db.BigInteger, nullable=False)
    used_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class Category(db.Model):
    __tablename__ = "categories"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    slug = db.Column(db.String(80), unique=True, nullable=False, index=True)
    description = db.Column(db.String(255), default="")
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    products = db.relationship("Product", back_populates="category", lazy="dynamic")


class Product(db.Model):
    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    slug = db.Column(db.String(140), unique=True, nullable=False, index=True)
    sku = db.Column(db.String(40), unique=True, nullable=False, index=True)
    description = db.Column(db.Text, default="")
    price = db.Column(db.Numeric(10, 2), nullable=False)
    stock = db.Column(db.Integer, nullable=False, default=0)
    unit = db.Column(db.String(10), nullable=False, default="件")
    image_filename = db.Column(db.String(255), default="")
    is_on_shelf = db.Column(db.Boolean, nullable=False, default=True, index=True)
    low_stock_threshold = db.Column(db.Integer, nullable=False, default=8)
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    category = db.relationship("Category", back_populates="products")

    @property
    def is_low_stock(self) -> bool:
        return self.stock <= self.low_stock_threshold

    @property
    def image_url(self) -> str:
        if self.image_filename:
            if self.image_filename.startswith("uploads/"):
                return f"/static/{self.image_filename}"
            return f"/static/img/{self.image_filename}"
        return "/static/img/placeholder.svg"

    def to_cart_price(self) -> Decimal:
        return Decimal(self.price)


class CartItem(db.Model):
    __tablename__ = "cart_items"
    __table_args__ = (UniqueConstraint("user_id", "product_id", name="uq_cart_user_product"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    sku_id = db.Column(db.Integer, default=0)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    user = db.relationship("User", back_populates="cart_items")
    product = db.relationship("Product")

    @property
    def subtotal(self) -> Decimal:
        return Decimal(self.product.price) * self.quantity


class Order(db.Model):
    __tablename__ = "orders"

    id = db.Column(db.Integer, primary_key=True)
    order_no = db.Column(db.String(32), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default=STATUS_PENDING, index=True)
    recipient_name = db.Column(db.String(80), nullable=False)
    recipient_phone = db.Column(db.String(20), nullable=False)
    recipient_address = db.Column(db.String(255), nullable=False)
    notes = db.Column(db.String(500), default="")
    coupon_code = db.Column(db.String(40), default="")
    discount_amount = db.Column(db.Numeric(12, 2), default=0)
    tier_discount = db.Column(db.Numeric(12, 2), default=0)
    total_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    payment_status = db.Column(db.String(20), nullable=False, default=PAY_UNPAID, index=True)
    payment_provider = db.Column(db.String(20), default="")
    cancel_reason = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    confirmed_at = db.Column(db.DateTime(timezone=True))
    shipped_at = db.Column(db.DateTime(timezone=True))
    completed_at = db.Column(db.DateTime(timezone=True))
    cancelled_at = db.Column(db.DateTime(timezone=True))

    user = db.relationship("User", back_populates="orders")
    items = db.relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    payments = db.relationship("Payment", back_populates="order", cascade="all, delete-orphan")
    invoices = db.relationship("Invoice", back_populates="order", cascade="all, delete-orphan")

    @property
    def status_label(self) -> str:
        from app.constants import ORDER_STATUS_LABELS

        return ORDER_STATUS_LABELS.get(self.status, self.status)

    @property
    def payment_status_label(self) -> str:
        return PAYMENT_STATUS_LABELS.get(self.payment_status, self.payment_status)

    @property
    def latest_payment(self):
        if not self.payments:
            return None
        return sorted(self.payments, key=lambda p: p.id, reverse=True)[0]

    @property
    def latest_invoice(self):
        if not self.invoices:
            return None
        return sorted(self.invoices, key=lambda p: p.id, reverse=True)[0]

    @property
    def item_count(self) -> int:
        return sum(item.quantity for item in self.items)

    @property
    def is_terminal(self) -> bool:
        return self.status in {STATUS_COMPLETED, STATUS_CANCELLED}


class OrderItem(db.Model):
    __tablename__ = "order_items"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=True)
    product_name = db.Column(db.String(120), nullable=False)
    sku = db.Column(db.String(40), nullable=False)
    sku_id = db.Column(db.Integer)
    variant_label = db.Column(db.String(120), default="")
    unit_price = db.Column(db.Numeric(10, 2), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    subtotal = db.Column(db.Numeric(12, 2), nullable=False)

    order = db.relationship("Order", back_populates="items")
    product = db.relationship("Product")


class StockMovement(db.Model):
    __tablename__ = "stock_movements"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    delta = db.Column(db.Integer, nullable=False)
    stock_after = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(20), nullable=False)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"))
    operator_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    note = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    product = db.relationship("Product")
    order = db.relationship("Order")
    operator = db.relationship("User")


class Payment(db.Model):
    __tablename__ = "payments"

    id = db.Column(db.Integer, primary_key=True)
    payment_no = db.Column(db.String(40), unique=True, nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False, index=True)
    provider = db.Column(db.String(20), nullable=False, default="usdt")
    method = db.Column(db.String(20), nullable=False, default="usdt")
    network = db.Column(db.String(20), default="")
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    crypto_amount = db.Column(db.Numeric(18, 8))
    exchange_rate = db.Column(db.Numeric(18, 8))
    pay_address = db.Column(db.String(128), default="")
    status = db.Column(db.String(20), nullable=False, default=PAY_UNPAID, index=True)
    provider_trade_no = db.Column(db.String(80), default="")
    tx_hash = db.Column(db.String(128), default="")
    charge_id = db.Column(db.String(80), default="")
    card_brand = db.Column(db.String(20), default="")
    card_last4 = db.Column(db.String(4), default="")
    checkout_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    raw_payload = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at = db.Column(db.DateTime(timezone=True))
    paid_at = db.Column(db.DateTime(timezone=True))
    refunded_at = db.Column(db.DateTime(timezone=True))
    refund_reason = db.Column(db.String(255), default="")

    order = db.relationship("Order", back_populates="payments")

    @property
    def status_label(self) -> str:
        return PAYMENT_STATUS_LABELS.get(self.status, self.status)

    @property
    def expires_at_iso(self) -> str:
        if not self.expires_at:
            return ""
        dt = self.expires_at
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")

    @property
    def provider_label(self) -> str:
        from app.constants import PROVIDER_LABELS

        return PROVIDER_LABELS.get(self.method or self.provider, self.provider)

    @property
    def network_label(self) -> str:
        from app.constants import NETWORK_LABELS

        return NETWORK_LABELS.get(self.network, self.network or "—")

    @property
    def reference_id(self) -> str:
        return self.tx_hash or self.charge_id or self.provider_trade_no or "—"


class InvoiceTitle(db.Model):
    __tablename__ = "invoice_titles"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    title_type = db.Column(db.String(20), nullable=False, default="company")
    title = db.Column(db.String(120), nullable=False)
    tax_id = db.Column(EncryptedText, default="")
    address = db.Column(db.String(200), default="")
    phone = db.Column(db.String(20), default="")
    bank_name = db.Column(db.String(80), default="")
    bank_account = db.Column(EncryptedText, default="")
    is_default = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    user = db.relationship("User", back_populates="invoice_titles")

    @property
    def type_label(self) -> str:
        from app.constants import INVOICE_TITLE_LABELS

        return INVOICE_TITLE_LABELS.get(self.title_type, self.title_type)


class Invoice(db.Model):
    __tablename__ = "invoices"

    id = db.Column(db.Integer, primary_key=True)
    invoice_no = db.Column(db.String(40), unique=True, nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    title_type = db.Column(db.String(20), nullable=False)
    title = db.Column(db.String(120), nullable=False)
    tax_id = db.Column(EncryptedText, default="")
    address = db.Column(db.String(200), default="")
    phone = db.Column(db.String(20), default="")
    bank_name = db.Column(db.String(80), default="")
    bank_account = db.Column(EncryptedText, default="")
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    reject_reason = db.Column(db.String(255), default="")
    pdf_filename = db.Column(db.String(255), default="")
    requested_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    reviewed_at = db.Column(db.DateTime(timezone=True))
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    order = db.relationship("Order", back_populates="invoices")
    user = db.relationship("User", foreign_keys=[user_id])
    reviewer = db.relationship("User", foreign_keys=[reviewer_id])

    @property
    def status_label(self) -> str:
        from app.constants import INVOICE_STATUS_LABELS

        return INVOICE_STATUS_LABELS.get(self.status, self.status)

    @property
    def type_label(self) -> str:
        from app.constants import INVOICE_TITLE_LABELS

        return INVOICE_TITLE_LABELS.get(self.title_type, self.title_type)


class LoginThrottle(db.Model):
    __tablename__ = "login_throttles"

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(220), unique=True, nullable=False, index=True)
    failures = db.Column(db.Integer, nullable=False, default=0)
    window_started_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    locked_until = db.Column(db.DateTime(timezone=True))


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    actor_email = db.Column(db.String(120), default="")
    action = db.Column(db.String(60), nullable=False, index=True)
    target = db.Column(db.String(120), default="")
    detail = db.Column(db.String(500), default="")
    ip = db.Column(db.String(64), default="")
    prev_hash = db.Column(db.String(64), default="")
    entry_hash = db.Column(db.String(64), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    actor = db.relationship("User")


class WebhookEvent(db.Model):
    __tablename__ = "webhook_events"

    id = db.Column(db.Integer, primary_key=True)
    event_key = db.Column(db.String(180), unique=True, nullable=False, index=True)
    payment_id = db.Column(db.Integer, db.ForeignKey("payments.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class SiteSetting(db.Model):
    """可在后台修改的站点设置（键值对）。"""

    __tablename__ = "site_settings"

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text().with_variant(MEDIUMTEXT(), "mysql"), nullable=False, default="")
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


from app import models_v7 as models_v7  # noqa: E402,F401  注册 V7 模型到 metadata
