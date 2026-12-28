"""模块级应用夹具：安全套件复用同一内存库，避免 2000+ 用例反复启动应用。"""
from __future__ import annotations

import pytest

from app import create_app
from app.config import TestConfig
from app.constants import ROLE_ADMIN, ROLE_CUSTOMER, ROLE_SUPERADMIN
from app.extensions import db
from app.models import Category, Product, User
from app.models_v7 import ShippingAddress, SupportTicket


class CsrfOnConfig(TestConfig):
    WTF_CSRF_ENABLED = True


def _seed(application):
    cat = Category(name="文具", slug="stationery", is_active=True)
    db.session.add(cat)
    db.session.flush()
    product = Product(
        category_id=cat.id,
        name="会议记录本",
        slug="note",
        sku="NOTE-1",
        price=18,
        stock=50,
        unit="本",
        is_on_shelf=True,
        low_stock_threshold=2,
    )
    customer = User(
        email="li@chengxu.com",
        name="李明",
        role=ROLE_CUSTOMER,
        phone="13912345678",
        address="上海市徐汇区漕溪北路 88 号",
    )
    customer.set_password("User123!")
    other = User(
        email="zhao@chengxu.com",
        name="赵六",
        role=ROLE_CUSTOMER,
        phone="13600000000",
        address="广州市天河区体育西路 1 号",
    )
    other.set_password("User123!")
    admin = User(email="admin@chengxu.com", name="管理员", role=ROLE_SUPERADMIN)
    admin.set_password("Admin123!")
    ops = User(email="ops@chengxu.com", name="运营", role=ROLE_ADMIN)
    ops.set_password("Admin123!")
    db.session.add_all([product, customer, other, admin, ops])
    db.session.commit()
    db.session.add(
        ShippingAddress(
            user_id=other.id,
            recipient_name="赵六",
            phone="13600000000",
            address="广州市天河区体育西路 1 号",
            is_default=True,
        )
    )
    db.session.commit()


@pytest.fixture(scope="module")
def sec_app():
    application = create_app(TestConfig)

    @application.before_request
    def _reset_cached_login():
        from flask import g

        g.pop("_login_user", None)
        g.pop("_feature_flags", None)
        g.pop("_site_settings", None)

    with application.app_context():
        db.create_all()
        _seed(application)
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def sec_client(sec_app):
    with sec_app.app_context():
        from app.models import LoginThrottle

        LoginThrottle.query.delete()
        db.session.commit()
    return sec_app.test_client()


@pytest.fixture(scope="module")
def csrf_app():
    application = create_app(CsrfOnConfig)

    @application.before_request
    def _reset_cached_login():
        from flask import g

        g.pop("_login_user", None)
        g.pop("_feature_flags", None)

    with application.app_context():
        db.create_all()
        _seed(application)
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def csrf_client(csrf_app):
    return csrf_app.test_client()


def login_as(client, email, password, admin=False):
    path = "/admin/login" if admin else "/login"
    return client.post(path, data={"email": email, "password": password}, follow_redirects=True)


def sign_in_user(client, user):
    from flask import g

    g.pop("_login_user", None)
    with client.session_transaction() as sess:
        sess["_user_id"] = user.get_id()
        sess["_fresh"] = True
    return user
