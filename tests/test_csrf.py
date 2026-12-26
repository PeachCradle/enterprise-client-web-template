from app import create_app
from app.config import TestConfig


class CsrfConfig(TestConfig):
    WTF_CSRF_ENABLED = True


def test_login_requires_csrf():
    app = create_app(CsrfConfig)
    client = app.test_client()
    resp = client.post("/login", data={"email": "li@chengxu.com", "password": "User123!"})
    assert resp.status_code == 400
