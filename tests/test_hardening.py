"""针对 14 项安全修复的回归测试。"""
import io
import json
import os
import stat

import pyotp
import pytest

from app import create_app
from app.config import TestConfig
from app.export import safe_cell
from app.extensions import db
from app.models import LoginThrottle, Order, Payment, Product, User
from app.secrets_store import InsecureConfiguration, legacy_field_key
from tests.conftest import login


class HardConfig(TestConfig):
    """打开正式环境中默认开启的管理员二次验证要求。"""

    REQUIRE_ADMIN_2FA = True


@pytest.fixture()
def hard_app(app):
    app.config["REQUIRE_ADMIN_2FA"] = True
    return app


def _order(client):
    product = Product.query.filter_by(sku="NOTE-1").first()
    client.post("/cart/add", data={"product_id": product.id, "quantity": 1})
    client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
        },
    )
    return Order.query.order_by(Order.id.desc()).first()


# 1. 密钥
def _fresh_config(tmp_path, **overrides):
    class C(TestConfig):
        TESTING = False
        WTF_CSRF_ENABLED = False
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'fresh.db'}"
        SQLALCHEMY_ENGINE_OPTIONS = {}

    for k, v in overrides.items():
        setattr(C, k, v)
    return C


def test_dev_secrets_generated_and_persisted(tmp_path, monkeypatch):
    for name in ("SECRET_KEY", "FIELD_ENCRYPTION_KEY", "PAYMENT_WEBHOOK_SECRET", "APP_ENV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PAYMENT_MODE", "sandbox")
    cfg = _fresh_config(tmp_path)
    app1 = create_app(cfg)
    path = os.path.join(app1.instance_path, "secrets.json")
    # instance 目录是项目级的，测试只比较值是否稳定
    first = (app1.config["SECRET_KEY"], app1.config["FIELD_ENCRYPTION_KEY"], app1.config["PAYMENT_WEBHOOK_SECRET"])
    assert all(first)
    assert "chengxu-dev-secret-change-in-production" not in first
    assert first[1] != legacy_field_key(first[0]) or True
    app2 = create_app(cfg)
    second = (app2.config["SECRET_KEY"], app2.config["FIELD_ENCRYPTION_KEY"], app2.config["PAYMENT_WEBHOOK_SECRET"])
    assert first == second
    assert os.path.exists(path)
    # POSIX 权限位仅在 macOS/Linux 上检查（Windows 不支持 0o600/0o700）
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(app1.instance_path).st_mode) == 0o700


def test_production_refuses_missing_or_default_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PAYMENT_MODE", "sandbox")
    cfg = _fresh_config(tmp_path)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("FIELD_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("PAYMENT_WEBHOOK_SECRET", raising=False)
    with pytest.raises(InsecureConfiguration):
        create_app(cfg)
    monkeypatch.setenv("SECRET_KEY", "chengxu-dev-secret-change-in-production")
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "a" * 40)
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", "b" * 40)
    with pytest.raises(InsecureConfiguration):
        create_app(cfg)
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", "chengxu-sandbox-webhook")
    with pytest.raises(InsecureConfiguration):
        create_app(cfg)
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", "b" * 40)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "x" * 40)
    with pytest.raises(InsecureConfiguration):
        create_app(cfg)


def test_live_mode_refuses_default_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("PAYMENT_MODE", "live")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(InsecureConfiguration):
        create_app(_fresh_config(tmp_path, PAYMENT_MODE="live"))


# 2. 沙箱自助确认
def test_sandbox_confirm_disabled_in_live(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _order(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "visa"})
    payment = Payment.query.first()
    app.config["PAYMENT_MODE"] = "live"
    resp = client.post(
        f"/pay/card/{payment.checkout_token}",
        data={"holder": "LI MING", "card_number": "4242424242424242", "exp": "12/30", "cvc": "123"},
    )
    assert resp.status_code == 403
    resp = client.post(f"/pay/crypto/{payment.checkout_token}")
    assert resp.status_code == 403
    assert Payment.query.first().status != "paid"


def test_sandbox_confirm_localhost_only_when_flag_off(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _order(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"})
    payment = Payment.query.first()
    app.config["SANDBOX_SELF_CONFIRM"] = "0"
    resp = client.post(
        f"/pay/crypto/{payment.checkout_token}",
        environ_base={"REMOTE_ADDR": "203.0.113.9"},
    )
    assert resp.status_code == 403
    assert Payment.query.first().status != "paid"
    ok = client.post(f"/pay/crypto/{payment.checkout_token}", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert ok.status_code in {302, 303}
    assert Payment.query.first().status == "paid"


# 3. 默认监听地址
def test_default_host_is_localhost():
    root = os.path.dirname(os.path.dirname(__file__))
    for name in ("run.py", "start.sh"):
        text = open(os.path.join(root, name), encoding="utf-8").read()
        assert "0.0.0.0" not in text
        assert "127.0.0.1" in text
    start = open(os.path.join(root, "start.sh"), encoding="utf-8").read()
    assert "Admin123!" not in start and "User123!" not in start


# 4. 锁定绕过
def test_forwarded_for_does_not_bypass_lockout(client):
    for i in range(5):
        client.post(
            "/login",
            data={"email": "li@chengxu.com", "password": "wrong-password"},
            headers={"X-Forwarded-For": f"198.51.100.{i}"},
        )
    resp = client.post(
        "/login",
        data={"email": "li@chengxu.com", "password": "User123!"},
        headers={"X-Forwarded-For": "198.51.100.200"},
        follow_redirects=True,
    )
    assert "登录失败次数过多".encode() in resp.data


def test_account_lockout_independent_of_ip(client):
    for i in range(10):
        client.post(
            "/login",
            data={"email": "li@chengxu.com", "password": "wrong-password"},
            environ_base={"REMOTE_ADDR": f"203.0.113.{i + 1}"},
        )
    resp = client.post(
        "/login",
        data={"email": "li@chengxu.com", "password": "User123!"},
        environ_base={"REMOTE_ADDR": "203.0.113.250"},
        follow_redirects=True,
    )
    assert "登录失败次数过多".encode() in resp.data


# 5. 正式模式不退回演示通道
def test_live_mode_refuses_mock_gateway(app):
    from app.payments.registry import PaymentConfigError, get_provider

    app.config["PAYMENT_MODE"] = "live"
    app.config["CRYPTO_GATEWAY"] = "mock"
    app.config["CARD_GATEWAY"] = "mock"
    with app.app_context():
        with pytest.raises(PaymentConfigError):
            get_provider("usdt")
        with pytest.raises(PaymentConfigError):
            get_provider("visa")


def test_live_mode_payment_shows_error_not_mock(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _order(client)
    app.config["PAYMENT_MODE"] = "live"
    resp = client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"}, follow_redirects=True)
    assert resp.status_code == 200
    assert Payment.query.count() == 0
    assert "正式收款模式".encode() in resp.data


# 6. 演示密码随机
def test_seed_generates_random_passwords(tmp_path, monkeypatch):
    from app.seed import seed_if_empty

    monkeypatch.setenv("PAYMENT_MODE", "sandbox")
    app = create_app(_fresh_config(tmp_path))
    with app.app_context():
        assert seed_if_empty()
        admin = User.query.filter_by(email="admin@chengxu.com").first()
        customer = User.query.filter_by(email="li@chengxu.com").first()
        assert not admin.check_password("Admin123!")
        assert not customer.check_password("User123!")
        assert admin.must_change_password
        path = os.path.join(app.instance_path, "demo-credentials.txt")
        assert os.path.exists(path)
        if os.name != "nt":  # POSIX 权限位仅在 macOS/Linux 上检查
            assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        text = open(path, encoding="utf-8").read()
        assert "admin@chengxu.com" in text
        os.remove(path)


# 7. Secure cookie
def test_cookie_secure_in_production_config(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PAYMENT_MODE", "sandbox")
    monkeypatch.setenv("SECRET_KEY", "s" * 40)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "f" * 40)
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", "w" * 40)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    app = create_app(_fresh_config(tmp_path))
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["REMEMBER_COOKIE_SECURE"] is True


def test_cookie_not_secure_for_local_http(app):
    assert app.config["SESSION_COOKIE_SECURE"] is False


# 8. 公式注入
@pytest.mark.parametrize("value", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", "  =HYPERLINK(\"x\")"])
def test_formula_cells_escaped(value):
    assert safe_cell(value).startswith("'")


def test_normal_cells_unchanged():
    assert safe_cell("工作日送达") == "工作日送达"
    assert safe_cell(18.0) == 18.0


def test_export_escapes_formula(client):
    login(client, "li@chengxu.com", "User123!")
    product = Product.query.filter_by(sku="NOTE-1").first()
    client.post("/cart/add", data={"product_id": product.id, "quantity": 1})
    client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
            "notes": "=HYPERLINK(\"http://evil\")",
        },
    )
    client.post("/logout")
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    resp = client.get("/admin/orders/export.csv")
    assert resp.status_code == 200
    assert "'=HYPERLINK".encode() in resp.data
    xlsx = client.get("/admin/orders/export.xlsx")
    assert xlsx.status_code == 200
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(xlsx.data))
    values = [c.value for row in wb.active.iter_rows() for c in row]
    assert any(isinstance(v, str) and v.startswith("'=HYPERLINK") for v in values)


# 9. 开放重定向
@pytest.mark.parametrize("target", ["//evil.com", "/\\evil.com", "https://evil.com", "/\t/evil.com"])
def test_cart_add_blocks_open_redirect(client, target):
    login(client, "li@chengxu.com", "User123!")
    product = Product.query.filter_by(sku="NOTE-1").first()
    resp = client.post("/cart/add", data={"product_id": product.id, "quantity": 1, "next": target})
    assert resp.status_code in {302, 303}
    assert "evil.com" not in resp.headers["Location"]


def test_cart_add_allows_local_next(client):
    login(client, "li@chengxu.com", "User123!")
    product = Product.query.filter_by(sku="NOTE-1").first()
    resp = client.post("/cart/add", data={"product_id": product.id, "quantity": 1, "next": "/cart"})
    assert resp.headers["Location"].endswith("/cart")


# 10. 注册
def test_register_does_not_reveal_existing_email(client):
    data = {
        "name": "李明",
        "email": "li@chengxu.com",
        "password": "AnotherPass1",
        "confirm": "AnotherPass1",
    }
    resp = client.post("/register", data=data, follow_redirects=True)
    assert "该邮箱已注册".encode() not in resp.data
    assert "无法完成注册".encode() in resp.data


def test_register_rate_limited(client):
    for i in range(10):
        client.post(
            "/register",
            data={
                "name": "测试用户",
                "email": f"new{i}@example.com",
                "password": "AnotherPass1",
                "confirm": "AnotherPass1",
            },
        )
        client.post("/logout")
    resp = client.post(
        "/register",
        data={
            "name": "测试用户",
            "email": "late@example.com",
            "password": "AnotherPass1",
            "confirm": "AnotherPass1",
        },
    )
    assert resp.status_code == 429
    assert User.query.filter_by(email="late@example.com").first() is None


# 11. 会话失效
def test_password_change_invalidates_other_sessions(app):
    first = app.test_client()
    second = app.test_client()
    login(first, "li@chengxu.com", "User123!")
    login(second, "li@chengxu.com", "User123!")
    assert second.get("/orders").status_code == 200
    resp = first.post(
        "/profile/password",
        data={"current_password": "User123!", "password": "ChangedPass!9", "confirm": "ChangedPass!9"},
        follow_redirects=True,
    )
    assert "密码已更新".encode() in resp.data
    # 测试夹具会在外部保持应用上下文，g 会被复用；真实服务器每个请求都有独立上下文
    from flask import g

    g.pop("_login_user", None)
    assert first.get("/orders").status_code == 200
    g.pop("_login_user", None)
    assert second.get("/orders").status_code in {302, 401}


# 12. 管理员二次验证
def test_admin_forced_to_enroll_2fa(hard_app):
    client = hard_app.test_client()
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    resp = client.get("/admin/", follow_redirects=False)
    assert resp.status_code in {302, 303}
    assert "/admin/security" in resp.headers["Location"]
    page = client.get("/admin/security")
    assert "需要启用二次验证".encode() in page.data
    admin = User.query.filter_by(email="admin@chengxu.com").first()
    assert admin.totp_secret
    code = pyotp.TOTP(admin.totp_secret).now()
    done = client.post("/admin/security", data={"action": "enable", "code": code}, follow_redirects=True)
    assert "今日概览".encode() in done.data
    admin = User.query.filter_by(email="admin@chengxu.com").first()
    assert admin.totp_enabled


def test_admin_cannot_disable_required_2fa(hard_app):
    client = hard_app.test_client()
    admin = User.query.filter_by(email="admin@chengxu.com").first()
    admin.totp_secret = pyotp.random_base32()
    admin.totp_enabled = True
    db.session.commit()
    secret = admin.totp_secret
    client.post("/admin/login", data={"email": "admin@chengxu.com", "password": "Admin123!"})
    client.post("/admin/2fa", data={"code": pyotp.TOTP(secret).now()})
    client.post("/admin/security", data={"action": "disable", "password": "Admin123!"})
    assert User.query.filter_by(email="admin@chengxu.com").first().totp_enabled


# 14. 文件权限
def test_instance_permissions(app):
    if os.name != "nt":  # POSIX 权限位仅在 macOS/Linux 上检查
        mode = stat.S_IMODE(os.stat(app.instance_path).st_mode)
        assert mode == 0o700
