"""库存调整：支持「设为」与「增减」，并且校验失败时要有可见提示。"""
from __future__ import annotations

from app.extensions import db
from app.models import Product, StockMovement
from tests.conftest import login


def _product():
    return Product.query.filter_by(sku="NOTE-1").first()


def _adjust(client, **data):
    return client.post(f"/admin/inventory/{_product().id}/adjust", data=data, follow_redirects=True)


def test_inventory_page_offers_set_and_delta(client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    html = client.get("/admin/inventory").get_data(as_text=True)
    assert 'name="mode"' in html
    assert 'value="set"' in html
    assert "check-inline" in html


def test_set_mode_sets_absolute_stock(client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    assert _product().stock == 5
    resp = _adjust(client, mode="set", delta="15")
    assert "库存已设为 15" in resp.get_data(as_text=True)
    db.session.expire_all()
    assert _product().stock == 15
    mv = StockMovement.query.order_by(StockMovement.id.desc()).first()
    assert mv.delta == 10 and mv.stock_after == 15


def test_set_mode_same_value_is_noop(client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    resp = _adjust(client, mode="set", delta="5")
    assert "没有变化" in resp.get_data(as_text=True)
    db.session.expire_all()
    assert _product().stock == 5


def test_set_mode_rejects_negative(client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    resp = _adjust(client, mode="set", delta="-1")
    assert "不能小于 0" in resp.get_data(as_text=True)
    db.session.expire_all()
    assert _product().stock == 5


def test_delta_mode_still_adds(client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    resp = _adjust(client, mode="delta", delta="3")
    assert "由 5 变为 8" in resp.get_data(as_text=True)
    db.session.expire_all()
    assert _product().stock == 8
    # 旧页面不带 mode 时仍按增减处理
    _adjust(client, delta="-2")
    db.session.expire_all()
    assert _product().stock == 6


def test_invalid_adjust_shows_error(client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    resp = _adjust(client, mode="set", delta="")
    assert "调整数量无效" in resp.get_data(as_text=True)
    db.session.expire_all()
    assert _product().stock == 5


def test_product_edit_validation_error_is_shown(client):
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    p = _product()
    resp = client.post(
        f"/admin/products/{p.id}/edit",
        data={
            "name": p.name,
            "sku": p.sku,
            "category_id": str(p.category_id),
            "price": "abc",
            "stock": str(p.stock),
            "unit": p.unit,
            "low_stock_threshold": str(p.low_stock_threshold),
        },
    )
    assert resp.status_code == 200
    assert "单价" in resp.get_data(as_text=True) and 'class="flash error"' in resp.get_data(as_text=True)
