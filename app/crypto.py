"""敏感字段加密与密码哈希。"""
from __future__ import annotations

import base64
import hashlib
import os

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from flask import current_app
from werkzeug.security import check_password_hash

_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2, hash_len=32, salt_len=16)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    if not password_hash or not password:
        return False
    if password_hash.startswith("$argon2"):
        try:
            return _hasher.verify(password_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return False
    # 兼容旧的 Werkzeug 哈希，登录成功后会升级为 Argon2
    try:
        return check_password_hash(password_hash, password)
    except Exception:
        return False


_dummy_hash: str | None = None


def dummy_verify_password(password: str) -> None:
    """邮箱不存在时也执行一次同样参数的 Argon2 校验，使响应时间与邮箱存在时接近，
    避免通过登录耗时判断某个邮箱是否已注册。结果总是丢弃。"""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _hasher.hash("chengxu-timing-equalizer")
    try:
        _hasher.verify(_dummy_hash, password or "x")
    except (VerifyMismatchError, InvalidHashError):
        pass


def needs_rehash(password_hash: str) -> bool:
    if not password_hash.startswith("$argon2"):
        return True
    try:
        return _hasher.check_needs_rehash(password_hash)
    except Exception:
        return True


def _fernet() -> Fernet:
    raw = (current_app.config.get("FIELD_ENCRYPTION_KEY") or "").strip()
    if raw:
        key = raw.encode() if isinstance(raw, str) else raw
        try:
            return Fernet(key)
        except Exception:
            digest = hashlib.sha256(key).digest()
            return Fernet(base64.urlsafe_b64encode(digest))
    # 正常启动时 secrets_store 总会设置独立的 FIELD_ENCRYPTION_KEY；此处仅为兜底
    from app.secrets_store import legacy_field_key

    return Fernet(legacy_field_key(current_app.config["SECRET_KEY"]).encode())


def encrypt_text(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    if text.startswith("enc:"):
        return text
    token = _fernet().encrypt(text.encode()).decode()
    return f"enc:{token}"


def decrypt_text(value: str | None) -> str:
    text = value or ""
    if not text:
        return ""
    if not text.startswith("enc:"):
        return text
    try:
        return _fernet().decrypt(text[4:].encode()).decode()
    except InvalidToken:
        return ""


def new_encryption_key() -> str:
    return Fernet.generate_key().decode()


def mask_tax_id(value: str | None) -> str:
    text = decrypt_text(value)
    if len(text) <= 6:
        return text
    return text[:3] + "*" * (len(text) - 6) + text[-3:]
