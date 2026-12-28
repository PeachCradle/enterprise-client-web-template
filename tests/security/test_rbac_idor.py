"""RBAC / ABAC 与水平、垂直越权。"""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.extensions import db
from app.models import Order, Product, User
from app.models_v7 import AbacRule, Role, RolePermission, SupportTicket, UserRole
from app.rbac import has_permission
from app.services import add_to_cart, place_order
from app.tickets import create_ticket
from tests.security.conftest import login_as
from tests.security.payloads import ADMIN_GET, ADMIN_POST


@pytest.mark.parametrize("path", ADMIN_GET)
def test_customer_cannot_open_admin_get(sec_app, path):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code in {301, 302, 403, 404}


@pytest.mark.parametrize("path", ADMIN_POST)
def test_customer_cannot_post_admin(sec_app, path):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post(path, data={}, follow_redirects=False)
    assert resp.status_code in {301, 302, 400, 403, 404, 405}


@pytest.mark.parametrize("path", ["/admin/settings", "/admin/staff", "/admin/rbac", "/admin/platform/flags"])
def test_ops_cannot_access_superadmin_pages(sec_app, path):
    client = sec_app.test_client()
    login_as(client, "ops@chengxu.com", "Admin123!", admin=True)
    method = client.get if not path.endswith("flags") else client.post
    resp = method(path, follow_redirects=False)
    assert resp.status_code in {301, 302, 403, 404, 405}


def _ensure_other_order(sec_app):
    with sec_app.app_context():
        other = User.query.filter_by(email="zhao@chengxu.com").one()
        product = Product.query.filter_by(sku="NOTE-1").one()
        existing = Order.query.filter_by(user_id=other.id).first()
        if existing:
            return existing.id
        add_to_cart(other, product.id, 1)
        order = place_order(other, "赵六", "13600000000", "广州市天河区体育西路 1 号")
        return order.id


@pytest.mark.parametrize("suffix", ["", "/pay", "/cancel", "/invoice", "/reorder"])
def test_customer_cannot_access_others_order(sec_app, suffix):
    order_id = _ensure_other_order(sec_app)
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    path = f"/orders/{order_id}{suffix}"
    if suffix in {"/cancel", "/reorder"}:
        resp = client.post(path, follow_redirects=False)
    else:
        resp = client.get(path, follow_redirects=False)
    assert resp.status_code in {301, 302, 403, 404, 405}


def test_customer_cannot_read_others_ticket(sec_app):
    with sec_app.app_context():
        other = User.query.filter_by(email="zhao@chengxu.com").one()
        ticket = SupportTicket.query.filter_by(user_id=other.id).first()
        if ticket is None:
            ticket = create_ticket(other, "别人的工单", "不可见")
        ticket_id = ticket.id
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    assert client.get(f"/tickets/{ticket_id}", follow_redirects=False).status_code in {403, 404}
    assert client.post(f"/tickets/{ticket_id}", data={"body": "越权回复"}, follow_redirects=False).status_code in {403, 404}


def test_custom_role_cannot_bypass_missing_permission(sec_app):
    with sec_app.app_context():
        ops = User.query.filter_by(email="ops@chengxu.com").one()
        role = Role.query.filter_by(slug="sec-reader").first()
        if role is None:
            role = Role(name="安全只读", slug="sec-reader")
            db.session.add(role)
            db.session.flush()
            db.session.add(RolePermission(role_id=role.id, permission="orders.read"))
            db.session.add(UserRole(user_id=ops.id, role_id=role.id))
            db.session.commit()
        assert has_permission(ops, "orders.read") is True
        assert has_permission(ops, "orders.refund") is False
        assert has_permission(ops, "settings.write") is False


@pytest.mark.parametrize("amount,allowed", [(Decimal("1.00"), True), (Decimal("9.99"), True), (Decimal("10.00"), True), (Decimal("10.01"), False), (Decimal("99.00"), False)])
def test_abac_amount_cap(sec_app, amount, allowed):
    with sec_app.app_context():
        if AbacRule.query.filter_by(name="sec-amount").first() is None:
            db.session.add(AbacRule(name="sec-amount", permission="orders.refund", max_amount=Decimal("10.00"), is_active=True))
            db.session.commit()
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        assert has_permission(admin, "orders.refund", amount=amount) is allowed


@pytest.mark.parametrize("department,allowed", [("财务", True), ("仓储", False), ("", False)])
def test_abac_department_rule(sec_app, department, allowed):
    with sec_app.app_context():
        rule = AbacRule.query.filter_by(name="sec-dept").first()
        if rule is None:
            db.session.add(AbacRule(name="sec-dept", permission="customers.export", department="财务", is_active=True))
            db.session.commit()
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        admin.department = department
        db.session.commit()
        assert has_permission(admin, "customers.export") is allowed
        admin.department = ""
        db.session.commit()
        # 清掉部门规则，避免影响其他用例
        AbacRule.query.filter_by(name="sec-dept").delete()
        db.session.commit()
