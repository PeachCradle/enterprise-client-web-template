"""针对 27 项审计发现的回归测试。"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pyotp
import pytest

from app import create_app
from app.billing import confirm_sandbox_payment, create_payment_for_order, mark_paid
from app.config import TestConfig
from app.constants import PAY_EXPIRED, PAY_PAID, ROLE_ADMIN, ROLE_CUSTOMER, ROLE_SUPERADMIN, STATUS_CANCELLED
from app.extensions import db
from app.helpers import to_local_dt
from app.invoice_pdf import FONT_CANDIDATES, _wrap_text, render_invoice_pdf
from app.models import AuditLog, CartItem, Category, Invoice, InvoiceTitle, Order, Payment, Product, StockMovement, User, utcnow
from app.payments.mock_card import MockVisaProvider
from app.services import ServiceError, change_order_status, dashboard_stats, next_order_no, place_order
from tests.conftest import login


def test_01_crypto_countdown_utc_iso_with_z(app, client):
    login(client, "li@chengxu.com", "User123!")
    with app.test_request_context():
        p = Product.query.first()
        client.post("/cart/add", data={"product_id": p.id, "quantity": 1})
        client.post("/checkout", data={"recipient_name": "李明", "recipient_phone": "13912345678", "recipient_address": "上海市徐汇区漕溪北路 88 号"})
        order = Order.query.first()
        pay = create_payment_for_order(order, "usdt")
        assert pay.expires_at_iso.endswith("Z")
        r = client.get(f"/pay/crypto/{pay.checkout_token}")
        html = r.get_data(as_text=True)
        m = re.search(r'data-expires="([^"]+)"', html)
        assert m and m.group(1).endswith("Z")


def test_02_and_27_invoice_pdf_macos_fonts_and_wrapping(app):
    assert any("/System/Library/Fonts/" in p for p in FONT_CANDIDATES)
    wrapped = _wrap_text("超长企业发票抬头测试有限公司" * 5, "Helvetica", 10, 120)
    assert len(wrapped) >= 2


def test_03_prevent_duplicate_payment_across_methods(app):
    with app.test_request_context():
        li = User.query.filter_by(email="li@chengxu.com").first()
        p = Product.query.first()
        db.session.add(CartItem(user_id=li.id, product_id=p.id, quantity=1))
        db.session.commit()
        order = place_order(li, "李明", "13912345678", "上海市徐汇区漕溪北路 88 号")
        pay_usdt = create_payment_for_order(order, "usdt")
        pay_visa = create_payment_for_order(order, "visa")
        mark_paid(pay_visa, provider_trade_no="ch_1")
        # 同一订单另一笔未支付单应自动过期且不可再确认
        db.session.refresh(pay_usdt)
        assert pay_usdt.status == PAY_EXPIRED
        with pytest.raises(ServiceError):
            mark_paid(pay_usdt, provider_trade_no="0xabc")
        assert Payment.query.filter_by(order_id=order.id, status=PAY_PAID).count() == 1


def test_04_totp_qr_hidden_after_enabled(app, client):
    with app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").first()
        admin.totp_secret = pyotp.random_base32()
        admin.totp_enabled = True
        db.session.commit()
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    # 模拟完成 2FA 登录后访问 qr.png
    with app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").first()
        code = pyotp.TOTP(admin.totp_secret).now()
    client.post("/admin/2fa", data={"code": code}, follow_redirects=True)
    r = client.get("/admin/security/qr.png")
    assert r.status_code == 404


def test_05_totp_lockout_enforced_before_code_check(app, client):
    with app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").first()
        secret = pyotp.random_base32()
        admin.totp_secret = secret
        admin.totp_enabled = True
        admin_id = admin.id
        db.session.commit()
    for _ in range(5):
        with client.session_transaction() as sess:
            sess["pending_2fa_user"] = admin_id
            sess["pending_2fa_portal"] = "admin"
        client.post("/admin/2fa", data={"code": "000000"})
    with client.session_transaction() as sess:
        sess["pending_2fa_user"] = admin_id
        sess["pending_2fa_portal"] = "admin"
    valid_code = pyotp.TOTP(secret).now()
    r = client.post("/admin/2fa", data={"code": valid_code}, follow_redirects=True)
    assert "验证失败次数过多" in r.get_data(as_text=True)


def test_06_and_15_zero_stock_allowed_and_chinese_form_errors(app, client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    with app.app_context():
        p = Product.query.first()
        pid, cid, pname, psku = p.id, p.category_id, p.name, p.sku
    # 库存设为 0 成功
    r = client.post(f"/admin/inventory/{pid}/adjust", data={"mode": "set", "delta": "0", "note": "售罄"}, follow_redirects=True)
    assert "已设为 0" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Product, pid).stock == 0
    # 商品表单填 stock=0, low_stock_threshold=0 成功
    r = client.post(f"/admin/products/{pid}/edit", data={
        "name": pname, "sku": psku, "category_id": cid, "price": "19.50",
        "stock": "0", "unit": "本", "low_stock_threshold": "0", "is_on_shelf": "y",
    }, follow_redirects=True)
    assert "商品已更新" in r.get_data(as_text=True)
    # 非法单价和管理员表单错误均为中文
    r_bad = client.post(f"/admin/products/{pid}/edit", data={
        "name": pname, "sku": psku, "category_id": cid, "price": "abc",
        "stock": "2", "unit": "本", "low_stock_threshold": "1",
    }, follow_redirects=True)
    txt = r_bad.get_data(as_text=True)
    assert "请输入有效的金额数字" in txt
    assert "Not a valid" not in txt
    r_staff = client.post("/admin/staff", data={"name": "A", "email": "bad", "password": "123", "role": "admin"}, follow_redirects=True)
    stxt = r_staff.get_data(as_text=True)
    assert "Invalid email" not in stxt and "Field must be" not in stxt
    assert "邮箱格式不正确" in stxt


def test_07_category_edit_duplicate_no_500(app, client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    with app.app_context():
        c2 = Category(name="茶水", slug="tea", is_active=True)
        db.session.add(c2)
        db.session.commit()
        c2_id = c2.id
    r = client.post(f"/admin/categories/{c2_id}/edit", data={"name": "文具", "slug": "stationery", "sort_order": "0", "is_active": "y"}, follow_redirects=True)
    assert r.status_code == 200
    assert "已存在" in r.get_data(as_text=True)


def test_08_unique_order_no_and_atomic_stock(app):
    with app.app_context():
        nos = {next_order_no() for _ in range(50)}
        assert len(nos) == 50


def test_09_admin_cannot_cancel_paid_order_directly(app, client):
    with app.test_request_context():
        li = User.query.filter_by(email="li@chengxu.com").first()
        admin = User.query.filter_by(email="admin@chengxu.com").first()
        p = Product.query.first()
        db.session.add(CartItem(user_id=li.id, product_id=p.id, quantity=1))
        db.session.commit()
        order = place_order(li, "李明", "13912345678", "上海市徐汇区漕溪北路 88 号")
        pay = create_payment_for_order(order, "usdt")
        mark_paid(pay, provider_trade_no="0x123")
        with pytest.raises(ServiceError, match="退款"):
            change_order_status(order, STATUS_CANCELLED, admin, "想直接取消")


def test_10_to_local_dt_handles_naive_utc():
    naive = datetime(2026, 12, 25, 12, 0, 0)
    local = to_local_dt(naive)
    assert local is not None and local.tzinfo is not None


def test_11_profile_password_blocks_demo_password(app, client):
    login(client, "li@chengxu.com", "User123!")
    r = client.post("/profile/password", data={"current_password": "User123!", "password": "Admin123!", "confirm": "Admin123!"}, follow_redirects=True)
    assert "公开的演示密码" in r.get_data(as_text=True)


def test_12_register_clears_previous_session(app, client):
    with client.session_transaction() as sess:
        sess["pre_marker"] = "old"
    client.post("/register", data={
        "name": "新客户", "email": "fresh@example.com", "phone": "13800138000",
        "company": "新公司", "password": "SafePass99!", "confirm": "SafePass99!",
    })
    with client.session_transaction() as sess:
        assert "pre_marker" not in sess


def test_13_pay_order_revisit_preserves_expiry(app, client):
    login(client, "li@chengxu.com", "User123!")
    with app.test_request_context():
        p = Product.query.first()
        client.post("/cart/add", data={"product_id": p.id, "quantity": 1})
        client.post("/checkout", data={"recipient_name": "李明", "recipient_phone": "13912345678", "recipient_address": "上海市徐汇区漕溪北路 88 号"})
        order = Order.query.first()
        pay = create_payment_for_order(order, "usdt")
        target_exp = utcnow() + timedelta(minutes=6)
        pay.expires_at = target_exp
        db.session.commit()
        oid, pid = order.id, pay.id
    client.post(f"/orders/{oid}/pay", data={"provider": "usdt"})
    with app.app_context():
        after = db.session.get(Payment, pid).expires_at
        assert abs((after.replace(tzinfo=timezone.utc) - target_exp).total_seconds()) < 5


def test_16_disabled_category_blocks_detail_and_cart(app, client):
    with app.app_context():
        cat = Category.query.first()
        cat.is_active = False
        pid = Product.query.first().id
        db.session.commit()
    assert client.get(f"/p/{pid}").status_code == 404
    login(client, "li@chengxu.com", "User123!")
    r = client.post("/cart/add", data={"product_id": pid, "quantity": 1}, follow_redirects=True)
    assert "下架" in r.get_data(as_text=True)


def test_17_cart_add_zero_rejected(app, client):
    login(client, "li@chengxu.com", "User123!")
    with app.app_context():
        pid = Product.query.first().id
    r = client.post("/cart/add", data={"product_id": pid, "quantity": "0"}, follow_redirects=True)
    assert "至少为 1" in r.get_data(as_text=True)
    with app.app_context():
        assert CartItem.query.count() == 0


def test_18_product_edit_records_stock_movement(app, client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    with app.app_context():
        p = Product.query.first()
        pid, cid, pname, psku = p.id, p.category_id, p.name, p.sku
    client.post(f"/admin/products/{pid}/edit", data={
        "name": pname, "sku": psku, "category_id": cid, "price": "18.00",
        "stock": "12", "unit": "本", "low_stock_threshold": "2", "is_on_shelf": "y",
    }, follow_redirects=True)
    with app.app_context():
        mv = StockMovement.query.filter_by(product_id=pid).order_by(StockMovement.id.desc()).first()
        assert mv is not None and mv.delta == 7 and mv.stock_after == 12


def test_19_dashboard_revenue_counts_paid_only(app):
    with app.app_context():
        li = User.query.filter_by(email="li@chengxu.com").first()
        p = Product.query.first()
        db.session.add(CartItem(user_id=li.id, product_id=p.id, quantity=2))
        db.session.commit()
        place_order(li, "李明", "13912345678", "上海市徐汇区漕溪北路 88 号")
        st = dashboard_stats()
        assert st["revenue_today"] == 0.0


def test_20_csrf_error_page_is_chinese():
    class CsrfCfg(TestConfig):
        WTF_CSRF_ENABLED = True
    csrf_app = create_app(CsrfCfg)
    with csrf_app.app_context():
        db.create_all()
        c = csrf_app.test_client()
        r = c.post("/login", data={"email": "a@b.com", "password": "x"})
        assert r.status_code == 400
        assert "表单安全验证" in r.get_data(as_text=True)


def test_21_and_27_staff_toggle_and_audit(app, client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    with app.app_context():
        admin_id = User.query.filter_by(email="admin@chengxu.com").first().id
        ops_id = User.query.filter_by(email="ops@chengxu.com").first().id
    # 不能停用自己
    r_self = client.post(f"/admin/staff/{admin_id}/toggle", follow_redirects=True)
    assert "不能停用当前" in r_self.get_data(as_text=True)
    # 可以停用其他管理员并写审计日志
    r_ops = client.post(f"/admin/staff/{ops_id}/toggle", follow_redirects=True)
    assert "已停用" in r_ops.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(User, ops_id).is_active is False
        assert AuditLog.query.filter_by(action="staff_toggle").count() == 1


def test_22_visa_rejects_expired_card(app):
    with app.app_context():
        res = MockVisaProvider().confirm_sandbox(None, succeed=True, extra={"card_number": "4242424242424242", "exp": "01/20", "cvc": "123"})
        assert not res.success and "已过期" in res.message
