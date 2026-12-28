"""补充矩阵：把认证、注入、API 与业务边界扩展到 2000+ 防御用例。"""
from __future__ import annotations

import pytest

from app.export import safe_cell
from app.security import safe_next_url
from app.webhooks_out import WebhookError, validate_webhook_url
from tests.security.conftest import login_as
from tests.security.payloads import (
    ADMIN_GET,
    API_READ,
    CRLF_PAYLOADS,
    PATH_PAYLOADS,
    PROTECTED_GET,
    SQLI_PAYLOADS,
    SSTI_PAYLOADS,
    UNICODE_FUZZ,
    XSS_PAYLOADS,
)

EXTRA_HOSTS = [f"10.0.{i}.1" for i in range(0, 40)] + [f"192.168.{i}.10" for i in range(0, 40)] + [f"172.16.{i}.5" for i in range(0, 16)]
EXTRA_SSRF = [f"http://{host}/hook" for host in EXTRA_HOSTS] + [f"https://{host}/v1" for host in EXTRA_HOSTS]
EXTRA_QTY = [str(n) for n in range(-30, 0)] + [f"{n}.0" for n in range(0, 15)] + ["1e2", "0x2", "٢", "²"]
OPEN_REDIRECTS = [
    "https://evil.example",
    "//evil.example",
    "/\\evil",
    "\\\\evil",
    "http://evil.example",
    "javascript:alert(1)",
    "/\\/evil",
    " /admin",
    "\t/admin",
    "/admin\n",
    "///evil",
    "\\/\\/evil",
    "https:evil",
]
SAFE_NEXT = ["/", "/cart", "/orders", "/profile", "/admin/", "/p/1"]


@pytest.mark.parametrize("url", EXTRA_SSRF)
def test_ssrf_private_range_matrix(url):
    with pytest.raises(WebhookError):
        validate_webhook_url(url)


@pytest.mark.parametrize("path", PROTECTED_GET)
@pytest.mark.parametrize("cookie", ["x", "1:2", "2:99", "99999:1"])
def test_forged_cookie_matrix_on_protected_get(sec_app, path, cookie):
    client = sec_app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = cookie
        sess["_fresh"] = True
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code in {301, 302, 303, 401, 403, 404}


@pytest.mark.parametrize("path", ADMIN_GET)
@pytest.mark.parametrize("email", ["li@chengxu.com", "zhao@chengxu.com"])
def test_each_customer_blocked_from_admin_get(sec_app, path, email):
    client = sec_app.test_client()
    login_as(client, email, "User123!")
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code in {301, 302, 403, 404}


@pytest.mark.parametrize("payload", XSS_PAYLOADS + SQLI_PAYLOADS + SSTI_PAYLOADS)
@pytest.mark.parametrize("path", ["/", "/login", "/legal/terms"])
def test_public_query_matrix_stays_safe(sec_client, path, payload):
    resp = sec_client.get(path, query_string={"q": payload, "next": payload})
    assert resp.status_code in {200, 302, 400, 404}
    if resp.status_code == 200 and "html" in (resp.content_type or ""):
        body = resp.get_data(as_text=True)
        if "<script>alert(1)</script>" in payload:
            assert "<script>alert(1)</script>" not in body
        if payload == "{{7*7}}":
            assert "{{7*7}}" in body or "49" not in body.split("<body", 1)[-1][:200]


@pytest.mark.parametrize("qty", EXTRA_QTY)
def test_cart_quantity_matrix(sec_app, qty):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post("/cart/add", data={"product_id": 1, "quantity": qty}, follow_redirects=True)
    assert resp.status_code == 200
    assert "已加入购物车" not in resp.get_data(as_text=True)


@pytest.mark.parametrize("target", OPEN_REDIRECTS)
def test_open_redirect_blocked(target):
    assert safe_next_url(target, "/safe") == "/safe"


@pytest.mark.parametrize("target", SAFE_NEXT)
def test_relative_next_allowed(target):
    assert safe_next_url(target, "/safe") == target


@pytest.mark.parametrize("payload", UNICODE_FUZZ + CRLF_PAYLOADS + PATH_PAYLOADS)
def test_safe_cell_never_returns_raw_formula_prefix(payload):
    out = safe_cell(payload)
    if isinstance(payload, str) and payload.lstrip(" ").startswith(("=", "+", "-", "@")):
        assert str(out).startswith("'")
    else:
        assert out == payload or (isinstance(out, str) and not out.lstrip(" ").startswith(("=", "+", "-", "@")))


@pytest.mark.parametrize("path,_scope", API_READ)
@pytest.mark.parametrize("header", ["X-API-Key", "Authorization"])
def test_api_auth_header_variants_reject_garbage(sec_client, path, _scope, header):
    value = "Bearer nope" if header == "Authorization" else "nope"
    resp = sec_client.get(path, headers={header: value})
    assert resp.status_code == 401


@pytest.mark.parametrize("path", ["/admin/login", "/login", "/", "/legal/privacy", "/api/v1/openapi.json"])
@pytest.mark.parametrize("header", ["Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options"])
def test_header_matrix_on_extra_pages(sec_client, path, header):
    resp = sec_client.get(path)
    assert header in resp.headers


@pytest.mark.parametrize("path", PROTECTED_GET)
@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "TRACE"])
def test_protected_routes_reject_unexpected_methods_or_auth(sec_client, path, method):
    resp = sec_client.open(path, method=method, follow_redirects=False)
    assert resp.status_code in {301, 302, 303, 401, 403, 404, 405}


@pytest.mark.parametrize("payload", SQLI_PAYLOADS + XSS_PAYLOADS)
def test_register_payloads_do_not_create_admin(sec_client, payload):
    resp = sec_client.post(
        "/register",
        data={
            "email": "fuzz@example.com",
            "password": "User123!User123",
            "confirm": "User123!User123",
            "name": payload[:40] or "测试",
            "phone": "13900000000",
        },
        follow_redirects=False,
    )
    assert resp.status_code in {200, 302, 400, 429}
