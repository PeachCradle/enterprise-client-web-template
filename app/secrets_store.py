"""本地开发密钥：首次运行随机生成并保存在 instance/secrets.json（权限 600）。

生产环境（APP_ENV=production 或 PAYMENT_MODE=live）不使用自动生成的密钥，
必须通过环境变量提供 SECRET_KEY、FIELD_ENCRYPTION_KEY 与 PAYMENT_WEBHOOK_SECRET，
且不能是公开的默认值。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets

from cryptography.fernet import Fernet

LEGACY_SECRET_KEY = "chengxu-dev-secret-change-in-production"  # nosec B105
LEGACY_WEBHOOK_SECRET = "chengxu-sandbox-webhook"  # nosec B105

KNOWN_DEFAULTS = {
    LEGACY_SECRET_KEY,
    LEGACY_WEBHOOK_SECRET,
    "change-me",
    "changeme",
    "secret",
    "dev",
    "chengxu-test-key",
    "chengxu-test-webhook",
}

SECRETS_FILE = "secrets.json"


class InsecureConfiguration(RuntimeError):
    """生产环境配置不安全，拒绝启动。"""


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def is_production(config) -> bool:
    env = os.environ.get("APP_ENV", "").strip().lower()
    configured = str(config.get("APP_ENV", "") or "").strip().lower()
    mode = str(config.get("PAYMENT_MODE", "sandbox")).strip().lower()
    return env in {"production", "prod"} or configured in {"production", "prod"} or mode == "live"


def secret_key_problem(value: str) -> str:
    """生产环境 SECRET_KEY 检查；返回空字符串表示通过。"""
    value = (value or "").strip()
    if not value:
        return "SECRET_KEY 未设置"
    lowered = value.lower()
    placeholders = (
        "change-me", "changeme", "change_me", "your-secret", "your_secret",
        "replace-me", "replace_me", "replace-with", "please-change",
        "chengxu-dev-secret", "example-secret", "default-secret",
    )
    if lowered in KNOWN_DEFAULTS or any(p in lowered for p in placeholders):
        return "SECRET_KEY 是公开的默认值或占位符"
    if len(value) < 32:
        return "SECRET_KEY 过短（生产环境至少 32 个字符）"
    return ""


def _is_weak(value: str) -> bool:
    value = (value or "").strip()
    return not value or value.lower() in KNOWN_DEFAULTS or len(value) < 16


def legacy_field_key(secret_key: str) -> str:
    """旧版本在未设置 FIELD_ENCRYPTION_KEY 时由 SECRET_KEY 派生的 Fernet 密钥。"""
    digest = hashlib.sha256(b"chengxu-field|" + secret_key.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode()


def _existing_database(instance_path: str, db_uri: str | None) -> bool:
    if db_uri:
        if db_uri.startswith("sqlite:///") and not db_uri.endswith(":memory:"):
            path = db_uri[len("sqlite:///") :]
            return os.path.exists(path) and os.path.getsize(path) > 0
        # 外部数据库：无法判断是否已有数据，保守地沿用旧派生密钥，避免旧密文无法解密
        return True
    path = os.path.join(instance_path, "order.db")
    return os.path.exists(path) and os.path.getsize(path) > 0


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def normalize_sqlite_uri(app, uri: str) -> str:
    """相对路径的 SQLite 数据库统一放在 instance/ 中，与 V5 默认位置一致。"""
    if not uri or not uri.startswith("sqlite:///"):
        return uri
    rest = uri[len("sqlite:///"):]
    path, sep, query = rest.partition("?")
    if not path or path == ":memory:" or path.startswith("file:"):
        return uri
    if path.startswith("/") or os.path.isabs(path) or (len(path) > 1 and path[1] == ":"):
        return uri
    absolute = os.path.abspath(os.path.join(app.instance_path, path))
    os.makedirs(os.path.dirname(absolute), mode=0o700, exist_ok=True)
    return "sqlite:///" + absolute.replace(os.sep, "/") + (sep + query if sep else "")


def resolve_secrets(app) -> None:
    """在 app.config 已加载后调用，填充或校验三个密钥。"""
    cfg = app.config
    env_secret = os.environ.get("SECRET_KEY", "").strip()
    env_field = os.environ.get("FIELD_ENCRYPTION_KEY", "").strip()
    env_hook = os.environ.get("PAYMENT_WEBHOOK_SECRET", "").strip()

    if cfg.get("TESTING"):
        cfg["SECRET_KEY"] = cfg.get("SECRET_KEY") or secrets.token_hex(32)
        if not cfg.get("FIELD_ENCRYPTION_KEY"):
            cfg["FIELD_ENCRYPTION_KEY"] = legacy_field_key(cfg["SECRET_KEY"])
        cfg["PRODUCTION"] = False
        return

    production = is_production(cfg)
    cfg["PRODUCTION"] = production

    if production:
        problems = []
        key_problem = secret_key_problem(env_secret)
        if key_problem:
            problems.append(key_problem)
        for name, value in (
            ("FIELD_ENCRYPTION_KEY", env_field),
            ("PAYMENT_WEBHOOK_SECRET", env_hook),
        ):
            if not value:
                problems.append(f"{name} 未设置")
            elif _is_weak(value):
                problems.append(f"{name} 是公开的默认值或过短（至少 16 个字符）")
        if env_field and env_field == env_secret:
            problems.append("FIELD_ENCRYPTION_KEY 必须与 SECRET_KEY 不同")
        if problems:
            raise InsecureConfiguration(
                "生产环境拒绝启动：" + "；".join(problems) + "。请在环境变量或 .env 中设置足够长的随机密钥。"
                "生成 SECRET_KEY：python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )
        cfg["SECRET_KEY"] = env_secret
        cfg["FIELD_ENCRYPTION_KEY"] = env_field
        cfg["PAYMENT_WEBHOOK_SECRET"] = env_hook
        return

    path = os.path.join(app.instance_path, SECRETS_FILE)
    stored = _read(path)
    changed = False
    db_uri = os.environ.get("DATABASE_URL", "").strip() or None
    if db_uri:
        db_uri = normalize_sqlite_uri(app, db_uri)
    had_db = _existing_database(app.instance_path, db_uri)

    if not stored.get("SECRET_KEY"):
        stored["SECRET_KEY"] = secrets.token_hex(32)
        changed = True
    if not stored.get("PAYMENT_WEBHOOK_SECRET"):
        stored["PAYMENT_WEBHOOK_SECRET"] = secrets.token_hex(32)
        changed = True
    if not stored.get("FIELD_ENCRYPTION_KEY"):
        if had_db and not env_field:
            # 升级旧库：旧数据是用旧 SECRET_KEY（或旧环境变量）派生的密钥加密的，沿用它才能解密
            legacy_secret = env_secret or LEGACY_SECRET_KEY
            stored["FIELD_ENCRYPTION_KEY"] = legacy_field_key(legacy_secret)
            stored["FIELD_ENCRYPTION_KEY_LEGACY"] = True
        else:
            stored["FIELD_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
        changed = True
    if changed:
        _write(path, stored)

    cfg["SECRET_KEY"] = env_secret if env_secret and env_secret not in KNOWN_DEFAULTS else stored["SECRET_KEY"]
    cfg["FIELD_ENCRYPTION_KEY"] = env_field or stored["FIELD_ENCRYPTION_KEY"]
    cfg["PAYMENT_WEBHOOK_SECRET"] = (
        env_hook if env_hook and env_hook not in KNOWN_DEFAULTS else stored["PAYMENT_WEBHOOK_SECRET"]
    )
