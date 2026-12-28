"""应用配置。默认 SQLite，可通过 DATABASE_URL 切换 PostgreSQL。"""
from __future__ import annotations

import os
from datetime import timedelta

from app.envfile import load_env
from sqlalchemy.pool import StaticPool

load_env()


def _database_uri() -> str | None:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        return None
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://") and "+psycopg" not in url:
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    elif url.startswith("mysql://"):
        url = "mysql+pymysql://" + url[len("mysql://") :]
    if url.startswith("mysql+pymysql://") and "charset=" not in url:
        url += ("&" if "?" in url else "?") + "charset=utf8mb4"
    return url


def parse_bool(name: str, value, default: bool = False) -> bool:
    """解析布尔配置；无法识别的值直接报错，避免拼写错误导致模式切换。"""
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if not text:
        return default
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} 的值无效，请填写 true 或 false。")


def _payment_mode() -> str:
    legacy = os.environ.get("PAYMENT_MODE", "").strip().lower()
    demo = os.environ.get("DEMO_MODE", "").strip()
    if not demo:
        return legacy or "sandbox"
    mode = "sandbox" if parse_bool("DEMO_MODE", demo, True) else "live"
    if legacy and legacy != mode:
        raise ValueError(
            "DEMO_MODE 与旧配置 PAYMENT_MODE 冲突。请只保留 DEMO_MODE，或让两者保持一致"
            "（DEMO_MODE=true 对应 sandbox，DEMO_MODE=false 对应 live）。"
        )
    return mode


def _truthy(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


class Config:
    BRAND_NAME = os.environ.get("SITE_NAME", "").strip() or os.environ.get("BRAND_NAME", "").strip() or "采购程序控制板"
    APP_TIMEZONE = os.environ.get("APP_TIMEZONE", "").strip() or "Asia/Shanghai"
    SECRET_KEY = os.environ.get("SECRET_KEY", "")  # 留空时由 app.secrets_store 生成或在生产环境拒绝启动
    FIELD_ENCRYPTION_KEY = os.environ.get("FIELD_ENCRYPTION_KEY", "")
    SQLALCHEMY_DATABASE_URI = _database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    REMEMBER_COOKIE_DURATION = timedelta(days=7)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024
    UPLOAD_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
    WTF_CSRF_TIME_LIMIT = 3600 * 8
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False  # 由 create_app 按 COOKIE_SECURE / 生产环境决定
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = False
    SESSION_COOKIE_NAME = "chengxu_session"
    LOW_STOCK_DEFAULT = 8

    # 安全开关
    APP_ENV = os.environ.get("APP_ENV", "development")
    COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "").strip().lower()
    TRUST_PROXY = int(os.environ.get("TRUST_PROXY", "0") or 0)
    REQUIRE_ADMIN_2FA = _truthy("REQUIRE_ADMIN_2FA", "1")
    SANDBOX_SELF_CONFIRM = os.environ.get("SANDBOX_SELF_CONFIRM", "").strip().lower()

    PAYMENT_MODE = _payment_mode()
    CRYPTO_GATEWAY = os.environ.get("CRYPTO_GATEWAY", "mock")
    CARD_GATEWAY = os.environ.get("CARD_GATEWAY", "mock")
    PAYMENT_EXPIRE_MINUTES = int(os.environ.get("PAYMENT_EXPIRE_MINUTES", "30"))
    USDT_CNY_RATE = os.environ.get("USDT_CNY_RATE", "7.20")
    BTC_CNY_RATE = os.environ.get("BTC_CNY_RATE", "680000")
    PAYMENT_WEBHOOK_SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET", "")

    NOWPAYMENTS_API_KEY = os.environ.get("NOWPAYMENTS_API_KEY", "")
    NOWPAYMENTS_IPN_SECRET = os.environ.get("NOWPAYMENTS_IPN_SECRET", "")
    BTCPAY_URL = os.environ.get("BTCPAY_URL", "")
    BTCPAY_API_KEY = os.environ.get("BTCPAY_API_KEY", "")
    BTCPAY_STORE_ID = os.environ.get("BTCPAY_STORE_ID", "")
    BTCPAY_WEBHOOK_SECRET = os.environ.get("BTCPAY_WEBHOOK_SECRET", "")
    COINBASE_COMMERCE_API_KEY = os.environ.get("COINBASE_COMMERCE_API_KEY", "")
    COINBASE_COMMERCE_WEBHOOK_SECRET = os.environ.get("COINBASE_COMMERCE_WEBHOOK_SECRET", "")

    STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
    STRIPE_PUBLISHABLE_KEY = os.environ.get("STRIPE_PUBLISHABLE_KEY", "")

    INVOICE_SELLER_NAME = os.environ.get("INVOICE_SELLER_NAME", "采购程序控制板科技有限公司")
    EMAIL_NOTIFICATIONS = False
    PLUGIN_DIR = os.environ.get("PLUGIN_DIR", "").strip()
    FOUR_EYES_REFUND_THRESHOLD = os.environ.get("FOUR_EYES_REFUND_THRESHOLD", "5000")
    INVOICE_SELLER_TAX_ID = os.environ.get("INVOICE_SELLER_TAX_ID", "91310000MA1FL0CX88")
    INVOICE_SELLER_ADDRESS = os.environ.get("INVOICE_SELLER_ADDRESS", "上海市浦东新区世纪大道 1 号")
    INVOICE_SELLER_PHONE = os.environ.get("INVOICE_SELLER_PHONE", "021-58880000")


    STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
    CRYPTO_GATEWAY_API_KEY = os.environ.get("CRYPTO_GATEWAY_API_KEY", "")
    CRYPTO_WEBHOOK_SECRET = os.environ.get("CRYPTO_WEBHOOK_SECRET", "")

    SITE_DEFAULTS = {
        key: os.environ[key.upper()]
        for key in (
            "site_tagline",
            "support_email",
            "support_contact",
            "footer_copyright",
            "currency_symbol",
            "enable_visa",
            "enable_usdt_eth",
            "enable_btc",
            "demo_banner_text",
        )
        if key.upper() in os.environ
    }


class TestConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    SECRET_KEY = "chengxu-test-key"  # nosec B105
    FIELD_ENCRYPTION_KEY = ""
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_ENGINE_OPTIONS = {
        "connect_args": {"check_same_thread": False},
        "poolclass": StaticPool,
    }
    PAYMENT_MODE = "sandbox"
    CRYPTO_GATEWAY = "mock"
    CARD_GATEWAY = "mock"
    PAYMENT_WEBHOOK_SECRET = "chengxu-test-webhook"  # nosec B105
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False
    REQUIRE_ADMIN_2FA = False
    COOKIE_SECURE = ""
    TRUST_PROXY = 0
    SANDBOX_SELF_CONFIRM = ""
