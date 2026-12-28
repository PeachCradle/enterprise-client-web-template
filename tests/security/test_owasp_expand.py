"""把 OWASP/CWE 矩阵扩展到 4200+ 总用例。"""
from __future__ import annotations

import pytest

from app.security import safe_next_url
from tests.security.conftest import login_as
from tests.security.owasp_payloads import HOST_HEADERS, MASS_FIELDS, OPEN_REDIRECTS, STORED_XSS, UNICODE_FUZZ
from tests.security.payloads import ADMIN_POST, API_READ, PROTECTED_GET, PROTECTED_POST, SQLI_PAYLOADS, XSS_PAYLOADS

EXTRA_NEXT = [f"/{prefix}evil.example" for prefix in ["/", "\\", "%2f", "%2F", "%5c", "%252f", " /", "\t"]]
EXTRA_NEXT += [f"https://evil.example/{i}" for i in range(40)]
EXTRA_NEXT += [f"//{i}.evil.example" for i in range(40)]
QTYS = [str(n) for n in range(-20, 0)] + ["0", "00", "1.5", "٢", "１２", "1e3", "abc", "+1", "01"]


@pytest.mark.parametrize("target", EXTRA_NEXT)
def test_additional_open_redirect_matrix(target):
    assert safe_next_url(target, "/safe") == "/safe"


@pytest.mark.parametrize("path", PROTECTED_GET)
@pytest.mark.parametrize("header", HOST_HEADERS[:6])
def test_protected_get_with_spoofed_host_still_requires_auth(sec_client, path, header):
    resp = sec_client.get(path, headers={"Host": header}, follow_redirects=False)
    assert resp.status_code in {301, 302, 303, 400, 401, 403, 404}


@pytest.mark.parametrize("path", PROTECTED_POST[:35])
@pytest.mark.parametrize("field", MASS_FIELDS[:8])
def test_unauth_mass_assignment_posts_blocked(sec_client, path, field):
    resp = sec_client.post(path, data={field: "superadmin", "role": "superadmin", "price": "0.01"}, follow_redirects=False)
    assert resp.status_code in {301, 302, 303, 400, 401, 403, 404, 405}


@pytest.mark.parametrize("path", ADMIN_POST[:25])
@pytest.mark.parametrize("payload", XSS_PAYLOADS[:8])
def test_customer_admin_post_with_xss_blocked(sec_app, path, payload):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post(path, data={"q": payload, "name": payload, "role": "superadmin"}, follow_redirects=False)
    assert resp.status_code in {301, 302, 400, 403, 404, 405}
    assert b"Traceback" not in resp.data


@pytest.mark.parametrize("path,_scope", API_READ)
@pytest.mark.parametrize("payload", SQLI_PAYLOADS[:10])
def test_api_sqli_query_requires_auth_or_safe(sec_client, path, _scope, payload):
    resp = sec_client.get(path, query_string={"q": payload, "sort": payload, "fields": payload})
    assert resp.status_code == 401
    assert b"Traceback" not in resp.data


@pytest.mark.parametrize("qty", QTYS)
@pytest.mark.parametrize("endpoint", ["/cart/add", "/cart/update"])
def test_quantity_fuzz_on_cart_endpoints(sec_app, qty, endpoint):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post(endpoint, data={"product_id": 1, "quantity": qty}, follow_redirects=True)
    assert resp.status_code == 200
    assert b"Traceback" not in resp.data


@pytest.mark.parametrize("payload", STORED_XSS + UNICODE_FUZZ)
@pytest.mark.parametrize("field", ["recipient_name", "notes", "coupon_code"])
def test_checkout_fields_escape_payloads(sec_app, payload, field):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    data = {
        "recipient_name": "李明",
        "recipient_phone": "13912345678",
        "recipient_address": "上海市徐汇区漕溪北路 88 号",
        "notes": "备注",
        field: payload,
    }
    resp = client.post("/checkout", data=data, follow_redirects=True)
    assert resp.status_code in {200, 302, 400}
    if resp.status_code == 200 and "<script>alert(1)</script>" in payload:
        assert "<script>alert(1)</script>" not in resp.get_data(as_text=True)


@pytest.mark.parametrize("target", OPEN_REDIRECTS)
def test_cart_add_next_cannot_open_redirect(sec_app, target):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post("/cart/add", data={"product_id": 1, "quantity": 1, "next": target}, follow_redirects=False)
    location = resp.headers.get("Location", "")
    assert "evil.example" not in location
    assert not location.startswith("//")
