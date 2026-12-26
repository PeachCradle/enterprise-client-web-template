import hashlib
import hmac
import io

import pyotp
from PIL import Image

from sqlalchemy import text

from app.extensions import db
from app.models import Invoice, Order, Payment, Product, User
from tests.conftest import login


def _checkout(client):
    product = Product.query.filter_by(sku="NOTE-1").first()
    client.post("/cart/add", data={"product_id": product.id, "quantity": 1})
    client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
            "total_amount": "0.01",
        },
    )
    return Order.query.order_by(Order.id.desc()).first()


def test_password_is_argon2(app):
    user = User.query.filter_by(email="li@chengxu.com").first()
    assert user.password_hash.startswith("$argon2")


def test_login_lockout(client):
    for _ in range(5):
        client.post("/login", data={"email": "li@chengxu.com", "password": "wrong-password"})
    resp = client.post("/login", data={"email": "li@chengxu.com", "password": "User123!"}, follow_redirects=True)
    assert "登录失败次数过多".encode() in resp.data


def test_customer_cannot_read_others_order_or_invoice(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _checkout(client)
    client.post("/logout")

    other = User(email="zhao@chengxu.com", name="赵六", role="customer", phone="13600000000", address="广州市天河区体育西路 1 号")
    other.set_password("User123!")
    db.session.add(other)
    db.session.commit()

    login(client, "zhao@chengxu.com", "User123!")
    assert client.get(f"/orders/{order.id}").status_code == 404
    assert client.get(f"/orders/{order.id}/pay").status_code == 404
    assert client.post(f"/orders/{order.id}/cancel").status_code == 404


def test_checkout_ignores_client_total(client):
    login(client, "li@chengxu.com", "User123!")
    order = _checkout(client)
    assert float(order.total_amount) == 18.0


def test_webhook_rejects_bad_signature_and_is_idempotent(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _checkout(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"})
    payment = Payment.query.filter_by(order_id=order.id).first()
    bad = client.post(
        "/pay/webhook/usdt",
        json={"token": payment.checkout_token, "status": "confirmed", "tx_hash": "0xdead"},
        headers={"X-Sandbox-Signature": "00"},
    )
    assert bad.status_code == 400
    secret = app.config["PAYMENT_WEBHOOK_SECRET"]
    signature = hmac.new(secret.encode(), payment.checkout_token.encode(), hashlib.sha256).hexdigest()
    payload = {"token": payment.checkout_token, "status": "confirmed", "tx_hash": "0xabc123"}
    first = client.post("/pay/webhook/usdt", json=payload, headers={"X-Sandbox-Signature": signature})
    second = client.post("/pay/webhook/usdt", json=payload, headers={"X-Sandbox-Signature": signature})
    assert first.status_code == 200
    assert second.status_code == 200
    assert Payment.query.filter_by(order_id=order.id).first().status == "paid"
    assert Order.query.filter_by(id=order.id).first().payment_status == "paid"


def test_tax_id_encrypted_at_rest(client, app):
    login(client, "li@chengxu.com", "User123!")
    client.post(
        "/invoices/titles",
        data={"title_type": "company", "title": "澄明科技有限公司", "tax_id": "91310000MA1K0000X1"},
        follow_redirects=True,
    )
    raw = db.session.execute(text("select tax_id from invoice_titles")).scalar()
    assert raw.startswith("enc:")
    assert "91310000MA1K0000X1" not in raw


def test_admin_totp_required_when_enabled(client, app):
    admin = User.query.filter_by(email="admin@chengxu.com").first()
    secret = pyotp.random_base32()
    admin.totp_secret = secret
    admin.totp_enabled = True
    db.session.commit()
    resp = client.post("/admin/login", data={"email": "admin@chengxu.com", "password": "Admin123!"}, follow_redirects=False)
    assert resp.status_code in {302, 303}
    assert "/admin/2fa" in resp.headers["Location"]
    denied = client.get("/admin/")
    assert denied.status_code in {302, 403}
    code = pyotp.TOTP(secret).now()
    ok = client.post("/admin/2fa", data={"code": code}, follow_redirects=True)
    assert "今日概览".encode() in ok.data


def test_upload_rejects_non_image(client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    data = {
        "name": "测试商品",
        "sku": "SAFE-1",
        "category_id": "1",
        "price": "9.9",
        "stock": "3",
        "unit": "件",
        "low_stock_threshold": "1",
        "description": "x",
        "is_on_shelf": "y",
    }
    resp = client.post(
        "/admin/products/new",
        data={**data, "image": (io.BytesIO(b"not-an-image"), "hack.php.png")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert "不是有效图片".encode() in resp.data or "仅支持".encode() in resp.data


def test_security_headers(client):
    resp = client.get("/")
    assert "Content-Security-Policy" in resp.headers
    assert "style-src 'self'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert b'style="' not in resp.data


def test_payment_amount_tamper_rejected(client, app):
    login(client, "li@chengxu.com", "User123!")
    order = _checkout(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"})
    payment = Payment.query.filter_by(order_id=order.id).first()
    payment.amount = 0.01
    db.session.commit()
    resp = client.post(f"/pay/crypto/{payment.checkout_token}", follow_redirects=True)
    assert "金额不一致".encode() in resp.data
    assert Order.query.filter_by(id=order.id).first().payment_status == "unpaid"
