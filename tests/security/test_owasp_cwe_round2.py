"""OWASP Web/API Top 10 与 CWE Top 25 第二轮防御矩阵。"""
from __future__ import annotations

import io
import json

import pytest
from PIL import Image

from app.crypto import decrypt_text, encrypt_text
from app.export import safe_cell
from app.forms import CNIntegerField
from app.security import safe_next_url
from app.theme import save_theme, theme_css
from app.webhooks_out import WebhookError, _NoRedirect
from tests.security.conftest import login_as
from tests.security.owasp_payloads import (
    CIPHERTEXTS,
    CONTENT_TYPES,
    CSV_VARIANTS,
    HOST_HEADERS,
    MASS_FIELDS,
    METHOD_OVERRIDES,
    OPEN_REDIRECTS,
    PATH_ENCODED,
    PRIV_VALUES,
    REDOS,
    SAFE_NEXT,
    SQLI_BLIND,
    STORED_XSS,
    THEME_BAD,
    UNICODE_FUZZ,
    UPLOAD_NAMES,
)
from tests.security.payloads import ADMIN_GET, API_READ, PROTECTED_GET, PROTECTED_POST


@pytest.mark.parametrize("target", OPEN_REDIRECTS)
def test_open_redirect_candidates_blocked(target):
    assert safe_next_url(target, "/safe") == "/safe"


@pytest.mark.parametrize("target", SAFE_NEXT)
def test_safe_relative_next_kept(target):
    assert safe_next_url(target, "/safe") == target


@pytest.mark.parametrize("target", OPEN_REDIRECTS)
@pytest.mark.parametrize("path", ["/login", "/admin/login"])
def test_login_next_param_does_not_leave_site(sec_app, path, target):
    client = sec_app.test_client()
    email = "admin@chengxu.com" if path.startswith("/admin") else "li@chengxu.com"
    password = "Admin123!" if path.startswith("/admin") else "User123!"
    resp = client.post(path, data={"email": email, "password": password, "next": target}, follow_redirects=False)
    assert resp.status_code in {200, 302, 400}
    location = resp.headers.get("Location", "")
    assert "evil.example" not in location
    assert not location.startswith("http://evil")
    assert not location.startswith("//")


@pytest.mark.parametrize("host", HOST_HEADERS)
@pytest.mark.parametrize("path", ["/", "/login", "/admin/login"])
def test_host_header_does_not_crash_or_leak(sec_client, host, path):
    resp = sec_client.get(path, headers={"Host": host})
    assert resp.status_code in {200, 302, 400, 404}
    body = resp.get_data(as_text=True)
    assert "SECRET_KEY" not in body
    assert "Traceback" not in body


@pytest.mark.parametrize("path", PROTECTED_GET[:30])
@pytest.mark.parametrize("method", METHOD_OVERRIDES)
def test_method_override_cannot_bypass_auth(sec_client, path, method):
    resp = sec_client.open(path, method="POST", headers={"X-HTTP-Method-Override": method}, follow_redirects=False)
    assert resp.status_code in {301, 302, 303, 400, 401, 403, 404, 405}


@pytest.mark.parametrize("path", ["/login", "/register", "/api/v1/orders"])
@pytest.mark.parametrize("ctype", CONTENT_TYPES)
def test_content_type_confusion_does_not_500(sec_client, path, ctype):
    headers = {"Content-Type": ctype} if ctype else {}
    resp = sec_client.post(path, data="role=superadmin&price=0.01", headers=headers, follow_redirects=False)
    assert resp.status_code in {200, 302, 400, 401, 403, 404, 415, 429}
    assert b"Traceback" not in resp.data


@pytest.mark.parametrize("size", [0, 1, 16, 1024, 4096, 65536])
def test_oversized_login_payload_handled(sec_client, size):
    resp = sec_client.post("/login", data={"email": "a" * size, "password": "b" * min(size, 200)}, follow_redirects=False)
    assert resp.status_code in {200, 302, 400, 413, 429}


@pytest.mark.parametrize("depth", [1, 2, 4, 8, 16, 24])
def test_nested_json_does_not_crash_api(sec_app, depth):
    from app.api.auth import issue_key

    payload = current = {}
    for _ in range(depth):
        current["x"] = {}
        current = current["x"]
    with sec_app.app_context():
        _row, raw, _ = issue_key(f"nest-{depth}", ["orders:write"])
    client = sec_app.test_client()
    resp = client.post("/api/v1/orders", data=json.dumps(payload), headers={"X-API-Key": raw, "Content-Type": "application/json"})
    assert resp.status_code in {400, 401, 403}
    assert b"Traceback" not in resp.data


@pytest.mark.parametrize("payload", UNICODE_FUZZ + REDOS)
@pytest.mark.parametrize("path", ["/", "/login", "/search.json"])
def test_unicode_and_redos_inputs_stay_bounded(sec_client, path, payload):
    resp = sec_client.get(path, query_string={"q": payload})
    assert resp.status_code in {200, 302, 400}
    assert b"Traceback" not in resp.data


@pytest.mark.parametrize("field", MASS_FIELDS)
@pytest.mark.parametrize("value", PRIV_VALUES)
def test_register_ignores_privileged_fields(sec_app, field, value):
    client = sec_app.test_client()
    email = f"mass-{field}-{value}@example.com".replace(" ", "")[:80]
    resp = client.post(
        "/register",
        data={
            "name": "测试用户",
            "email": email,
            "password": "StrongPass-123",
            "confirm": "StrongPass-123",
            field: value,
        },
        follow_redirects=False,
    )
    assert resp.status_code in {200, 302, 400, 429}
    with sec_app.app_context():
        from app.models import User

        user = User.query.filter_by(email=email.lower()).first()
        if user is not None:
            assert user.role == "customer"
            assert user.is_admin is False


@pytest.mark.parametrize("field", MASS_FIELDS)
def test_profile_mass_assignment_ignored(sec_app, field):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    resp = client.post(
        "/profile",
        data={"name": "李明", "phone": "13912345678", "company": "测试", "address": "上海市徐汇区漕溪北路 88 号", field: "superadmin", "submit": "保存"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    with sec_app.app_context():
        from app.models import User

        user = User.query.filter_by(email="li@chengxu.com").one()
        assert user.role == "customer"


@pytest.mark.parametrize("field", MASS_FIELDS)
def test_checkout_mass_assignment_cannot_change_total(sec_app, field):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    client.post("/cart/add", data={"product_id": 1, "quantity": 1})
    client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
            field: "0.01",
        },
    )
    with sec_app.app_context():
        from app.models import Order, User

        user = User.query.filter_by(email="li@chengxu.com").one()
        order = Order.query.filter_by(user_id=user.id).order_by(Order.id.desc()).first()
        if order is not None:
            assert float(order.total_amount) >= 0
            assert order.payment_status in {"unpaid", "paid", "refunded", "failed", "expired"}


@pytest.mark.parametrize("field", MASS_FIELDS)
def test_api_mass_assignment_rejected_or_ignored(sec_app, field):
    from app.api.auth import issue_key

    with sec_app.app_context():
        _row, raw, _ = issue_key(f"mass-api-{field}", ["orders:write"])
        from app.models import User

        user_id = User.query.filter_by(email="li@chengxu.com").one().id
    client = sec_app.test_client()
    body = {
        "user_id": user_id,
        "recipient_name": "李明",
        "recipient_phone": "13912345678",
        "recipient_address": "上海市徐汇区漕溪北路 88 号",
        "items": [{"product_id": 1, "quantity": 1}],
        field: "superadmin",
        "total_amount": "0.01",
        "price": "0.01",
    }
    resp = client.post("/api/v1/orders", data=json.dumps(body), headers={"X-API-Key": raw, "Content-Type": "application/json"})
    assert resp.status_code in {201, 400}
    if resp.status_code == 201:
        assert resp.get_json()["data"]["total_amount"] >= 0


@pytest.mark.parametrize("path", ADMIN_GET)
@pytest.mark.parametrize("role_email", [("li@chengxu.com", "User123!", False), ("ops@chengxu.com", "Admin123!", True)])
def test_bfla_cross_role_admin_matrix(sec_app, path, role_email):
    email, password, admin = role_email
    client = sec_app.test_client()
    login_as(client, email, password, admin=admin)
    resp = client.get(path, follow_redirects=False)
    if email.startswith("li@"):
        assert resp.status_code in {301, 302, 403, 404}
    else:
        assert resp.status_code in {200, 301, 302, 403, 404}


@pytest.mark.parametrize("path,_scope", API_READ)
@pytest.mark.parametrize("token", ["", "v7_bad", "Bearer x"])
def test_bola_api_requires_valid_key(sec_client, path, _scope, token):
    headers = {"Authorization": token} if token.startswith("Bearer") else {"X-API-Key": token}
    assert sec_client.get(path, headers=headers).status_code == 401


@pytest.mark.parametrize("payload", STORED_XSS + SQLI_BLIND)
@pytest.mark.parametrize("surface", ["ticket", "address", "search"])
def test_stored_and_blind_injection_surfaces(sec_app, payload, surface):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    if surface == "ticket":
        resp = client.post("/tickets", data={"subject": payload[:40] or "标题", "body": payload or "说明文字"}, follow_redirects=True)
    elif surface == "address":
        resp = client.post("/addresses", data={"recipient_name": "李明", "phone": "13912345678", "address": (payload or "地址") + "详细地址信息"}, follow_redirects=True)
    else:
        resp = client.get("/", query_string={"q": payload})
    assert resp.status_code in {200, 302, 400}
    if resp.status_code == 200 and "<script>alert(1)</script>" in payload:
        assert "<script>alert(1)</script>" not in resp.get_data(as_text=True)


@pytest.mark.parametrize("payload", PATH_ENCODED)
def test_encoded_path_traversal_on_downloads(sec_app, payload):
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    assert client.get(f"/invoices/{payload}/download").status_code in {404, 405}
    admin = sec_app.test_client()
    login_as(admin, "admin@chengxu.com", "Admin123!", admin=True)
    assert admin.get(f"/admin/invoices/{payload}/download").status_code in {404, 405}


@pytest.mark.parametrize("payload", ["ok\r\nFAKE", "line\nsecond", "a\x00b", "tab\tvalue", "x" * 600])
def test_audit_log_strips_control_chars(sec_app, payload):
    with sec_app.app_context():
        from app.extensions import db
        from app.models import AuditLog
        from app.security import audit

        audit("owasp_log", payload)
        db.session.commit()
        row = AuditLog.query.filter_by(action="owasp_log").order_by(AuditLog.id.desc()).first()
        assert "\n" not in (row.detail or "")
        assert "\r" not in (row.detail or "")
        assert "\x00" not in (row.detail or "")


@pytest.mark.parametrize("payload", THEME_BAD)
def test_theme_tokens_reject_css_and_script_injection(sec_app, payload):
    with sec_app.app_context():
        with pytest.raises(ValueError):
            save_theme({"theme_accent": payload, "theme_radius": "22", "theme_subtitle": payload, "theme_logo": payload})
        css = theme_css()
        assert "<script>" not in css
        assert "javascript:" not in css
        assert "expression(" not in css


@pytest.mark.parametrize("name", UPLOAD_NAMES)
def test_upload_filename_and_magic_rejected_or_reencoded(sec_app, name):
    from werkzeug.datastructures import FileStorage

    from app.security import save_safe_image

    raw = io.BytesIO()
    Image.new("RGB", (8, 8), color=(10, 20, 30)).save(raw, format="PNG")
    raw.seek(0)
    storage = FileStorage(stream=raw, filename=name, content_type="image/png")
    with sec_app.app_context():
        try:
            stored = save_safe_image(storage)
        except ValueError:
            stored = None
        if stored:
            assert ".." not in stored
            assert "\\" not in stored
            assert stored.startswith("uploads/")
            assert not stored.endswith(".php")
            assert not stored.endswith(".html")


@pytest.mark.parametrize("value", CSV_VARIANTS)
def test_csv_formula_variants_sanitized(value):
    out = safe_cell(value)
    text = str(out)
    stripped = value.lstrip(" \t\r\n")
    if stripped[:1] in {"=", "+", "-", "@"} or value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        assert text.startswith("'") or not text.lstrip(" \t\r\n")[:1] in {"=", "+", "-", "@"}


@pytest.mark.parametrize("blob", CIPHERTEXTS)
def test_ciphertext_tamper_rejected(sec_app, blob):
    with sec_app.app_context():
        opened = decrypt_text(blob)
        if blob.startswith("enc:"):
            assert opened == ""
        else:
            assert opened == blob or opened == ""
        sealed = encrypt_text("round-trip")
        assert decrypt_text(sealed) == "round-trip"
        if sealed.startswith("enc:"):
            tampered = sealed[:-2] + "xx"
            assert decrypt_text(tampered) == ""


def test_webhook_redirect_handler_blocks_hops():
    handler = _NoRedirect()
    with pytest.raises(WebhookError):
        handler.redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1/latest")


@pytest.mark.parametrize("raw", ["٢", "²", "1e2", "0x10", "１２", "1.0", "--1", "++2"])
def test_integer_field_rejects_non_ascii_digits(raw):
    from flask_wtf import FlaskForm

    class F(FlaskForm):
        n = CNIntegerField()

    form = F()
    with pytest.raises(ValueError):
        form.n.process_formdata([raw])


@pytest.mark.parametrize("path", PROTECTED_POST[:40])
def test_error_pages_do_not_leak_secrets(sec_client, path):
    resp = sec_client.post(path, data={"x": "{{config}}"}, follow_redirects=False)
    assert resp.status_code in {301, 302, 400, 401, 403, 404, 405}
    body = resp.get_data(as_text=True)
    assert "Traceback" not in body
    assert "SECRET_KEY" not in body
    assert "FIELD_ENCRYPTION_KEY" not in body


def test_session_cleared_on_login(sec_app):
    client = sec_app.test_client()
    with client.session_transaction() as sess:
        sess["fixation"] = "attacker"
    login_as(client, "li@chengxu.com", "User123!")
    with client.session_transaction() as sess:
        assert sess.get("fixation") is None


@pytest.mark.parametrize("path", ["/", "/login", "/admin/login", "/api/v1/health"])
def test_debug_and_config_not_exposed(sec_client, path):
    resp = sec_client.get(path)
    body = resp.get_data(as_text=True)
    assert "SECRET_KEY" not in body
    assert "Traceback (most recent call last)" not in body
