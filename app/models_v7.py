"""V7 Phase 1 数据模型：插件、接口、安全扩展与高频业务。"""
from __future__ import annotations

from app.extensions import db
from app.models import EncryptedText, utcnow


class PluginState(db.Model):
    __tablename__ = "plugin_states"

    name = db.Column(db.String(80), primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    version = db.Column(db.String(40), default="")
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class FeatureFlag(db.Model):
    __tablename__ = "feature_flags"

    key = db.Column(db.String(64), primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class CustomFieldDef(db.Model):
    __tablename__ = "custom_field_defs"

    id = db.Column(db.Integer, primary_key=True)
    entity = db.Column(db.String(20), nullable=False, index=True)  # product / order / customer
    name = db.Column(db.String(80), nullable=False)
    slug = db.Column(db.String(80), nullable=False)
    field_type = db.Column(db.String(20), nullable=False, default="text")
    options = db.Column(db.Text, default="")  # JSON list for select
    required = db.Column(db.Boolean, nullable=False, default=False)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (db.UniqueConstraint("entity", "slug", name="uq_custom_field_entity_slug"),)


class CustomFieldValue(db.Model):
    __tablename__ = "custom_field_values"

    id = db.Column(db.Integer, primary_key=True)
    field_id = db.Column(db.Integer, db.ForeignKey("custom_field_defs.id"), nullable=False, index=True)
    entity = db.Column(db.String(20), nullable=False, index=True)
    entity_id = db.Column(db.Integer, nullable=False, index=True)
    value = db.Column(db.Text, default="")

    field = db.relationship("CustomFieldDef")
    __table_args__ = (db.UniqueConstraint("field_id", "entity_id", name="uq_custom_field_value"),)


class ApiKey(db.Model):
    __tablename__ = "api_keys"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    prefix = db.Column(db.String(16), nullable=False, index=True)
    key_hash = db.Column(db.String(64), nullable=False, unique=True)
    scopes = db.Column(db.Text, nullable=False, default="")
    signing_secret = db.Column(EncryptedText, default="")
    require_signature = db.Column(db.Boolean, nullable=False, default=False)
    expires_at = db.Column(db.DateTime(timezone=True))
    revoked_at = db.Column(db.DateTime(timezone=True))
    last_used_at = db.Column(db.DateTime(timezone=True))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class IdempotencyRecord(db.Model):
    __tablename__ = "idempotency_records"

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(128), nullable=False)
    actor = db.Column(db.String(80), nullable=False, default="")
    request_hash = db.Column(db.String(64), nullable=False)
    status_code = db.Column(db.Integer, nullable=False, default=200)
    response_body = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    __table_args__ = (db.UniqueConstraint("key", "actor", name="uq_idempotency_key_actor"),)


class RequestNonce(db.Model):
    __tablename__ = "request_nonces"

    id = db.Column(db.Integer, primary_key=True)
    nonce = db.Column(db.String(80), unique=True, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class OutboundWebhook(db.Model):
    __tablename__ = "outbound_webhooks"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    url = db.Column(db.String(500), nullable=False)
    secret = db.Column(EncryptedText, default="")
    events = db.Column(db.Text, nullable=False, default="")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class WebhookDelivery(db.Model):
    __tablename__ = "webhook_deliveries"

    id = db.Column(db.Integer, primary_key=True)
    webhook_id = db.Column(db.Integer, db.ForeignKey("outbound_webhooks.id"), nullable=False, index=True)
    event = db.Column(db.String(80), nullable=False, index=True)
    payload = db.Column(db.Text, default="")
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    last_error = db.Column(db.String(500), default="")
    next_retry_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    delivered_at = db.Column(db.DateTime(timezone=True))

    webhook = db.relationship("OutboundWebhook")


class Role(db.Model):
    __tablename__ = "roles"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    slug = db.Column(db.String(80), unique=True, nullable=False)
    description = db.Column(db.String(255), default="")
    is_system = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class RolePermission(db.Model):
    __tablename__ = "role_permissions"

    id = db.Column(db.Integer, primary_key=True)
    role_id = db.Column(db.Integer, db.ForeignKey("roles.id"), nullable=False, index=True)
    permission = db.Column(db.String(80), nullable=False)

    __table_args__ = (db.UniqueConstraint("role_id", "permission", name="uq_role_permission"),)


class UserRole(db.Model):
    __tablename__ = "user_roles"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    role_id = db.Column(db.Integer, db.ForeignKey("roles.id"), nullable=False, index=True)

    __table_args__ = (db.UniqueConstraint("user_id", "role_id", name="uq_user_role"),)


class AbacRule(db.Model):
    __tablename__ = "abac_rules"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    permission = db.Column(db.String(80), nullable=False, index=True)
    max_amount = db.Column(db.Numeric(12, 2))
    ip_allowlist = db.Column(db.Text, default="")
    department = db.Column(db.String(80), default="")
    hour_start = db.Column(db.Integer)
    hour_end = db.Column(db.Integer)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class ApprovalRequest(db.Model):
    __tablename__ = "approval_requests"

    id = db.Column(db.Integer, primary_key=True)
    action = db.Column(db.String(60), nullable=False, index=True)
    target = db.Column(db.String(120), default="")
    payload = db.Column(db.Text, default="")
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    requester_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    review_note = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    reviewed_at = db.Column(db.DateTime(timezone=True))

    requester = db.relationship("User", foreign_keys=[requester_id])
    reviewer = db.relationship("User", foreign_keys=[reviewer_id])


class UserSession(db.Model):
    __tablename__ = "user_sessions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    session_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_agent = db.Column(db.String(255), default="")
    ip = db.Column(db.String(64), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    last_seen_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    revoked_at = db.Column(db.DateTime(timezone=True))

    user = db.relationship("User")


class IpRule(db.Model):
    __tablename__ = "ip_rules"

    id = db.Column(db.Integer, primary_key=True)
    cidr = db.Column(db.String(64), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default="block")  # block / admin_allow
    note = db.Column(db.String(120), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class RiskEvent(db.Model):
    __tablename__ = "risk_events"

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(40), nullable=False, index=True)
    detail = db.Column(db.String(500), default="")
    ip = db.Column(db.String(64), default="")
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class ProductSku(db.Model):
    __tablename__ = "product_skus"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    sku = db.Column(db.String(40), unique=True, nullable=False, index=True)
    attributes = db.Column(db.Text, default="{}")
    price = db.Column(db.Numeric(10, 2), nullable=False)
    stock = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    product = db.relationship("Product")


class PriceTier(db.Model):
    __tablename__ = "price_tiers"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    sku_id = db.Column(db.Integer, db.ForeignKey("product_skus.id"))
    min_qty = db.Column(db.Integer, nullable=False, default=1)
    unit_price = db.Column(db.Numeric(10, 2), nullable=False)


class CartSkuItem(db.Model):
    __tablename__ = "cart_sku_items"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    sku_id = db.Column(db.Integer, db.ForeignKey("product_skus.id"), nullable=False, index=True)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    sku = db.relationship("ProductSku")
    __table_args__ = (db.UniqueConstraint("user_id", "sku_id", name="uq_cart_user_sku"),)


class Coupon(db.Model):
    __tablename__ = "coupons"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), unique=True, nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False, default="fixed")  # fixed / percent
    amount = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    min_spend = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    starts_at = db.Column(db.DateTime(timezone=True))
    ends_at = db.Column(db.DateTime(timezone=True))
    max_uses = db.Column(db.Integer, nullable=False, default=0)  # 0 = unlimited
    per_user_limit = db.Column(db.Integer, nullable=False, default=1)
    used_count = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class CouponRedemption(db.Model):
    __tablename__ = "coupon_redemptions"

    id = db.Column(db.Integer, primary_key=True)
    coupon_id = db.Column(db.Integer, db.ForeignKey("coupons.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class ShippingAddress(db.Model):
    __tablename__ = "shipping_addresses"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    recipient_name = db.Column(db.String(80), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    address = db.Column(db.String(255), nullable=False)
    is_default = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class Favorite(db.Model):
    __tablename__ = "favorites"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    product = db.relationship("Product")
    __table_args__ = (db.UniqueConstraint("user_id", "product_id", name="uq_favorite_user_product"),)


class FrequentList(db.Model):
    __tablename__ = "frequent_lists"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class FrequentListItem(db.Model):
    __tablename__ = "frequent_list_items"

    id = db.Column(db.Integer, primary_key=True)
    list_id = db.Column(db.Integer, db.ForeignKey("frequent_lists.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    sku_id = db.Column(db.Integer, db.ForeignKey("product_skus.id"))
    quantity = db.Column(db.Integer, nullable=False, default=1)

    product = db.relationship("Product")
    sku = db.relationship("ProductSku")


class SupportTicket(db.Model):
    __tablename__ = "support_tickets"

    id = db.Column(db.Integer, primary_key=True)
    ticket_no = db.Column(db.String(32), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"))
    subject = db.Column(db.String(120), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="open", index=True)
    assignee_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    user = db.relationship("User", foreign_keys=[user_id])
    assignee = db.relationship("User", foreign_keys=[assignee_id])
    order = db.relationship("Order")
    messages = db.relationship("TicketMessage", back_populates="ticket", cascade="all, delete-orphan")


class TicketMessage(db.Model):
    __tablename__ = "ticket_messages"

    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("support_tickets.id"), nullable=False, index=True)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    ticket = db.relationship("SupportTicket", back_populates="messages")
    author = db.relationship("User")


class CustomerTier(db.Model):
    __tablename__ = "customer_tiers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    discount_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0)
    min_spend = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class TierPrice(db.Model):
    __tablename__ = "tier_prices"

    id = db.Column(db.Integer, primary_key=True)
    tier_id = db.Column(db.Integer, db.ForeignKey("customer_tiers.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    unit_price = db.Column(db.Numeric(10, 2), nullable=False)

    __table_args__ = (db.UniqueConstraint("tier_id", "product_id", name="uq_tier_product_price"),)


class InAppNotice(db.Model):
    __tablename__ = "in_app_notices"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)
    title = db.Column(db.String(120), nullable=False)
    body = db.Column(db.String(500), default="")
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
