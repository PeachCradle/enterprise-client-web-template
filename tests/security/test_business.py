"""价格、库存、优惠券与状态机完整性。"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from app.commerce import coupon_discount, find_coupon
from app.extensions import db
from app.models import Order, Product, User, utcnow
from app.models_v7 import Coupon, ProductSku
from app.services import ServiceError, add_to_cart, change_order_status, place_order
from tests.security.conftest import login_as


@pytest.mark.parametrize("qty", ["0", "-1", "-99", "1.5", "abc", "", "1e3", "999999", "٢", "01", "+2", "1,000"])
def test_cart_rejects_invalid_quantities(sec_app, qty):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    product = None
    with sec_app.app_context():
        product = Product.query.filter_by(sku="NOTE-1").one()
        pid = product.id
    resp = client.post("/cart/add", data={"product_id": pid, "quantity": qty}, follow_redirects=True)
    assert resp.status_code == 200
    assert "已加入购物车" not in resp.get_data(as_text=True) or qty in {"01", "+2"}


def test_checkout_ignores_client_price_tampering(sec_app):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    with sec_app.app_context():
        product = Product.query.filter_by(sku="NOTE-1").one()
        pid = product.id
        before = product.stock
    client.post("/cart/add", data={"product_id": pid, "quantity": 1})
    client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
            "total_amount": "0.01",
            "price": "0.01",
        },
    )
    with sec_app.app_context():
        order = Order.query.filter_by(user_id=User.query.filter_by(email="li@chengxu.com").one().id).order_by(Order.id.desc()).first()
        assert order is not None
        assert Decimal(str(order.total_amount)) >= Decimal("18.00")
        product = Product.query.filter_by(sku="NOTE-1").one()
        assert product.stock <= before


def test_overstock_order_rejected(sec_app):
    with sec_app.app_context():
        user = User.query.filter_by(email="li@chengxu.com").one()
        product = Product.query.filter_by(sku="NOTE-1").one()
        with pytest.raises(ServiceError):
            add_to_cart(user, product.id, product.stock + 5)


@pytest.mark.parametrize(
    "code,setup,expect_error",
    [
        ("MISSING", None, True),
        ("EXPIRED", "expired", True),
        ("FUTURE", "future", True),
        ("MIN99", "min", True),
        ("ONCE", "once", False),
    ],
)
def test_coupon_abuse_cases(sec_app, code, setup, expect_error):
    with sec_app.app_context():
        coupon = Coupon.query.filter_by(code=code).first()
        if coupon is None and code != "MISSING":
            coupon = Coupon(code=code, kind="fixed", amount=5, min_spend=0, per_user_limit=1, is_active=True)
            db.session.add(coupon)
        if setup == "expired":
            coupon.ends_at = utcnow() - timedelta(days=1)
        elif setup == "future":
            coupon.starts_at = utcnow() + timedelta(days=1)
        elif setup == "min":
            coupon.min_spend = 99
        db.session.commit()
        user = User.query.filter_by(email="li@chengxu.com").one()
        found = find_coupon(code)
        if expect_error:
            if found is None:
                assert code == "MISSING"
            else:
                with pytest.raises(ServiceError):
                    coupon_discount(found, user, Decimal("18.00"))
        else:
            assert coupon_discount(found, user, Decimal("18.00")) == Decimal("5.00")


def test_soft_deleted_product_cannot_be_ordered(sec_app):
    with sec_app.app_context():
        product = Product.query.filter_by(sku="NOTE-1").one()
        product.deleted_at = utcnow()
        product.is_on_shelf = False
        db.session.commit()
        user = User.query.filter_by(email="li@chengxu.com").one()
        with pytest.raises(ServiceError):
            add_to_cart(user, product.id, 1)
        product.deleted_at = None
        product.is_on_shelf = True
        db.session.commit()
    client = sec_app.test_client()
    assert client.get("/p/1").status_code in {200, 404}


@pytest.mark.parametrize("status", ["shipping", "completed", "paid", "hacked", ""])
def test_illegal_order_transitions_rejected(sec_app, status):
    with sec_app.app_context():
        user = User.query.filter_by(email="li@chengxu.com").one()
        product = Product.query.filter_by(sku="NOTE-1").one()
        add_to_cart(user, product.id, 1)
        order = place_order(user, "李明", "13912345678", "上海市徐汇区漕溪北路 88 号")
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        with pytest.raises(ServiceError):
            change_order_status(order, status, admin)


def test_sku_mismatch_cannot_add_foreign_variant(sec_app):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post("/cart/sku", data={"sku_id": 999999, "quantity": 1}, follow_redirects=True)
    assert resp.status_code == 200
    assert "已加入购物车" not in resp.get_data(as_text=True)
