from app.models import Order, Product
from tests.conftest import login


def test_customer_can_order_and_stock_deducts(client, app):
    login(client, "li@chengxu.com", "User123!")
    product = Product.query.filter_by(sku="NOTE-1").first()
    client.post("/cart/add", data={"product_id": product.id, "quantity": 2}, follow_redirects=True)
    resp = client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
            "notes": "工作日送达",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    order = Order.query.first()
    assert order is not None
    assert order.payment_status == "unpaid"
    db_product = Product.query.filter_by(sku="NOTE-1").first()
    assert db_product.stock == 3


def test_cannot_order_over_stock(client):
    login(client, "li@chengxu.com", "User123!")
    product = Product.query.filter_by(sku="NOTE-1").first()
    resp = client.post("/cart/add", data={"product_id": product.id, "quantity": 9}, follow_redirects=True)
    assert "库存不足".encode() in resp.data


def test_customer_cannot_access_admin(client):
    login(client, "li@chengxu.com", "User123!")
    resp = client.get("/admin/")
    assert resp.status_code == 403


def test_admin_status_requires_payment(client, app):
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
    order = Order.query.first()
    client.post("/logout")
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    resp = client.post(f"/admin/orders/{order.id}", data={"status": "confirmed"}, follow_redirects=True)
    assert "尚未支付".encode() in resp.data
    order = Order.query.first()
    assert order.status == "pending"


def test_cancel_restores_stock(client):
    login(client, "li@chengxu.com", "User123!")
    product = Product.query.filter_by(sku="NOTE-1").first()
    client.post("/cart/add", data={"product_id": product.id, "quantity": 2})
    client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
        },
    )
    order = Order.query.first()
    client.post(f"/orders/{order.id}/cancel", follow_redirects=True)
    assert Product.query.filter_by(sku="NOTE-1").first().stock == 5
    assert Order.query.first().status == "cancelled"
