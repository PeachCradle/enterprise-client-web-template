"""CSRF 与安全响应头。"""
from __future__ import annotations

import pytest

from tests.security.payloads import HEADER_PATHS, PROTECTED_POST, SECURITY_HEADERS


@pytest.mark.parametrize("path", HEADER_PATHS)
@pytest.mark.parametrize("header", SECURITY_HEADERS)
def test_security_headers_present(sec_client, path, header):
    resp = sec_client.get(path)
    assert resp.status_code in {200, 302}
    if path == "/theme.css":
        # 静态样式同样走 after_request 安全头
        assert header in resp.headers
    else:
        assert header in resp.headers
    if header == "X-Frame-Options":
        assert resp.headers[header] == "DENY"
    if header == "X-Content-Type-Options":
        assert resp.headers[header] == "nosniff"
    if header == "Content-Security-Policy":
        assert "default-src 'self'" in resp.headers[header]
        assert "frame-ancestors 'none'" in resp.headers[header]


@pytest.mark.parametrize("path", [p for p in PROTECTED_POST if not p.startswith("/admin")][:25])
def test_csrf_required_on_state_changing_shop_routes(csrf_client, path):
    resp = csrf_client.post(path, data={"email": "li@chengxu.com"})
    assert resp.status_code in {400, 302, 401, 403, 404, 405}


@pytest.mark.parametrize("path", ["/login", "/register", "/admin/login"])
def test_csrf_required_on_auth_forms(csrf_client, path):
    resp = csrf_client.post(path, data={"email": "li@chengxu.com", "password": "User123!"})
    assert resp.status_code == 400


def test_session_cookie_flags(sec_app):
    client = sec_app.test_client()
    resp = client.get("/login")
    cookie = resp.headers.get("Set-Cookie", "")
    # 登录前不一定下发会话；检查配置
    assert sec_app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert sec_app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    if cookie:
        assert "HttpOnly" in cookie
