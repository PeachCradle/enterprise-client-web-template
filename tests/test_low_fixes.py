"""第二轮低危问题修复的回归测试。"""
from __future__ import annotations

import hashlib
import hmac
import os

import pyotp

from app.extensions import db
from app.models import Payment, UsedTotpCode, User


def _isolate():
    """测试夹具会在外部保持应用上下文，g 会被复用；真实服务器每个请求都有独立上下文。"""
    from flask import g

    g.pop("_login_user", None)
from tests.conftest import login


def _checkout(client):
    from app.models import Order, Product

    product = Product.query.filter_by(sku="NOTE-1").first()
    client.post("/cart/add", data={"product_id": product.id, "quantity": 1})
    client.post(
        "/checkout",
        data={"recipient_name": "李明", "recipient_phone": "13912345678", "recipient_address": "上海市徐汇区漕溪北路 88 号"},
    )
    return Order.query.order_by(Order.id.desc()).first()


def _cookie_header(client, app):
    name = app.config["SESSION_COOKIE_NAME"]
    cookie = client.get_cookie(name)
    assert cookie is not None
    return {"Cookie": f"{name}={cookie.value}"}


# 18. 登录耗时枚举
def test_unknown_email_runs_dummy_password_verify(client, monkeypatch):
    import app.shop as shop
    import app.admin as admin

    calls = []
    monkeypatch.setattr(shop, "dummy_verify_password", lambda pw: calls.append(("shop", pw)))
    monkeypatch.setattr(admin, "dummy_verify_password", lambda pw: calls.append(("admin", pw)))
    client.post("/login", data={"email": "nobody@example.com", "password": "whatever-123"})
    client.post("/admin/login", data={"email": "nobody@example.com", "password": "whatever-123"})
    assert calls == [("shop", "whatever-123"), ("admin", "whatever-123")]
    calls.clear()
    client.post("/login", data={"email": "li@chengxu.com", "password": "wrong-password"})
    assert calls == []


def test_dummy_verify_uses_argon2(app):
    from app import crypto

    crypto.dummy_verify_password("abc")
    assert crypto._dummy_hash.startswith("$argon2")
    crypto.dummy_verify_password("")  # 不应抛异常


def test_unknown_and_known_email_same_message(client):
    a = client.post("/login", data={"email": "nobody@example.com", "password": "x-password"}, follow_redirects=True)
    b = client.post("/login", data={"email": "li@chengxu.com", "password": "x-password"}, follow_redirects=True)
    assert "邮箱或密码不正确。".encode() in a.data
    assert "邮箱或密码不正确。".encode() in b.data


# 23. TOTP 重放
def _enable_totp(email="admin@chengxu.com"):
    admin = User.query.filter_by(email=email).first()
    admin.totp_secret = pyotp.random_base32()
    admin.totp_enabled = True
    db.session.commit()
    return admin.totp_secret


def _password_step(client):
    _isolate()
    resp = client.post("/admin/login", data={"email": "admin@chengxu.com", "password": "Admin123!"})
    assert "/admin/2fa" in resp.headers["Location"]


def test_totp_code_cannot_be_reused_in_another_session(app):
    secret = _enable_totp()
    code = pyotp.TOTP(secret).now()
    first = app.test_client()
    _password_step(first)
    _isolate()
    ok = first.post("/admin/2fa", data={"code": code}, follow_redirects=False)
    assert ok.status_code in {302, 303} and "/admin/2fa" not in ok.headers["Location"]
    assert first.get("/admin/").status_code == 200

    second = app.test_client()
    _password_step(second)
    _isolate()
    replay = second.post("/admin/2fa", data={"code": code}, follow_redirects=True)
    assert "验证码不正确。".encode() in replay.data
    assert second.get("/admin/").status_code in {302, 403}
    assert UsedTotpCode.query.count() == 1


def test_totp_enrollment_code_cannot_be_reused_for_login(app):
    client = app.test_client()
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    _isolate()
    admin = User.query.filter_by(email="admin@chengxu.com").first()
    admin.totp_secret = pyotp.random_base32()
    db.session.commit()
    admin = User.query.filter_by(email="admin@chengxu.com").first()
    secret = admin.totp_secret
    code = pyotp.TOTP(secret).now()
    _isolate()
    client.post("/admin/security", data={"action": "enable", "code": code})
    db.session.refresh(admin)
    assert admin.totp_enabled
    _isolate()
    client.post("/admin/logout")

    other = app.test_client()
    _password_step(other)
    _isolate()
    replay = other.post("/admin/2fa", data={"code": code}, follow_redirects=True)
    assert "验证码不正确。".encode() in replay.data


def test_totp_next_code_still_works(app):
    import time

    secret = _enable_totp()
    totp = pyotp.TOTP(secret)
    first = app.test_client()
    _password_step(first)
    _isolate()
    first.post("/admin/2fa", data={"code": totp.now()})
    # 下一个时间片的验证码不受影响
    second = app.test_client()
    _password_step(second)
    nxt = totp.at(int(time.time()) + 30)
    _isolate()
    ok = second.post("/admin/2fa", data={"code": nxt}, follow_redirects=False)
    assert ok.status_code in {302, 303} and "/admin/2fa" not in ok.headers["Location"]


# 21. 退出登录使旧 Cookie 失效
def test_logout_invalidates_copied_session_cookie(app):
    client = app.test_client()
    login(client, "li@chengxu.com", "User123!")
    stolen = _cookie_header(client, app)
    thief = app.test_client()
    assert thief.get("/orders", headers=stolen).status_code == 200
    _isolate()
    client.post("/logout")
    _isolate()
    resp = thief.get("/orders", headers=stolen)
    assert resp.status_code in {302, 401}
    assert "/login" in resp.headers.get("Location", "")


def test_admin_logout_invalidates_copied_session_cookie(app):
    client = app.test_client()
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    stolen = _cookie_header(client, app)
    thief = app.test_client()
    assert thief.get("/admin/", headers=stolen).status_code == 200
    _isolate()
    client.post("/admin/logout")
    assert thief.get("/admin/", headers=stolen).status_code in {302, 401, 403}


def test_logout_invalidates_remember_cookie(app):
    client = app.test_client()
    _isolate()
    client.post("/login", data={"email": "li@chengxu.com", "password": "User123!", "remember": "y"})
    remember = client.get_cookie("remember_token")
    assert remember is not None
    _isolate()
    client.post("/logout")
    thief = app.test_client()
    _isolate()
    resp = thief.get("/orders", headers={"Cookie": f"remember_token={remember.value}"})
    assert resp.status_code in {302, 401}


# 33 / 55. 超大编号
def test_oversized_ids_return_404(app):
    app.config["PROPAGATE_EXCEPTIONS"] = False
    anon = app.test_client()
    big = "9" * 23
    assert anon.get(f"/p/{big}").status_code == 404
    assert anon.get("/p/" + "9" * 19).status_code == 404
    cust = app.test_client()
    login(cust, "li@chengxu.com", "User123!")
    for path in (f"/orders/{big}", f"/orders/{big}/pay", f"/invoices/{big}/download"):
        assert cust.get(path).status_code == 404, path
    assert cust.post(f"/orders/{big}/cancel").status_code == 404
    adm = app.test_client()
    login(adm, "admin@chengxu.com", "Admin123!", admin=True)
    for path in (f"/admin/orders/{big}", f"/admin/products/{big}/edit", f"/admin/customers/{big}", f"/admin/invoices/{big}"):
        assert adm.get(path).status_code == 404, path
    assert anon.get(f"/?page={big}").status_code == 200
    _isolate()
    assert cust.get(f"/orders?page={big}").status_code == 200
    _isolate()
    assert adm.get(f"/admin/orders?page={big}").status_code == 200
    assert anon.get("/p/1").status_code == 200


# 32. 沙箱自助确认默认仅本机
def test_sandbox_remote_self_confirm_denied_by_default(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _checkout(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"})
    payment = Payment.query.first()
    assert app.config["SANDBOX_SELF_CONFIRM"] == ""
    remote = {"REMOTE_ADDR": "203.0.113.9"}
    page = client.get(f"/pay/crypto/{payment.checkout_token}", environ_base=remote)
    assert "测试模式".encode() in page.data
    assert client.post(f"/pay/crypto/{payment.checkout_token}", environ_base=remote).status_code == 403
    assert Payment.query.first().status != "paid"
    ok = client.post(f"/pay/crypto/{payment.checkout_token}", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert ok.status_code in {302, 303}
    assert Payment.query.first().status == "paid"


def test_sandbox_remote_card_confirm_denied_by_default(client):
    login(client, "li@chengxu.com", "User123!")
    order = _checkout(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "visa"})
    payment = Payment.query.first()
    resp = client.post(
        f"/pay/card/{payment.checkout_token}",
        data={"holder": "LI MING", "card_number": "4242424242424242", "exp": "12/30", "cvc": "123"},
        environ_base={"REMOTE_ADDR": "203.0.113.9"},
    )
    assert resp.status_code == 403
    assert Payment.query.first().status != "paid"


def test_sandbox_remote_allowed_when_explicitly_enabled(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _checkout(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "btc"})
    payment = Payment.query.first()
    app.config["SANDBOX_SELF_CONFIRM"] = "1"
    ok = client.post(f"/pay/crypto/{payment.checkout_token}", environ_base={"REMOTE_ADDR": "203.0.113.9"})
    assert ok.status_code in {302, 303}
    assert Payment.query.first().status == "paid"


# 46. 未签名回调
def test_unsigned_webhook_rejected_even_when_already_paid(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _checkout(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"})
    payment = Payment.query.first()
    secret = app.config["PAYMENT_WEBHOOK_SECRET"]
    signature = hmac.new(secret.encode(), payment.checkout_token.encode(), hashlib.sha256).hexdigest()
    payload = {"token": payment.checkout_token, "status": "confirmed", "tx_hash": "0xabc123"}
    unpaid_unsigned = client.post("/pay/webhook/usdt", json=payload)
    assert unpaid_unsigned.status_code == 400
    assert client.post("/pay/webhook/usdt", json=payload, headers={"X-Sandbox-Signature": signature}).status_code == 200
    assert Payment.query.first().status == "paid"
    paid_unsigned = client.post("/pay/webhook/usdt", json=payload)
    paid_bad = client.post("/pay/webhook/usdt", json=payload, headers={"X-Sandbox-Signature": "00"})
    assert paid_unsigned.status_code == 400
    assert paid_bad.status_code == 400
    assert paid_unsigned.get_json() == unpaid_unsigned.get_json()
    # 已签名的重复回调仍然幂等成功
    assert client.post("/pay/webhook/usdt", json=payload, headers={"X-Sandbox-Signature": signature}).status_code == 200


# 56. 演示密码不写入非交互输出
def test_demo_passwords_not_printed_when_not_tty(tmp_path, monkeypatch, capsys):
    from app import create_app
    from app.seed import seed_if_empty
    from tests.test_hardening import _fresh_config

    app = create_app(_fresh_config(tmp_path))
    with app.app_context():
        assert seed_if_empty()
        text = open(os.path.join(app.instance_path, "demo-credentials.txt"), encoding="utf-8").read()
    out = capsys.readouterr().out
    passwords = [line.split("\t")[2].strip() for line in text.splitlines() if line.count("\t") == 2]
    assert len(passwords) == 4
    for pw in passwords:
        assert pw not in out
