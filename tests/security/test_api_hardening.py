"""开放 API 密钥、作用域、HMAC、幂等与参数加固。"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta

import pytest

from app.api.auth import issue_key, revoke_key
from app.extensions import db
from app.models import User, utcnow
from app.models_v7 import ApiKey
from tests.security.payloads import API_READ, API_SCOPES


@pytest.mark.parametrize("path,_scope", API_READ)
def test_api_missing_key_rejected(sec_client, path, _scope):
    assert sec_client.get(path).status_code == 401


@pytest.mark.parametrize("path,_scope", API_READ)
@pytest.mark.parametrize("key", ["", "v7_invalid", "Bearer", "null", "admin", "v7_" + "a" * 80, "' OR 1=1"])
def test_api_invalid_key_rejected(sec_client, path, _scope, key):
    resp = sec_client.get(path, headers={"X-API-Key": key})
    assert resp.status_code == 401


@pytest.mark.parametrize("path,scope", API_READ)
def test_api_scope_matrix(sec_app, path, scope):
    with sec_app.app_context():
        for granted in API_SCOPES:
            _row, raw, _signing = issue_key(f"{path}-{granted}", [granted])
            client = sec_app.test_client()
            resp = client.get(path, headers={"X-API-Key": raw})
            if granted == scope:
                assert resp.status_code in {200, 404}, (path, granted, resp.status_code)
            else:
                assert resp.status_code == 403, (path, granted, resp.status_code)


def test_revoked_and_expired_keys_rejected(sec_app):
    with sec_app.app_context():
        row, raw, _ = issue_key("revoke-me", ["products:read"])
        revoke_key(row)
        expired, raw_exp, _ = issue_key("expired", ["products:read"], expires_days=1)
        expired.expires_at = utcnow() - timedelta(minutes=1)
        db.session.commit()
    client = sec_app.test_client()
    assert client.get("/api/v1/products", headers={"X-API-Key": raw}).status_code == 401
    assert client.get("/api/v1/products", headers={"X-API-Key": raw_exp}).status_code == 401


def _sign(secret, method, path, body, timestamp, nonce):
    canonical = f"{timestamp}.{nonce}.{method}.{path}.".encode() + body
    return hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()


@pytest.mark.parametrize(
    "mutator",
    [
        "missing",
        "bad_sig",
        "short_sig",
        "tamper_body",
        "tamper_method",
        "tamper_path",
        "expired_ts",
        "future_ts",
        "bad_ts",
        "replay",
    ],
)
def test_hmac_signature_matrix(sec_app, mutator):
    with sec_app.app_context():
        _row, raw, signing = issue_key(f"hmac-{mutator}", ["products:read"], require_signature=True)
    client = sec_app.test_client()
    path = "/api/v1/products"
    timestamp = str(int(time.time()))
    nonce = f"n-{mutator}-{time.time_ns()}"
    body = b""
    headers = {
        "X-API-Key": raw,
        "X-Timestamp": timestamp,
        "X-Nonce": nonce,
        "X-Signature": _sign(signing, "GET", path, body, timestamp, nonce),
    }
    if mutator == "missing":
        headers.pop("X-Signature")
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "bad_sig":
        headers["X-Signature"] = "00" * 32
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "short_sig":
        headers["X-Signature"] = "abcd"
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "tamper_body":
        headers["X-Signature"] = _sign(signing, "GET", path, b"tamper", timestamp, nonce)
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "tamper_method":
        headers["X-Signature"] = _sign(signing, "POST", path, body, timestamp, nonce)
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "tamper_path":
        headers["X-Signature"] = _sign(signing, "GET", "/api/v1/orders", body, timestamp, nonce)
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "expired_ts":
        old = str(int(time.time()) - 1000)
        headers["X-Timestamp"] = old
        headers["X-Signature"] = _sign(signing, "GET", path, body, old, nonce)
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "future_ts":
        future = str(int(time.time()) + 1000)
        headers["X-Timestamp"] = future
        headers["X-Signature"] = _sign(signing, "GET", path, body, future, nonce)
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "bad_ts":
        headers["X-Timestamp"] = "not-a-time"
        assert client.get(path, headers=headers).status_code == 401
    elif mutator == "replay":
        assert client.get(path, headers=headers).status_code == 200
        assert client.get(path, headers=headers).status_code == 401


def test_idempotency_replay_and_isolation(sec_app):
    with sec_app.app_context():
        _a, raw_a, _ = issue_key("idem-a", ["orders:write"])
        _b, raw_b, _ = issue_key("idem-b", ["orders:write"])
        user = User.query.filter_by(email="li@chengxu.com").one()
        user_id = user.id
        product_id = 1
    body = {
        "user_id": user_id,
        "recipient_name": "李明",
        "recipient_phone": "13912345678",
        "recipient_address": "上海市徐汇区漕溪北路 88 号",
        "items": [{"product_id": product_id, "quantity": 1}],
    }
    client = sec_app.test_client()
    headers = {"X-API-Key": raw_a, "Idempotency-Key": "same-key", "Content-Type": "application/json"}
    first = client.post("/api/v1/orders", data=json.dumps(body), headers=headers)
    second = client.post("/api/v1/orders", data=json.dumps(body), headers=headers)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.get_json()["data"]["order_no"] == second.get_json()["data"]["order_no"]
    conflict = dict(body)
    conflict["notes"] = "changed"
    third = client.post("/api/v1/orders", data=json.dumps(conflict), headers=headers)
    assert third.status_code == 409
    other = client.post(
        "/api/v1/orders",
        data=json.dumps(body),
        headers={"X-API-Key": raw_b, "Idempotency-Key": "same-key", "Content-Type": "application/json"},
    )
    assert other.status_code in {201, 400}


@pytest.mark.parametrize(
    "payload",
    ["", "{", "[]", "null", '{"user_id":"x"}', '{"items":"nope"}', "{{{{", '{"user_id":1e309}'],
)
def test_api_malformed_json_rejected(sec_app, payload):
    with sec_app.app_context():
        _row, raw, _ = issue_key("json", ["orders:write"])
    client = sec_app.test_client()
    resp = client.post("/api/v1/orders", data=payload, headers={"X-API-Key": raw, "Content-Type": "application/json"})
    assert resp.status_code in {400, 404, 415, 422}


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=-1",
        "limit=9999",
        "limit=abc",
        "offset=-5",
        "offset=9999999",
        "offset=abc",
        "cursor=-1",
        "cursor=abc",
        "fields=id,sku,password_hash",
        "fields=",
        "sort=price",
        "sort=-price",
        "sort=id;drop",
        "q=' OR 1=1--",
        "q={{7*7}}",
        "status=paid'--",
    ],
)
def test_api_extreme_query_params_do_not_crash(sec_app, query):
    with sec_app.app_context():
        _row, raw, _ = issue_key("query", ["products:read", "orders:read"])
    client = sec_app.test_client()
    resp = client.get(f"/api/v1/products?{query}", headers={"X-API-Key": raw})
    assert resp.status_code in {200, 400}
    if resp.status_code == 200:
        data = resp.get_json()["data"]
        if data:
            assert "password_hash" not in data[0]
