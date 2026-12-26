import hashlib
import hmac

from app.models import Order, Payment, Product
from tests.conftest import login


def _place(client):
    login(client, "li@chengxu.com", "User123!")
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
    return Order.query.first()


def test_usdt_erc20_checkout_and_sandbox_pay(client):
    order = _place(client)
    resp = client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"}, follow_redirects=True)
    assert resp.status_code == 200
    assert "USDT (ERC20)".encode() in resp.data
    assert "以太坊".encode() in resp.data
    assert "请勿关闭".encode() in resp.data or "不要关闭".encode() in resp.data
    payment = Payment.query.filter_by(order_id=order.id).first()
    assert payment.network == "erc20"
    assert payment.pay_address.startswith("0x")
    assert payment.crypto_amount is not None
    paid = client.post(f"/pay/crypto/{payment.checkout_token}", follow_redirects=True)
    assert "已支付".encode() in paid.data
    payment = Payment.query.first()
    assert payment.status == "paid"
    assert payment.tx_hash.startswith("0x")
    assert Order.query.first().payment_status == "paid"


def test_btc_sandbox_pay(client):
    order = _place(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "btc"}, follow_redirects=True)
    payment = Payment.query.first()
    assert payment.method == "btc"
    assert payment.pay_address.startswith("bc1q")
    client.post(f"/pay/crypto/{payment.checkout_token}", follow_redirects=True)
    assert Payment.query.first().tx_hash.startswith("btc")


def test_visa_does_not_store_raw_card(client):
    order = _place(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "visa"}, follow_redirects=True)
    payment = Payment.query.first()
    resp = client.post(
        f"/pay/card/{payment.checkout_token}",
        data={"holder": "LI MING", "card_number": "4242424242424242", "exp": "12/30", "cvc": "123"},
        follow_redirects=True,
    )
    assert "已支付".encode() in resp.data
    payment = Payment.query.first()
    assert payment.card_last4 == "4242"
    assert payment.charge_id.startswith("ch_sandbox_")
    blob = (payment.raw_payload or "") + (payment.charge_id or "")
    assert "4242424242424242" not in blob
    assert "123" not in (payment.raw_payload or "")


def test_webhook_confirms_crypto(client, app):
    order = _place(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "usdt"})
    payment = Payment.query.first()
    secret = app.config["PAYMENT_WEBHOOK_SECRET"]
    signature = hmac.new(secret.encode(), payment.checkout_token.encode(), hashlib.sha256).hexdigest()
    resp = client.post(
        "/pay/webhook/usdt",
        json={"token": payment.checkout_token, "status": "confirmed", "tx_hash": "0xabc123"},
        headers={"X-Sandbox-Signature": signature},
    )
    assert resp.status_code == 200
    assert Payment.query.first().status == "paid"
    assert Payment.query.first().tx_hash == "0xabc123"


def test_admin_refund(client):
    order = _place(client)
    client.post(f"/orders/{order.id}/pay", data={"provider": "visa"})
    payment = Payment.query.first()
    client.post(
        f"/pay/card/{payment.checkout_token}",
        data={"holder": "LI MING", "card_number": "4242424242424242", "exp": "12/30", "cvc": "123"},
    )
    client.post("/logout")
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    resp = client.post(f"/admin/orders/{order.id}/refund", data={"reason": "客户取消采购"}, follow_redirects=True)
    assert resp.status_code == 200
    order = Order.query.first()
    assert order.payment_status == "refunded"
    assert Product.query.filter_by(sku="NOTE-1").first().stock == 5
