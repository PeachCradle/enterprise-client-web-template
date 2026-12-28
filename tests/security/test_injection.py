"""注入、XSS、SSTI、CRLF、路径穿越与 CSV 公式防护。"""
from __future__ import annotations

import pytest

from app.commerce import parse_bulk_csv
from app.export import safe_cell
from app.security import safe_next_url
from tests.security.conftest import login_as
from tests.security.payloads import (
    CRLF_PAYLOADS,
    CSV_FORMULAS,
    PATH_PAYLOADS,
    SQLI_PAYLOADS,
    SSTI_PAYLOADS,
    UNICODE_FUZZ,
    XSS_PAYLOADS,
)

SEARCH_PATHS = ["/", "/admin/products", "/admin/orders", "/admin/customers", "/admin/inventory"]
ALL_INJECT = XSS_PAYLOADS + SQLI_PAYLOADS + SSTI_PAYLOADS + UNICODE_FUZZ


@pytest.mark.parametrize("payload", ALL_INJECT)
@pytest.mark.parametrize("path", ["/", "/login"])
def test_reflected_payloads_are_escaped_on_public_pages(sec_client, path, payload):
    resp = sec_client.get(path, query_string={"q": payload, "next": payload})
    assert resp.status_code in {200, 302, 400}
    if resp.status_code == 200 and "html" in (resp.content_type or ""):
        body = resp.get_data(as_text=True)
        if "<script>alert(1)</script>" in payload:
            assert "<script>alert(1)</script>" not in body
        if payload == "{{7*7}}":
            assert "49" not in body or "{{7*7}}" in body or "&#" in body


@pytest.mark.parametrize("payload", XSS_PAYLOADS + SQLI_PAYLOADS)
def test_admin_search_payloads_do_not_break(sec_app, payload):
    client = sec_app.test_client()
    login_as(client, "admin@chengxu.com", "Admin123!", admin=True)
    for path in SEARCH_PATHS[1:]:
        resp = client.get(path, query_string={"q": payload})
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        if "<script>alert(1)</script>" in payload:
            assert "<script>alert(1)</script>" not in body


@pytest.mark.parametrize("payload", XSS_PAYLOADS + SSTI_PAYLOADS + UNICODE_FUZZ)
def test_checkout_and_ticket_payloads_are_handled(sec_app, payload):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post(
        "/tickets",
        data={"subject": payload[:80] or "标题", "body": payload or "内容说明"},
        follow_redirects=True,
    )
    assert resp.status_code in {200, 302, 400}
    if "<script>alert(1)</script>" in payload:
        followed = client.get("/tickets")
        assert "<script>alert(1)</script>" not in followed.get_data(as_text=True)


@pytest.mark.parametrize("payload", XSS_PAYLOADS + UNICODE_FUZZ)
def test_address_and_coupon_payloads(sec_app, payload):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post(
        "/addresses",
        data={"recipient_name": payload[:40] or "李明", "phone": "13912345678", "address": (payload or "地址") + "详细地址"},
        follow_redirects=True,
    )
    assert resp.status_code in {200, 302, 400}
    if "<script>alert(1)</script>" in payload:
        assert "<script>alert(1)</script>" not in resp.get_data(as_text=True)
    preview = client.post("/checkout/coupon-preview", data={"code": payload[:40]})
    assert preview.status_code in {200, 400}


@pytest.mark.parametrize("payload", CRLF_PAYLOADS)
def test_crlf_does_not_inject_headers(sec_client, payload):
    resp = sec_client.get("/", query_string={"q": payload})
    assert resp.status_code == 200
    assert "X-Injected" not in resp.headers
    nxt = safe_next_url(payload, "/safe")
    assert nxt == "/safe" or (nxt.startswith("/") and "\n" not in nxt and "\r" not in nxt)


@pytest.mark.parametrize("payload", PATH_PAYLOADS)
def test_invoice_download_rejects_path_traversal(sec_app, payload):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.get(f"/invoices/{payload}/download")
    assert resp.status_code in {404, 405}
    admin = sec_app.test_client()
    login_as(admin, "admin@chengxu.com", "Admin123!", admin=True)
    resp = admin.get(f"/admin/invoices/{payload}/download")
    assert resp.status_code in {404, 405}


@pytest.mark.parametrize("value", CSV_FORMULAS)
def test_csv_formula_cells_are_sanitized(value):
    sanitized = safe_cell(value)
    assert isinstance(sanitized, str)
    assert sanitized.startswith("'") or not sanitized.lstrip(" ").startswith(("=", "+", "-", "@"))


@pytest.mark.parametrize("value", CSV_FORMULAS + ["NOTE-1,1", "sku,qty", "=NOTE-1,1", "@SKU,2"])
def test_bulk_csv_parser_rejects_or_safely_handles_formulas(sec_app, value):
    with sec_app.app_context():
        parsed = parse_bulk_csv(value if "," in value else f"{value},1")
        assert "rows" in parsed and "errors" in parsed
        for row in parsed["rows"]:
            assert not str(row["sku"]).lstrip()[:1] in {"=", "+", "-", "@"}


@pytest.mark.parametrize("payload", SQLI_PAYLOADS + SSTI_PAYLOADS)
def test_api_search_injection_does_not_error(sec_app, payload):
    from app.api.auth import issue_key

    with sec_app.app_context():
        _row, raw, _ = issue_key("inject", ["products:read"])
    client = sec_app.test_client()
    resp = client.get("/api/v1/products", query_string={"q": payload}, headers={"X-API-Key": raw})
    assert resp.status_code == 200
    assert resp.is_json
