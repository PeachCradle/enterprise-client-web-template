"""V7 Phase 1：平台扩展、开放 API、安全增强与高频业务。"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from decimal import Decimal

import pytest

from app.api.auth import hash_key, issue_key
from app.approvals import approve, enqueue
from app.audit_chain import verify_chain
from app.commerce import add_sku_to_cart, parse_bulk_csv, preview_coupon
from app.custom_fields import FieldError, save_values, validate_value
from app.extensions import db
from app.features import is_enabled, set_flag
from app.hooks import hooks
from app.models import AuditLog, Category, Order, Product, User
from app.models_v7 import (
    AbacRule,
    ApiKey,
    ApprovalRequest,
    Coupon,
    CustomFieldDef,
    CustomerTier,
    ProductSku,
    SupportTicket,
)
from app.plugins import discover, scaffold_plugin
from app.rbac import has_permission
from app.services import add_to_cart, place_order
from app.webhooks_out import WebhookError, validate_webhook_url
from tests.conftest import login
from tests.test_v6_template import sign_in


def test_default_brand_is_control_panel(app):
    from app.site_settings import get_settings

    assert get_settings()["site_name"] == "采购程序控制板"
    html = app.test_client().get("/").get_data(as_text=True)
    assert "采购程序控制板" in html
    assert "澄序采购" not in html


def test_email_notifications_stay_off(app):
    assert is_enabled("email_notifications") is False
    set_flag("email_notifications", True)
    assert is_enabled("email_notifications") is False


def test_plugin_discovery_and_hooks(app):
    names = {item["name"] for item in discover(app)}
    assert "hello_banner" in names
    assert "order_watch" in names
    seen = []

    def capture(order=None, **_kwargs):
        seen.append(order.order_no)

    hooks.on("after_order_create", capture)
    user = User.query.filter_by(email="li@chengxu.com").one()
    product = Product.query.filter_by(sku="NOTE-1").one()
    add_to_cart(user, product.id, 1)
    order = place_order(user, "李明", "13912345678", "上海市徐汇区漕溪北路 88 号")
    assert order.order_no in seen


def test_plugin_scaffold(tmp_path):
    path = scaffold_plugin("demo_ext", dest_root=str(tmp_path))
    assert (tmp_path / "demo_ext" / "__init__.py").is_file()
    assert "after_order_create" in (tmp_path / "demo_ext" / "__init__.py").read_text(encoding="utf-8")
    assert path.endswith("demo_ext")


def test_cli_commands(app):
    runner = app.test_cli_runner()
    listed = runner.invoke(args=["v7", "plugin", "list"])
    assert listed.exit_code == 0
    assert "hello_banner" in listed.output
    spec = runner.invoke(args=["v7", "export-openapi"])
    assert spec.exit_code == 0
    payload = json.loads(spec.output)
    assert payload["openapi"].startswith("3.1")
    check = runner.invoke(args=["v7", "security-check"])
    assert check.exit_code == 0, check.output


def test_custom_fields_validation(app):
    field = CustomFieldDef(entity="product", name="材质", slug="material", field_type="select", options="纸,塑料", required=True)
    db.session.add(field)
    db.session.commit()
    with pytest.raises(FieldError):
        validate_value(field, "")
    with pytest.raises(FieldError):
        validate_value(field, "金属")
    assert validate_value(field, "纸") == "纸"
    product = Product.query.filter_by(sku="NOTE-1").one()
    save_values("product", product.id, {"material": "纸"})
    db.session.commit()


def test_api_key_scopes_and_health(client, app):
    assert client.get("/api/v1/health").get_json()["ok"] is True
    spec = client.get("/api/v1/openapi.json").get_json()
    assert spec["openapi"] == "3.1.0"
    denied = client.get("/api/v1/products")
    assert denied.status_code == 401
    row, raw, _signing = issue_key("reader", ["products:read"], expires_days=7)
    ok = client.get("/api/v1/products", headers={"X-API-Key": raw})
    assert ok.status_code == 200
    assert ok.get_json()["data"]
    sparse = client.get("/api/v1/products?fields=id,sku", headers={"X-API-Key": raw})
    assert set(sparse.get_json()["data"][0]) <= {"id", "sku"}
    forbidden = client.get("/api/v1/orders", headers={"X-API-Key": raw})
    assert forbidden.status_code == 403
    stored = db.session.get(ApiKey, row.id)
    assert stored.key_hash == hash_key(raw)
    assert raw not in stored.key_hash


def test_api_idempotency_and_order_write(client, app):
    _row, raw, _signing = issue_key("writer", ["orders:write", "products:read", "orders:read"])
    user = User.query.filter_by(email="li@chengxu.com").one()
    product = Product.query.filter_by(sku="NOTE-1").one()
    headers = {"X-API-Key": raw, "Idempotency-Key": "order-1", "Content-Type": "application/json"}
    body = {
        "user_id": user.id,
        "recipient_name": "李明",
        "recipient_phone": "13912345678",
        "recipient_address": "上海市徐汇区漕溪北路 88 号",
        "items": [{"product_id": product.id, "quantity": 1}],
    }
    first = client.post("/api/v1/orders", data=json.dumps(body), headers=headers)
    assert first.status_code == 201, first.get_data(as_text=True)
    second = client.post("/api/v1/orders", data=json.dumps(body), headers=headers)
    assert second.status_code == 201
    assert first.get_json()["data"]["order_no"] == second.get_json()["data"]["order_no"]
    assert Order.query.count() == 1


def test_hmac_signature_and_replay(client, app):
    row, raw, signing = issue_key("signed", ["products:read"], require_signature=True)
    path = "/api/v1/products"
    timestamp = str(int(time.time()))
    nonce = "nonce-1"
    canonical = f"{timestamp}.{nonce}.GET.{path}.".encode()
    signature = hmac.new(signing.encode(), canonical, hashlib.sha256).hexdigest()
    headers = {
        "X-API-Key": raw,
        "X-Timestamp": timestamp,
        "X-Nonce": nonce,
        "X-Signature": signature,
    }
    assert client.get(path, headers=headers).status_code == 200
    replay = client.get(path, headers=headers)
    assert replay.status_code == 401
    bad = dict(headers)
    bad["X-Nonce"] = "nonce-2"
    bad["X-Signature"] = "00" * 32
    assert client.get(path, headers=bad).status_code == 401


def test_webhook_ssrf_blocks_private_targets():
    for url in (
        "http://127.0.0.1/hook",
        "http://localhost/hook",
        "http://192.168.1.10/hook",
        "http://10.0.0.8/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/hook",
        "file:///etc/passwd",
    ):
        with pytest.raises(WebhookError):
            validate_webhook_url(url)


def test_audit_chain_detects_tamper(app):
    from app.security import audit

    audit("unit_test", "first")
    audit("unit_test", "second")
    db.session.commit()
    assert verify_chain()["ok"] is True
    row = AuditLog.query.order_by(AuditLog.id.desc()).first()
    row.detail = "tampered"
    db.session.commit()
    result = verify_chain()
    assert result["ok"] is False


def test_four_eyes_rejects_self_approval(app):
    admin = User.query.filter_by(email="admin@chengxu.com").one()
    ops = User.query.filter_by(email="ops@chengxu.com").one()
    row = enqueue("refund_large", admin, "ORDER-1", {"order_id": 1, "reason": "test"})
    with pytest.raises(ValueError, match="申请人"):
        approve(row.id, admin)
    # 另一位管理员可以审批；没有真实订单时执行阶段会跳过退款
    approve(row.id, ops, "同意")
    assert db.session.get(ApprovalRequest, row.id).status == "approved"


def test_rbac_custom_role_cannot_bypass(app):
    from app.models_v7 import Role, RolePermission, UserRole

    ops = User.query.filter_by(email="ops@chengxu.com").one()
    role = Role(name="只读", slug="reader-only")
    db.session.add(role)
    db.session.flush()
    db.session.add(RolePermission(role_id=role.id, permission="orders.read"))
    db.session.add(UserRole(user_id=ops.id, role_id=role.id))
    db.session.commit()
    assert has_permission(ops, "orders.read") is True
    assert has_permission(ops, "orders.refund") is False


def test_abac_max_amount(app):
    admin = User.query.filter_by(email="admin@chengxu.com").one()
    db.session.add(AbacRule(name="限额", permission="orders.refund", max_amount=Decimal("10.00"), is_active=True))
    db.session.commit()
    assert has_permission(admin, "orders.refund", amount=Decimal("9.00")) is True
    assert has_permission(admin, "orders.refund", amount=Decimal("11.00")) is False


def test_coupon_sku_bulk_and_ticket_flow(client, app):
    product = Product.query.filter_by(sku="NOTE-1").one()
    sku = ProductSku(product_id=product.id, sku="NOTE-1-RED", attributes='{"颜色":"红"}', price=20, stock=4)
    db.session.add(sku)
    db.session.add(Coupon(code="SAVE5", kind="fixed", amount=5, min_spend=10, per_user_limit=1, is_active=True))
    db.session.commit()
    user = User.query.filter_by(email="li@chengxu.com").one()
    preview = preview_coupon(user, "SAVE5", Decimal("18.00"))
    assert preview["discount"] == Decimal("5.00")
    parsed = parse_bulk_csv("sku,qty\nNOTE-1,1\nMISSING,1")
    assert parsed["errors"]
    parsed_ok = parse_bulk_csv("NOTE-1,1")
    assert parsed_ok["rows"][0]["qty"] == 1

    login(client, "li@chengxu.com", "User123!")
    client.post("/cart/sku", data={"sku_id": sku.id, "quantity": 1}, follow_redirects=True)
    resp = client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
            "coupon_code": "SAVE5",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    order = Order.query.order_by(Order.id.desc()).first()
    assert order is not None
    assert order.coupon_code == "SAVE5"
    assert order.discount_amount == Decimal("5.00")

    ticket_page = client.post(
        "/tickets",
        data={"subject": "包装破损", "body": "外箱压坏了", "order_id": order.id},
        follow_redirects=True,
    )
    assert ticket_page.status_code == 200
    assert SupportTicket.query.count() == 1


def test_recycle_bin_soft_delete(client, app):
    sign_in(client)
    product = Product.query.filter_by(sku="NOTE-1").one()
    resp = client.post(f"/admin/products/{product.id}/delete", follow_redirects=True)
    assert resp.status_code == 200
    product = db.session.get(Product, product.id)
    assert product.deleted_at is not None
    home = client.get("/").get_data(as_text=True)
    assert "会议记录本" not in home
    client.post(f"/admin/recycle/product/{product.id}/restore", follow_redirects=True)
    product = db.session.get(Product, product.id)
    assert product.deleted_at is None


def test_admin_platform_pages_render(client):
    sign_in(client)
    for path in (
        "/admin/platform",
        "/admin/api-keys",
        "/admin/api-docs",
        "/admin/webhooks",
        "/admin/approvals",
        "/admin/rbac",
        "/admin/security-center",
        "/admin/coupons",
        "/admin/recycle",
        "/admin/custom-fields",
        "/admin/tiers",
        "/admin/tickets",
        "/admin/analytics",
        "/admin/audit",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, path


def test_customer_v7_pages_render(client):
    login(client, "li@chengxu.com", "User123!")
    for path in ("/favorites", "/addresses", "/bulk-order", "/tickets", "/sessions", "/search.json?q=会议"):
        resp = client.get(path)
        assert resp.status_code == 200, path


def test_theme_css_and_command_palette_assets(client):
    css = client.get("/theme.css")
    assert css.status_code == 200
    assert "--accent:" in css.get_data(as_text=True)
    home = client.get("/").get_data(as_text=True)
    assert "data-cmdk" in home
    assert "/theme.css" in home


def test_tier_pricing_does_not_change_default_checkout(app):
    user = User.query.filter_by(email="li@chengxu.com").one()
    product = Product.query.filter_by(sku="NOTE-1").one()
    add_to_cart(user, product.id, 2)
    order = place_order(user, "李明", "13912345678", "上海市徐汇区漕溪北路 88 号")
    assert order.total_amount == Decimal("36.00")


def test_session_tracking_on_login(client, app):
    from app.models_v7 import UserSession

    login(client, "li@chengxu.com", "User123!")
    assert UserSession.query.count() >= 1
    page = client.get("/sessions")
    assert page.status_code == 200

def test_refund_threshold_uses_config_unless_database_overrides(app):
    from app.approvals import needs_refund_approval, refund_threshold
    from app.models import SiteSetting

    app.config.pop("FOUR_EYES_REFUND_THRESHOLD", None)
    assert refund_threshold() == Decimal("5000")

    app.config["FOUR_EYES_REFUND_THRESHOLD"] = "1200"
    assert refund_threshold() == Decimal("1200")
    assert needs_refund_approval(Decimal("1199.99")) is False
    assert needs_refund_approval(Decimal("1200")) is True

    app.config["FOUR_EYES_REFUND_THRESHOLD"] = 0
    assert refund_threshold() == Decimal("0")

    app.config["FOUR_EYES_REFUND_THRESHOLD"] = ""
    assert refund_threshold() == Decimal("5000")

    row = db.session.get(SiteSetting, "four_eyes_refund_threshold")
    if row is None:
        row = SiteSetting(key="four_eyes_refund_threshold", value="800")
        db.session.add(row)
    else:
        row.value = "800"
    db.session.commit()
    app.config["FOUR_EYES_REFUND_THRESHOLD"] = "1200"
    assert refund_threshold() == Decimal("800")
    assert needs_refund_approval(Decimal("800")) is True

    db.session.delete(row)
    db.session.commit()
    for invalid in ("abc", "-1", "NaN", "Infinity"):
        app.config["FOUR_EYES_REFUND_THRESHOLD"] = invalid
        with pytest.raises(ValueError, match="FOUR_EYES_REFUND_THRESHOLD"):
            refund_threshold()


def test_refund_threshold_reads_environment(app, monkeypatch):
    import runpy

    from app import config
    from app.approvals import refund_threshold

    monkeypatch.setenv("FOUR_EYES_REFUND_THRESHOLD", "2345")
    loaded = runpy.run_path(config.__file__)
    app.config["FOUR_EYES_REFUND_THRESHOLD"] = loaded["Config"].FOUR_EYES_REFUND_THRESHOLD
    assert refund_threshold() == Decimal("2345")
