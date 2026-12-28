"""列级密钥加密助手，支持密钥轮换标记。"""
from __future__ import annotations

from app.crypto import decrypt_text, encrypt_text, new_encryption_key

CURRENT_PREFIX = "enc:"
ROTATED_PREFIX = "enc2:"


def seal_secret(value: str | None) -> str:
    return encrypt_text(value)


def open_secret(value: str | None) -> str:
    text = value or ""
    if text.startswith(ROTATED_PREFIX):
        return decrypt_text("enc:" + text[len(ROTATED_PREFIX) :])
    return decrypt_text(text)


def rotate_secret(value: str | None) -> str:
    plain = open_secret(value)
    if not plain:
        return ""
    sealed = encrypt_text(plain)
    if sealed.startswith(CURRENT_PREFIX):
        return ROTATED_PREFIX + sealed[len(CURRENT_PREFIX) :]
    return sealed


def generate_rotation_key() -> str:
    return new_encryption_key()
