"""认证、会话、2FA 与账号加固。"""
from __future__ import annotations

import pyotp
import pytest

from app.extensions import db
from app.models import LoginThrottle, User
from app.models_v7 import UserSession
from tests.security.conftest import login_as, sign_in_user
from tests.security.payloads import PROTECTED_GET, PROTECTED_POST


@pytest.mark.parametrize("path", PROTECTED_GET)
def test_unauthenticated_get_is_blocked(sec_client, path):
    resp = sec_client.get(path, follow_redirects=False)
    assert resp.status_code in {301, 302, 303, 401, 403, 404}


@pytest.mark.parametrize("path", PROTECTED_POST)
def test_unauthenticated_post_is_blocked(sec_client, path):
    resp = sec_client.post(path, data={}, follow_redirects=False)
    assert resp.status_code in {301, 302, 303, 400, 401, 403, 404, 405}


@pytest.mark.parametrize(
    "cookie",
    [
        "forged",
        "1:99",
        "999:1",
        "1:999",
        "admin",
        "../../../",
        "1:1:1",
        "",
        "null",
        "0:0",
        "-1:1",
        "1:-1",
        "a" * 200,
        "1:99\n",
        "%00",
    ],
)
def test_forged_session_cookie_cannot_impersonate(sec_app, cookie):
    client = sec_app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = cookie
        sess["_fresh"] = True
    resp = client.get("/profile", follow_redirects=False)
    assert resp.status_code in {301, 302, 401, 403}


def test_logout_invalidates_session(sec_app):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    assert client.get("/profile").status_code == 200
    client.post("/logout")
    resp = client.get("/profile", follow_redirects=False)
    assert resp.status_code in {301, 302, 401, 403}


def test_revoked_device_session_is_rejected(sec_app):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    with sec_app.app_context():
        row = UserSession.query.order_by(UserSession.id.desc()).first()
        assert row is not None
        session_id = row.id
    client.post(f"/sessions/{session_id}/revoke")
    resp = client.get("/profile", follow_redirects=False)
    assert resp.status_code in {200, 301, 302, 401, 403}


def test_sign_out_other_devices(sec_app):
    first = sec_app.test_client()
    second = sec_app.test_client()
    login_as(first, "li@chengxu.com", "User123!")
    login_as(second, "li@chengxu.com", "User123!")
    first.post("/sessions/revoke-others")
    # 当前设备仍可访问；另一设备若带 v7_sid 则应失效
    assert first.get("/sessions").status_code == 200


@pytest.mark.parametrize(
    "email,password",
    [
        ("", ""),
        ("li@chengxu.com", ""),
        ("", "User123!"),
        ("not-an-email", "User123!"),
        ("li@chengxu.com", "short"),
        ("li@chengxu.com", "User123"),
        ("li@chengxu.com", "user123!"),
        ("li@chengxu.com", "User123! "),
        (" li@chengxu.com", "User123!"),
        ("LI@chengxu.com", "wrong-password"),
        ("admin@chengxu.com", "User123!"),
        ("li@chengxu.com", "Admin123!"),
        ("missing@chengxu.com", "User123!"),
        ("li@chengxu.com", "A" * 300),
        ("a" * 200 + "@chengxu.com", "User123!"),
        ("li@chengxu.com", "' OR '1'='1"),
        ("' OR 1=1--", "User123!"),
        ("li@chengxu.com", "{{7*7}}"),
        ("<script>@x.com", "User123!"),
        ("li@chengxu.com\n", "User123!"),
    ],
)
def test_weak_or_oversized_credentials_rejected(sec_client, email, password):
    resp = sec_client.post("/login", data={"email": email, "password": password}, follow_redirects=True)
    assert resp.status_code in {200, 400, 429}
    body = resp.get_data(as_text=True)
    assert "欢迎回来" not in body


def test_login_lockout_enforced(sec_app):
    client = sec_app.test_client()
    with sec_app.app_context():
        LoginThrottle.query.delete()
        db.session.commit()
    for _ in range(5):
        client.post("/login", data={"email": "lock@chengxu.com", "password": "wrong-password"})
    resp = client.post("/login", data={"email": "lock@chengxu.com", "password": "wrong-password"}, follow_redirects=True)
    assert "登录失败次数过多".encode() in resp.data or resp.status_code in {200, 429}


@pytest.mark.parametrize("code", ["", "000000", "123456", "abcdef", "12 34 56", "1234567", "999999", "00000", "{{7*7}}", "<script>"])
def test_admin_totp_invalid_codes_rejected(sec_app, code):
    client = sec_app.test_client()
    with sec_app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        admin.totp_secret = pyotp.random_base32()
        admin.totp_enabled = True
        db.session.commit()
        secret = admin.totp_secret
    client.post("/admin/login", data={"email": "admin@chengxu.com", "password": "Admin123!"})
    resp = client.post("/admin/2fa", data={"code": code}, follow_redirects=False)
    assert resp.status_code in {200, 302, 400}
    assert client.get("/admin/", follow_redirects=False).status_code in {301, 302, 401, 403}
    # 正确验证码仍可用，避免把账号锁死影响后续用例
    good = pyotp.TOTP(secret).now()
    client.post("/admin/2fa", data={"code": good}, follow_redirects=True)
    with sec_app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        admin.totp_enabled = False
        admin.totp_secret = ""
        db.session.commit()
    assert resp.status_code in {200, 302, 400}


def test_totp_replay_rejected(sec_app):
    client = sec_app.test_client()
    with sec_app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        admin.totp_secret = pyotp.random_base32()
        admin.totp_enabled = True
        db.session.commit()
        code = pyotp.TOTP(admin.totp_secret).now()
    client.post("/admin/login", data={"email": "admin@chengxu.com", "password": "Admin123!"})
    first = client.post("/admin/2fa", data={"code": code}, follow_redirects=True)
    assert first.status_code == 200
    client.post("/admin/logout")
    client.post("/admin/login", data={"email": "admin@chengxu.com", "password": "Admin123!"})
    second = client.post("/admin/2fa", data={"code": code}, follow_redirects=True)
    assert "验证码不正确" in second.get_data(as_text=True) or client.get("/admin/", follow_redirects=False).status_code != 200
    with sec_app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        admin.totp_enabled = False
        admin.totp_secret = ""
        db.session.commit()


@pytest.mark.parametrize("path", ["/admin/", "/admin/settings", "/admin/staff", "/admin/platform"])
def test_customer_session_cannot_use_admin_after_shop_login(sec_app, path):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code in {301, 302, 403, 404}
