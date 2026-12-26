import pytest

from app import create_app
from app.config import TestConfig
from app.constants import ROLE_ADMIN, ROLE_CUSTOMER, ROLE_SUPERADMIN
from app.extensions import db
from app.models import Category, Product, User


@pytest.fixture()
def app():
    application = create_app(TestConfig)
    with application.app_context():
        db.create_all()
        cat = Category(name="文具", slug="stationery", is_active=True)
        db.session.add(cat)
        db.session.flush()
        product = Product(
            category_id=cat.id,
            name="会议记录本",
            slug="note",
            sku="NOTE-1",
            price=18,
            stock=5,
            unit="本",
            is_on_shelf=True,
            low_stock_threshold=2,
        )
        customer = User(email="li@chengxu.com", name="李明", role=ROLE_CUSTOMER, phone="13912345678", address="上海市徐汇区漕溪北路 88 号")
        customer.set_password("User123!")
        admin = User(email="admin@chengxu.com", name="管理员", role=ROLE_SUPERADMIN)
        admin.set_password("Admin123!")
        ops = User(email="ops@chengxu.com", name="运营", role=ROLE_ADMIN)
        ops.set_password("Admin123!")
        db.session.add_all([product, customer, admin, ops])
        db.session.commit()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def login(client, email, password, admin=False):
    path = "/admin/login" if admin else "/login"
    return client.post(path, data={"email": email, "password": password}, follow_redirects=True)
