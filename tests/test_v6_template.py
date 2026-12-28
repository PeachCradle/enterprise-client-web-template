"""V6 开源模板：配置、站点设置、法律页面与支付抽象层。"""
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import inspect

from app import create_app
from app.config import TestConfig, parse_bool
from app.envfile import load_env, parse_env
from app.extensions import db
from app.models import AuditLog, Order, Payment, Product, SiteSetting, User, utcnow
from app.services import ServiceError, place_order
from app.site_defaults import BASE_DEFAULTS, DEFAULT_BANNER
from app.site_settings import (
    SettingsError,
    delete_setting,
    get_settings,
    init_site_settings,
    render_legal,
    save_settings,
)

ROOT = Path(__file__).resolve().parent.parent


def sign_in(client, role="superadmin"):
    email = {
        "superadmin": "admin@chengxu.com",
        "admin": "ops@chengxu.com",
        "customer": "li@chengxu.com",
    }[role]
    from flask import g

    user = User.query.filter_by(email=email).first()
    g.pop("_login_user", None)
    with client.session_transaction() as sess:
        sess["_user_id"] = user.get_id()
        sess["_fresh"] = True
    return user


def make_order():
    from app.services import add_to_cart

    user = User.query.filter_by(email="li@chengxu.com").first()
    product = Product.query.filter_by(sku="NOTE-1").first()
    add_to_cart(user, product.id, 1)
    return place_order(user, "李明", "13912345678", "上海市徐汇区漕溪北路 88 号")


def file_config(tmp_path, **overrides):
    class C(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'data.db'}"
        SQLALCHEMY_ENGINE_OPTIONS = {}

    for key, value in overrides.items():
        setattr(C, key, value)
    return C


def settings_form(**changes):
    data = dict(get_settings())
    data.update(changes)
    return data


def clean_env(monkeypatch):
    for name in (
        "SECRET_KEY", "FIELD_ENCRYPTION_KEY", "PAYMENT_WEBHOOK_SECRET",
        "APP_ENV", "DEMO_MODE", "PAYMENT_MODE", "COOKIE_SECURE", "DATABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def production_env(monkeypatch, secret=None):
    clean_env(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    if secret is not None:
        monkeypatch.setenv("SECRET_KEY", secret)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", secrets.token_urlsafe(40))


def dispose(application):
    with application.app_context():
        db.session.remove()
        db.engine.dispose()


@pytest.fixture(autouse=True)
def payment_request_context(request, monkeypatch):
    """直接调用支付服务的测试需要请求上下文来生成支付页面 URL。"""
    if "app" in request.fixturenames:
        from flask import has_request_context
        from app import billing

        application = request.getfixturevalue("app")
        original = billing.create_payment_for_order

        def wrapped(*args, **kwargs):
            if has_request_context():
                return original(*args, **kwargs)
            with application.test_request_context("/"):
                return original(*args, **kwargs)

        monkeypatch.setattr(billing, "create_payment_for_order", wrapped)
        monkeypatch.setattr("app.shop.create_payment_for_order", wrapped)

        from flask import g

        @application.before_request
        def reset_cached_login():
            g.pop("_login_user", None)

    yield


# ---------- 站点设置 ----------

def test_settings_seeded_with_defaults(app):
    rows = {r.key: r.value for r in SiteSetting.query.all()}
    assert set(rows) == set(BASE_DEFAULTS)
    assert rows["site_name"] == "采购程序控制板"
    assert "一、服务说明" in rows["terms_content"]
    assert rows["privacy_content"] and rows["refund_content"]


def test_settings_crud(app):
    admin = User.query.filter_by(role="superadmin").first()
    assert save_settings({"site_name": "新站点"}, actor=admin) == ["site_name"]
    assert db.session.get(SiteSetting, "site_name").value == "新站点"
    assert get_settings()["site_name"] == "新站点"
    assert save_settings({"site_name": "新站点"}, actor=admin) == []

    delete_setting("site_name", actor=admin)
    assert db.session.get(SiteSetting, "site_name") is None
    assert get_settings()["site_name"] == BASE_DEFAULTS["site_name"]

    init_site_settings()
    assert db.session.get(SiteSetting, "site_name").value == BASE_DEFAULTS["site_name"]
    actions = [a.action for a in AuditLog.query.order_by(AuditLog.id).all()]
    assert "site_settings.update" in actions
    assert "site_settings.delete" in actions


def test_unknown_setting_rejected(app):
    with pytest.raises(SettingsError):
        save_settings({"SECRET_KEY": "x"})
    with pytest.raises(SettingsError):
        delete_setting("unknown")


@pytest.mark.parametrize("role, expected", [(None, 302), ("customer", 403), ("admin", 403)])
def test_settings_requires_superadmin(client, role, expected):
    if role:
        sign_in(client, role)
    assert client.get("/admin/settings").status_code == expected
    resp = client.post("/admin/settings", data={"site_name": "越权修改"})
    assert resp.status_code == expected
    assert get_settings()["site_name"] == "采购程序控制板"
    if role == "admin":
        assert 'href="/admin/settings"' not in client.get("/admin/").get_data(as_text=True)


def test_superadmin_saves_and_audits_each_change(client):
    sign_in(client)
    page = client.get("/admin/settings")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'href="/admin/settings"' in html
    assert 'name="csrf_token"' in html

    resp = client.post("/admin/settings", data=settings_form(
        site_name="青禾办公",
        support_email="help@example.org",
        terms_content="## 新条款\n\n更新后的内容。",
    ))
    assert resp.status_code == 302
    logs = AuditLog.query.filter_by(action="site_settings.update").all()
    assert {log.target for log in logs} == {"site_name", "support_email", "terms_content"}
    assert all(log.actor_email == "admin@chengxu.com" for log in logs)
    detail = json.loads(next(log.detail for log in logs if log.target == "site_name"))
    assert detail == {"old": "采购程序控制板", "new": "青禾办公"}

    client.post("/admin/settings", data=settings_form())
    assert AuditLog.query.filter_by(action="site_settings.update").count() == 3


def test_settings_reset_restores_defaults(client):
    sign_in(client)
    save_settings({"site_name": "临时名称", "enable_btc": "false"})
    resp = client.post("/admin/settings", data={"action": "reset"})
    assert resp.status_code == 302
    assert get_settings()["site_name"] == "采购程序控制板"
    assert get_settings()["enable_btc"] == "true"


@pytest.mark.parametrize("changes", [
    {"site_name": ""},
    {"site_name": "长" * 61},
    {"site_name": "名称\n换行"},
    {"support_email": "not-an-email"},
    {"support_email": "a@example.com?bcc=b@example.com"},
    {"currency_symbol": ""},
    {"terms_content": ""},
    {"privacy_content": "字" * 15001},
    {"enable_visa": "maybe"},
])
def test_invalid_settings_are_rejected_atomically(client, changes):
    sign_in(client)
    data = settings_form(site_tagline="不应保存")
    data.update(changes)
    resp = client.post("/admin/settings", data=data)
    assert resp.status_code == 400
    assert get_settings()["site_tagline"] == BASE_DEFAULTS["site_tagline"]
    assert AuditLog.query.filter_by(action="site_settings.update").count() == 0


def test_settings_csrf_protection(tmp_path):
    application = create_app(file_config(tmp_path, WTF_CSRF_ENABLED=True), instance_path=str(tmp_path / "inst"))
    try:
        with application.app_context():
            admin = User(email="root@example.org", name="管理员", role="superadmin")
            admin.set_password("A-long-test-password-123")
            db.session.add(admin)
            db.session.commit()
            client = application.test_client()
            with client.session_transaction() as sess:
                sess["_user_id"] = admin.get_id()
                sess["_fresh"] = True
            assert client.post("/admin/settings", data={"site_name": "无令牌"}).status_code == 400
            assert client.post("/admin/settings", data={"action": "reset", "csrf_token": "bad"}).status_code == 400
            html = client.get("/admin/settings").get_data(as_text=True)
            token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
            resp = client.post("/admin/settings", data=settings_form(site_name="有令牌", csrf_token=token))
            assert resp.status_code == 302
            assert get_settings()["site_name"] == "有令牌"
    finally:
        dispose(application)


# ---------- 动态品牌 ----------

def test_dynamic_site_name_across_pages(client):
    save_settings({
        "site_name": "青禾办公",
        "invoice_seller_name": "青禾办公有限公司",
        "site_tagline": "让采购更简单",
        "footer_copyright": "版权所有 {year} {site_name}",
        "support_email": "help@example.org",
        "support_contact": "微信：qinghe",
        "currency_symbol": "$",
    })
    order = make_order()
    sign_in(client, "customer")
    paths = ["/", "/legal/terms", f"/orders/{order.id}/pay"]
    for path in paths:
        html = client.get(path).get_data(as_text=True)
        assert "<title>" in html and "青禾办公" in html.split("</title>")[0], path
        assert "采购程序控制板" not in html, path
    home = client.get("/").get_data(as_text=True)
    for text in ("让采购更简单", "help@example.org", "微信：qinghe", "版权所有", "$18.00"):
        assert text in home

    resp = client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"})
    assert resp.status_code == 302
    assert "青禾办公" in client.get(resp.headers["Location"]).get_data(as_text=True)

    admin_client = client.application.test_client()
    sign_in(admin_client)
    for path in ("/admin/", "/admin/settings"):
        html = admin_client.get(path).get_data(as_text=True)
        assert "青禾办公" in html
        assert "采购程序控制板" not in html


def test_dynamic_pdf_invoice(app, monkeypatch):
    from reportlab.pdfgen import canvas

    from app.billing import mark_paid, create_payment_for_order, issue_invoice, request_invoice, save_invoice_title

    order = make_order()
    payment = create_payment_for_order(order, "btc")
    mark_paid(payment, provider_trade_no="test-transaction")
    user = User.query.filter_by(email="li@chengxu.com").first()
    admin = User.query.filter_by(role="superadmin").first()
    title = save_invoice_title(user, {"title_type": "personal", "title": "李明"})
    db.session.commit()
    invoice = request_invoice(user, order, title)
    save_settings({
        "site_name": "青禾办公",
        "invoice_seller_name": "青禾办公有限公司",
        "support_email": "help@example.org",
        "currency_symbol": "$",
    })

    drawn = []
    original = canvas.Canvas.drawString
    original_right = canvas.Canvas.drawRightString

    def capture(self, x, y, text, *args, **kwargs):
        drawn.append(str(text))
        return original(self, x, y, text, *args, **kwargs)

    def capture_right(self, x, y, text, *args, **kwargs):
        drawn.append(str(text))
        return original_right(self, x, y, text, *args, **kwargs)

    monkeypatch.setattr(canvas.Canvas, "drawString", capture)
    monkeypatch.setattr(canvas.Canvas, "drawRightString", capture_right)
    issue_invoice(invoice, admin)
    text = "\n".join(drawn)
    assert "青禾办公" in text
    assert "青禾办公有限公司" in text
    assert "help@example.org" in text
    assert "$18.00" in text
    assert "采购程序控制板" not in text
    pdf = Path(app.instance_path) / "invoices" / invoice.pdf_filename
    assert pdf.read_bytes().startswith(b"%PDF")


def test_pdf_font_fallback_supports_chinese(monkeypatch):
    from app import invoice_pdf

    monkeypatch.setattr(invoice_pdf, "FONT_CANDIDATES", [])
    monkeypatch.setattr(invoice_pdf.pdfmetrics, "getRegisteredFontNames", lambda: [])
    assert invoice_pdf._register_font() == "STSong-Light"


# ---------- 法律页面 ----------

@pytest.mark.parametrize("slug,key,title", [
    ("terms", "terms_content", "服务条款"),
    ("privacy", "privacy_content", "隐私政策"),
    ("refund", "refund_content", "退款与售后政策"),
])
def test_legal_pages_render_saved_content(client, slug, key, title):
    resp = client.get(f"/legal/{slug}")
    assert resp.status_code == 200
    assert title in resp.get_data(as_text=True)
    save_settings({key: "## 自定义标题\n\n- **重点**内容\n- 第二项"})
    html = client.get(f"/legal/{slug}").get_data(as_text=True)
    assert "<h2>自定义标题</h2>" in html
    assert "<li><strong>重点</strong>内容</li>" in html
    assert f'href="/legal/{slug}"' in client.get("/").get_data(as_text=True)


def test_legal_and_settings_escape_xss(client):
    payload = '<script>alert("xss")</script><img src=x onerror=alert(1)>'
    save_settings({
        "terms_content": f"## {payload}\n\n- {payload}\n\n> {payload}\n\n**{payload}**\n\n[点击](javascript:alert(1))",
        "site_name": "<svg onload=alert(1)>",
        "support_contact": "<b>客服</b>",
        "demo_banner_text": "<iframe src=x>",
    })
    html = client.get("/legal/terms").get_data(as_text=True)
    assert "<script>alert" not in html
    assert "<img src=x" not in html
    assert "<svg onload" not in html
    assert "<iframe src=x>" not in html
    assert 'href="javascript:' not in html
    assert "&lt;script&gt;" in html
    sign_in(client)
    admin_html = client.get("/admin/settings").get_data(as_text=True)
    assert "<script>alert" not in admin_html


def test_unknown_legal_page_404(client):
    assert client.get("/legal/unknown").status_code == 404


def test_legal_site_name_placeholder_is_escaped():
    html = str(render_legal("欢迎使用 {site_name}", "<em>站点</em>"))
    assert html == "<p>欢迎使用 &lt;em&gt;站点&lt;/em&gt;</p>"


# ---------- 支付开关 ----------

@pytest.mark.parametrize("disabled,key", [
    ("visa", "enable_visa"),
    ("usdt", "enable_usdt_eth"),
    ("btc", "enable_btc"),
])
def test_disabled_payment_method_enforced(client, disabled, key):
    from app.billing import create_payment_for_order

    order = make_order()
    existing = create_payment_for_order(order, disabled)
    sign_in(client)
    resp = client.post("/admin/settings", data=settings_form(**{key: "false"}))
    assert resp.status_code == 302

    customer = client.application.test_client()
    sign_in(customer, "customer")
    html = customer.get(f"/orders/{order.id}/pay").get_data(as_text=True)
    assert f'name="provider" value="{disabled}"' not in html
    for other in {"visa", "usdt", "btc"} - {disabled}:
        assert f'name="provider" value="{other}"' in html

    with pytest.raises(ServiceError, match="已停用"):
        create_payment_for_order(order, disabled)

    if disabled == "visa":
        path = f"/pay/card/{existing.checkout_token}"
        data = {"holder": "LI", "card_number": "4242424242424242", "exp": "12/30", "cvc": "123"}
    else:
        path = f"/pay/crypto/{existing.checkout_token}"
        data = {}
    customer.post(path, data=data)
    assert db.session.get(Payment, existing.id).status != "paid"


def test_cannot_disable_all_payment_methods(client):
    sign_in(client)
    resp = client.post("/admin/settings", data=settings_form(
        enable_visa="false", enable_usdt_eth="false", enable_btc="false"
    ))
    assert resp.status_code == 400
    assert "至少启用一种支付方式" in resp.get_data(as_text=True)
    assert get_settings()["enable_visa"] == "true"


def test_checkout_handles_no_available_methods(client):
    order = make_order()
    for key in ("enable_visa", "enable_usdt_eth", "enable_btc"):
        db.session.get(SiteSetting, key).value = "false"
    db.session.commit()
    from app.site_settings import clear_cache
    clear_cache()
    sign_in(client, "customer")
    resp = client.get(f"/orders/{order.id}/pay")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "暂无可用的支付方式" in html
    assert "继续支付" not in html


def test_refund_still_works_after_disabling_method(app):
    from app.billing import confirm_sandbox_payment, create_payment_for_order, refund_payment

    order = make_order()
    payment = create_payment_for_order(order, "btc")
    confirm_sandbox_payment(payment)
    save_settings({"enable_btc": "false"})
    admin = User.query.filter_by(role="superadmin").first()
    refund_payment(order, admin, "客户申请退款")
    assert db.session.get(Order, order.id).payment_status == "refunded"


# ---------- 演示模式 ----------

def test_demo_banner_on_storefront_and_admin(client):
    assert DEFAULT_BANNER in client.get("/").get_data(as_text=True)
    assert DEFAULT_BANNER in client.get("/admin/login").get_data(as_text=True)
    sign_in(client)
    assert DEFAULT_BANNER in client.get("/admin/").get_data(as_text=True)
    save_settings({"demo_banner_text": "内部体验环境"})
    assert "内部体验环境" in client.get("/").get_data(as_text=True)


def test_demo_banner_hidden_in_live_mode(app, client):
    app.config["PAYMENT_MODE"] = "live"
    assert 'class="demo-banner"' not in client.get("/").get_data(as_text=True)
    sign_in(client)
    assert 'class="demo-banner"' not in client.get("/admin/").get_data(as_text=True)


# ---------- 环境配置 ----------

def test_env_parser():
    lines = [
        "﻿# comment",
        "APP_ENV=development",
        "export SITE_NAME=青禾办公",
        'QUOTED="a b # c" # comment',
        "SINGLE='$(echo unsafe)'",
        "INLINE=value # comment",
        "HASH=abc#def",
        "EMPTY=",
        "URL=mysql://user:p=ss@localhost/db",
    ]
    parsed = parse_env("\n".join(lines))
    assert parsed == {
        "APP_ENV": "development",
        "SITE_NAME": "青禾办公",
        "QUOTED": "a b # c",
        "SINGLE": "$(echo unsafe)",
        "INLINE": "value",
        "HASH": "abc#def",
        "EMPTY": "",
        "URL": "mysql://user:p=ss@localhost/db",
    }


@pytest.mark.parametrize("text", ["INVALID", "1BAD=x", 'A="unclosed', 'A="ok" trailing'])
def test_env_parser_rejects_malformed_lines(text):
    with pytest.raises(ValueError):
        parse_env(text)


def test_env_file_does_not_override_system(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("V6_TEST_A=file\nV6_TEST_B=file\n", encoding="utf-8")
    monkeypatch.setenv("V6_TEST_A", "system")
    monkeypatch.delenv("V6_TEST_B", raising=False)
    try:
        load_env(path)
        assert os.environ["V6_TEST_A"] == "system"
        assert os.environ["V6_TEST_B"] == "file"
        assert load_env(tmp_path / "missing") == {}
    finally:
        os.environ.pop("V6_TEST_B", None)


def run_isolated(code, tmp_path, extra=None):
    env = {
        k: v for k, v in os.environ.items()
        if k in {"PATH", "SYSTEMROOT", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "WINDIR"}
    }
    env.update({
        "PYTHONPATH": str(ROOT),
        "PYTHONUTF8": "1",
        "V6_INSTANCE": str(tmp_path / "instance"),
    })
    env.update(extra or {})
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def test_app_starts_without_python_dotenv(tmp_path):
    code = """
import os, sys
sys.modules['dotenv'] = None
from pathlib import Path
import importlib.util
spec = importlib.util.spec_from_file_location('standalone_envfile', Path(os.environ['PYTHONPATH']) / 'app' / 'envfile.py')
e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e)
p = Path(os.environ['V6_INSTANCE']).parent / 'custom.env'
p.write_text(chr(10).join(['SITE_NAME=环境站点', 'DATABASE_URL=sqlite:///order.db', 'ENABLE_BTC=false']), encoding='utf-8')
e.load_env(p)
from app import create_app
from app.site_settings import get_settings
a = create_app(instance_path=os.environ['V6_INSTANCE'])
with a.app_context():
    s = get_settings()
    assert s['site_name'] == '环境站点', s['site_name']
    assert s['enable_btc'] == 'false'
assert (Path(os.environ['V6_INSTANCE']) / 'order.db').exists()
print('ok')
"""
    result = run_isolated(code, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_env_example_contains_required_variables():
    data = parse_env((ROOT / ".env.example").read_text(encoding="utf-8"))
    required = {
        "APP_ENV", "DEMO_MODE", "SECRET_KEY", "DATABASE_URL", "APP_TIMEZONE",
        "SITE_NAME", "SITE_TAGLINE", "SUPPORT_EMAIL", "SUPPORT_CONTACT",
        "FOOTER_COPYRIGHT", "CURRENCY_SYMBOL", "ENABLE_VISA", "ENABLE_USDT_ETH",
        "ENABLE_BTC", "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET",
        "CRYPTO_GATEWAY_API_KEY", "CRYPTO_WEBHOOK_SECRET",
    }
    assert required <= set(data)
    assert data["DATABASE_URL"] == "sqlite:///order.db"
    assert data["APP_TIMEZONE"] == "Asia/Shanghai"
    for key in ("SECRET_KEY", "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "CRYPTO_GATEWAY_API_KEY", "CRYPTO_WEBHOOK_SECRET"):
        assert data[key] == ""


@pytest.mark.parametrize("url,expected", [
    ("postgresql://u:p@localhost/db", "postgresql+psycopg://u:p@localhost/db"),
    ("postgres://u:p@localhost/db", "postgresql+psycopg://u:p@localhost/db"),
    ("mysql://u:p@localhost/db", "mysql+pymysql://u:p@localhost/db?charset=utf8mb4"),
    ("mysql+pymysql://u:p@localhost/db?charset=utf8mb4", "mysql+pymysql://u:p@localhost/db?charset=utf8mb4"),
    ("sqlite:////tmp/absolute.db", "sqlite:////tmp/absolute.db"),
])
def test_database_url_normalization(monkeypatch, url, expected):
    from app.config import _database_uri

    monkeypatch.setenv("DATABASE_URL", url)
    assert _database_uri() == expected


@pytest.mark.parametrize("demo,legacy,expected", [
    ("true", "", "sandbox"),
    ("false", "", "live"),
    ("", "live", "live"),
    ("", "", "sandbox"),
    ("false", "live", "live"),
])
def test_demo_mode_configuration(monkeypatch, demo, legacy, expected):
    from app.config import _payment_mode

    monkeypatch.setenv("DEMO_MODE", demo)
    monkeypatch.setenv("PAYMENT_MODE", legacy)
    assert _payment_mode() == expected


def test_conflicting_or_invalid_mode_rejected(monkeypatch, tmp_path):
    from app.config import _payment_mode
    from app.secrets_store import InsecureConfiguration

    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("PAYMENT_MODE", "live")
    with pytest.raises(ValueError, match="冲突"):
        _payment_mode()
    with pytest.raises(ValueError):
        parse_bool("DEMO_MODE", "maybe")
    with pytest.raises(InsecureConfiguration, match="APP_ENV"):
        create_app(file_config(tmp_path, APP_ENV="prodution"), instance_path=str(tmp_path / "i"))
    with pytest.raises(InsecureConfiguration, match="APP_TIMEZONE"):
        create_app(file_config(tmp_path, APP_TIMEZONE="Mars/Unknown"), instance_path=str(tmp_path / "i"))


@pytest.mark.parametrize("tz,hour", [("Asia/Shanghai", 20), ("UTC", 12), ("America/Los_Angeles", 4)])
def test_configured_timezone(app, tz, hour):
    from app.helpers import to_local_dt

    app.config["APP_TIMEZONE"] = tz
    local = to_local_dt(datetime(2026, 12, 25, 12, 0, 0))
    assert local.hour == hour
    assert local.astimezone(timezone.utc).hour == 12


# ---------- 生产密钥 ----------

@pytest.mark.parametrize("secret", [
    None,
    "",
    "short-secret",
    "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5",
    "chengxu-dev-secret-change-in-production",
    "your-secret-key-your-secret-key-your-secret-key",
])
@pytest.mark.parametrize("mode", ["sandbox", "live"])
def test_production_rejects_weak_secret(tmp_path, monkeypatch, secret, mode):
    from app.secrets_store import InsecureConfiguration

    production_env(monkeypatch, secret)
    cfg = file_config(tmp_path, TESTING=False, APP_ENV="production", PAYMENT_MODE=mode)
    with pytest.raises(InsecureConfiguration, match="SECRET_KEY"):
        create_app(cfg, instance_path=str(tmp_path / "instance"))


def test_production_accepts_strong_secret(tmp_path, monkeypatch):
    secret = secrets.token_urlsafe(48)
    production_env(monkeypatch, secret)
    application = create_app(
        file_config(tmp_path, TESTING=False, APP_ENV="production"),
        instance_path=str(tmp_path / "instance"),
    )
    try:
        assert application.config["SECRET_KEY"] == secret
        assert application.config["PRODUCTION"] is True
        assert application.config["SESSION_COOKIE_SECURE"] is True
    finally:
        dispose(application)


def test_development_starts_without_secret(tmp_path, monkeypatch):
    clean_env(monkeypatch)
    application = create_app(
        file_config(tmp_path, TESTING=False, APP_ENV="development"),
        instance_path=str(tmp_path / "instance"),
    )
    try:
        assert len(application.config["SECRET_KEY"]) >= 32
    finally:
        dispose(application)


# ---------- 支付抽象层 ----------

def test_payment_provider_is_abstract():
    from app.services.payment_providers import PaymentProvider

    with pytest.raises(TypeError):
        PaymentProvider()


@pytest.mark.parametrize("method", ["visa", "usdt", "btc"])
def test_demo_provider_full_flow(app, method):
    from app.billing import create_payment_for_order
    from app.services.payment_providers import DemoPaymentProvider, PaymentProvider, resolve_payment_provider

    provider = resolve_payment_provider(method)
    assert isinstance(provider, PaymentProvider)
    assert isinstance(provider, DemoPaymentProvider)
    order = make_order()
    payment = create_payment_for_order(order, method)
    extra = {"card_number": "4242 4242 4242 4242", "exp": "12/30", "cvc": "123"} if method == "visa" else {}
    result = provider.verify_payment(payment, extra=extra)
    assert result.success
    if method == "usdt":
        assert payment.network == "erc20"
    if method == "visa":
        assert result.card_last4 == "4242"
        assert "4242424242424242" not in json.dumps(result.raw)

    payload = {"token": payment.checkout_token, "status": "paid", "tx_hash": "tx", "charge_id": "ch"}
    assert not provider.handle_webhook({}, payload).success
    signature = hmac.new(
        app.config["PAYMENT_WEBHOOK_SECRET"].encode(),
        payment.checkout_token.encode(),
        hashlib.sha256,
    ).hexdigest()
    assert provider.handle_webhook({"X-Sandbox-Signature": signature}, payload).success


def test_demo_provider_rejects_expired_and_other_networks(app):
    from app.billing import create_payment_for_order
    from app.services.payment_providers import DemoPaymentProvider

    order = make_order()
    payment = create_payment_for_order(order, "usdt")
    provider = DemoPaymentProvider("usdt")
    with pytest.raises(ValueError, match="ERC20"):
        provider.create_payment_intent(payment, order, network="trc20")
    payment.expires_at = utcnow() - timedelta(minutes=1)
    result = provider.verify_payment(payment)
    assert not result.success
    assert "过期" in result.message


@pytest.mark.parametrize("kind", ["stripe", "generic", "nowpayments", "btcpay", "coinbase"])
def test_live_provider_stubs_raise_guidance(app, kind):
    from app.services.payment_providers import CryptoGatewayProvider, StripePaymentProvider

    for key in (
        "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "CRYPTO_GATEWAY_API_KEY",
        "CRYPTO_WEBHOOK_SECRET", "NOWPAYMENTS_API_KEY", "NOWPAYMENTS_IPN_SECRET",
        "BTCPAY_URL", "BTCPAY_API_KEY", "BTCPAY_STORE_ID", "BTCPAY_WEBHOOK_SECRET",
        "COINBASE_COMMERCE_API_KEY", "COINBASE_COMMERCE_WEBHOOK_SECRET",
    ):
        app.config[key] = ""
    provider = StripePaymentProvider() if kind == "stripe" else CryptoGatewayProvider("usdt", kind)
    assert not provider.is_configured()
    order = make_order()
    for call in (
        lambda: provider.create_payment_intent(None, order),
        lambda: provider.verify_payment(None),
        lambda: provider.handle_webhook({}, {}),
    ):
        with pytest.raises(NotImplementedError, match="PAYMENT_INTEGRATION.md"):
            call()
    assert not provider.verify_webhook_signature({}, {})


def test_live_registry_never_falls_back_to_demo(app):
    from app.billing import create_payment_for_order
    from app.services.payment_providers import CryptoGatewayProvider, DemoPaymentProvider, StripePaymentProvider, resolve_payment_provider

    app.config.update(
        PAYMENT_MODE="live",
        CARD_GATEWAY="stripe",
        CRYPTO_GATEWAY="generic",
        STRIPE_SECRET_KEY="stripe-placeholder",
        STRIPE_WEBHOOK_SECRET="stripe-hook-placeholder",
        CRYPTO_GATEWAY_API_KEY="crypto-placeholder",
        CRYPTO_WEBHOOK_SECRET="crypto-hook-placeholder",
    )
    assert isinstance(resolve_payment_provider("visa"), StripePaymentProvider)
    assert isinstance(resolve_payment_provider("btc"), CryptoGatewayProvider)
    with pytest.raises(RuntimeError):
        DemoPaymentProvider("visa").verify_payment(None)
    order = make_order()
    with pytest.raises(NotImplementedError, match="尚未实现"):
        create_payment_for_order(order, "visa")
    assert Payment.query.count() == 0


def test_live_startup_only_requires_enabled_gateways(app):
    from app.payments.registry import live_config_problems

    app.config.update(
        PAYMENT_MODE="live",
        CARD_GATEWAY="stripe",
        CRYPTO_GATEWAY="mock",
        STRIPE_SECRET_KEY="stripe-placeholder",
        STRIPE_WEBHOOK_SECRET="stripe-hook-placeholder",
    )
    assert live_config_problems()
    save_settings({"enable_usdt_eth": "false", "enable_btc": "false"})
    assert live_config_problems() == []


# ---------- 数据库升级 ----------

def test_upgrade_existing_v5_database(tmp_path):
    cfg = file_config(tmp_path)
    first = create_app(cfg, instance_path=str(tmp_path / "instance"))
    with first.app_context():
        user = User(email="old@example.org", name="旧用户", role="customer")
        user.set_password("Old-user-password-123")
        db.session.add(user)
        db.session.commit()
        # V5 数据库没有 site_settings 表
        SiteSetting.__table__.drop(bind=db.engine)
        assert not inspect(db.engine).has_table("site_settings")
    dispose(first)

    second = create_app(
        file_config(tmp_path, BRAND_NAME="升级后的站点", SITE_DEFAULTS={"support_email": "new@example.org"}),
        instance_path=str(tmp_path / "instance"),
    )
    with second.app_context():
        assert inspect(db.engine).has_table("site_settings")
        assert User.query.filter_by(email="old@example.org").one().check_password("Old-user-password-123")
        assert get_settings()["site_name"] == "升级后的站点"
        assert get_settings()["support_email"] == "new@example.org"
        save_settings({"site_name": "管理员保存的名称"})
    dispose(second)

    third = create_app(cfg, instance_path=str(tmp_path / "instance"))
    try:
        with third.app_context():
            assert get_settings()["site_name"] == "管理员保存的名称"
            assert User.query.count() == 1
    finally:
        dispose(third)


def test_create_admin_cli(app):
    result = app.test_cli_runner().invoke(
        args=["create-admin"],
        input="owner@example.org\n站长\nVery-secure-password-123\nVery-secure-password-123\n",
    )
    assert result.exit_code == 0, result.output
    user = User.query.filter_by(email="owner@example.org").one()
    assert user.is_superadmin
    assert user.check_password("Very-secure-password-123")
