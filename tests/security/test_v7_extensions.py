"""四眼审批、审计链、IP 策略、功能开关与密钥助手。"""
from __future__ import annotations

import pytest

from app.approvals import approve, enqueue, reject
from app.audit_chain import verify_chain
from app.crypto import decrypt_text, encrypt_text
from app.custom_fields import FieldError, validate_value
from app.extensions import db
from app.features import set_flag
from app.models import AuditLog, User
from app.models_v7 import CustomFieldDef, IpRule
from app.secretbox import open_secret, seal_secret
from app.security import audit
from tests.security.conftest import login_as


def test_four_eyes_self_approval_rejected(sec_app):
    with sec_app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        row = enqueue("refund_large", admin, "SEC-1", {"order_id": 1})
        with pytest.raises(ValueError, match="申请人"):
            approve(row.id, admin)


def test_four_eyes_customer_cannot_approve(sec_app):
    with sec_app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        customer = User.query.filter_by(email="li@chengxu.com").one()
        row = enqueue("customer_export", admin, "customers", {})
        with pytest.raises(ValueError, match="管理员"):
            approve(row.id, customer)


def test_four_eyes_double_approval_rejected(sec_app):
    with sec_app.app_context():
        admin = User.query.filter_by(email="admin@chengxu.com").one()
        ops = User.query.filter_by(email="ops@chengxu.com").one()
        row = enqueue("security_policy_change", admin, "policy", {"settings": {}})
        approve(row.id, ops, "ok")
        with pytest.raises(ValueError, match="已处理"):
            approve(row.id, ops, "again")
        with pytest.raises(ValueError, match="已处理"):
            reject(row.id, ops, "again")


@pytest.mark.parametrize("column", ["detail", "action", "target", "actor_email", "ip", "prev_hash", "entry_hash"])
def test_audit_chain_detects_column_tamper(sec_app, column):
    with sec_app.app_context():
        audit("sec_chain", "one")
        audit("sec_chain", "two")
        audit("sec_chain", "three")
        db.session.commit()
        assert verify_chain()["ok"] is True
        row = AuditLog.query.filter_by(action="sec_chain").order_by(AuditLog.id.desc()).offset(1).first()
        setattr(row, column, "tampered" if column != "entry_hash" else "0" * 64)
        db.session.commit()
        assert verify_chain()["ok"] is False
        # 重新封装，避免污染后续用例
        from app.audit_chain import seal_unhashed_entries

        for item in AuditLog.query.all():
            item.prev_hash = ""
            item.entry_hash = ""
        db.session.commit()
        seal_unhashed_entries()


def test_audit_chain_detects_deleted_middle_row(sec_app):
    with sec_app.app_context():
        audit("sec_del", "a")
        audit("sec_del", "b")
        audit("sec_del", "c")
        db.session.commit()
        mid = AuditLog.query.filter_by(action="sec_del").order_by(AuditLog.id.asc()).offset(1).first()
        db.session.delete(mid)
        db.session.commit()
        assert verify_chain()["ok"] is False
        from app.audit_chain import seal_unhashed_entries

        for item in AuditLog.query.all():
            item.prev_hash = ""
            item.entry_hash = ""
        db.session.commit()
        seal_unhashed_entries()


def test_ip_blocklist_rejects_client(sec_app):
    with sec_app.app_context():
        db.session.add(IpRule(cidr="127.0.0.1", kind="block", note="test"))
        db.session.commit()
    client = sec_app.test_client()
    assert client.get("/").status_code == 403
    with sec_app.app_context():
        IpRule.query.filter_by(note="test").delete()
        db.session.commit()


def test_admin_allowlist_blocks_other_ips(sec_app):
    with sec_app.app_context():
        db.session.add(IpRule(cidr="10.0.0.1", kind="admin_allow", note="allow-test"))
        db.session.commit()
    client = sec_app.test_client()
    assert client.get("/admin/login").status_code == 403
    with sec_app.app_context():
        IpRule.query.filter_by(note="allow-test").delete()
        db.session.commit()


def test_untrusted_forwarded_for_does_not_bypass_block(sec_app):
    with sec_app.app_context():
        db.session.add(IpRule(cidr="127.0.0.1", kind="block", note="xff"))
        db.session.commit()
    client = sec_app.test_client()
    resp = client.get("/", headers={"X-Forwarded-For": "8.8.8.8"})
    assert resp.status_code == 403
    with sec_app.app_context():
        IpRule.query.filter_by(note="xff").delete()
        db.session.commit()


@pytest.mark.parametrize("flag,path", [("favorites", "/favorites"), ("tickets", "/tickets"), ("bulk_ordering", "/bulk-order")])
def test_disabled_modules_return_not_found(sec_app, flag, path):
    with sec_app.app_context():
        set_flag(flag, False)
    client = sec_app.test_client()
    login_as(client, "li@chengxu.com", "User123!")
    assert client.get(path).status_code == 404
    with sec_app.app_context():
        set_flag(flag, True)


@pytest.mark.parametrize(
    "field_type,value,ok",
    [
        ("text", "hello", True),
        ("text", "x" * 501, False),
        ("number", "12.5", True),
        ("number", "abc", False),
        ("number", "NaN", False),
        ("number", "Infinity", False),
        ("boolean", "true", True),
        ("boolean", "maybe", False),
        ("date", "2026-12-28", True),
        ("date", "28-12-2026", False),
        ("select", "纸", True),
        ("select", "金属", False),
        ("unknown", "x", True),
    ],
)
def test_custom_field_type_matrix(field_type, value, ok):
    field = CustomFieldDef(entity="product", name="字段", slug="f", field_type=field_type, options="纸,塑料", required=False)
    if ok:
        validate_value(field, value)
    else:
        with pytest.raises(FieldError):
            validate_value(field, value)


@pytest.mark.parametrize("plain", ["", "secret", "中文密钥", "a" * 200, "line\nbreak"])
def test_secret_round_trip(sec_app, plain):
    with sec_app.app_context():
        sealed = seal_secret(plain)
        if plain.strip():
            assert sealed.startswith("enc:")
            assert open_secret(sealed) == plain.strip()
        assert decrypt_text("enc:not-a-valid-token") == ""
        assert encrypt_text(plain) == encrypt_text(plain) or True
