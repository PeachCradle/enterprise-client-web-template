"""按支付方式选择沙箱或真实网关。"""
from __future__ import annotations

from flask import current_app

from app.constants import PROVIDER_BTC, PROVIDER_LABELS, PROVIDER_USDT, PROVIDER_VISA

LIVE_CRYPTO_GATEWAYS = {"nowpayments", "btcpay", "coinbase", "generic"}


class PaymentConfigError(RuntimeError):
    """正式收款模式下支付网关未正确配置。"""


def _live() -> bool:
    return str(current_app.config.get("PAYMENT_MODE", "sandbox")).lower() == "live"


def _crypto_gateway() -> str:
    return str(current_app.config.get("CRYPTO_GATEWAY", "mock") or "mock").strip().lower()


def _card_gateway() -> str:
    return str(current_app.config.get("CARD_GATEWAY", "mock") or "mock").strip().lower()


def _stripe_ready() -> bool:
    from app.payments.stripe_card import StripeCardProvider
    from app.services.payment_providers import StripePaymentProvider

    # 兼容 V5：SECRET + PUBLISHABLE；V6：SECRET + WEBHOOK
    return StripePaymentProvider().is_configured() or StripeCardProvider().is_configured()


def _crypto_ready(gateway: str) -> bool:
    from app.payments.live_crypto import LiveCryptoProvider
    from app.services.payment_providers import CryptoGatewayProvider

    if gateway not in LIVE_CRYPTO_GATEWAYS:
        return False
    return (
        CryptoGatewayProvider(PROVIDER_USDT, gateway).is_configured()
        or LiveCryptoProvider(PROVIDER_USDT, gateway).is_configured()
    )


def _enabled_for_startup() -> set[str]:
    from app.site_settings import default_settings, get_settings

    try:
        from sqlalchemy import inspect

        from app.extensions import db

        if inspect(db.engine).has_table("site_settings"):
            settings = get_settings()
        else:
            settings = default_settings()
    except Exception:
        settings = default_settings()
    from app.site_defaults import PAYMENT_SWITCHES

    return {code for code, key in PAYMENT_SWITCHES.items() if settings.get(key) == "true"}


def live_config_problems() -> list[str]:
    """正式模式下的配置问题。沙箱模式始终返回空列表。"""
    if not _live():
        return []
    problems = []
    enabled = _enabled_for_startup()
    if not enabled:
        problems.append("至少需要启用一种支付方式")
    gateway = _crypto_gateway()
    if enabled & {PROVIDER_USDT, PROVIDER_BTC}:
        if gateway not in LIVE_CRYPTO_GATEWAYS:
            problems.append("CRYPTO_GATEWAY 未指向真实网关（generic / nowpayments / btcpay / coinbase）")
        elif not _crypto_ready(gateway):
            problems.append(f"加密货币网关 {gateway} 缺少必要的密钥配置")
    if PROVIDER_VISA in enabled:
        if _card_gateway() != "stripe":
            problems.append("CARD_GATEWAY 未设置为 stripe")
        elif not _stripe_ready():
            problems.append("Stripe 缺少必要的密钥配置")
    return problems


def get_provider(code: str | None = None):
    from app.services.payment_providers import (
        CryptoGatewayProvider,
        DemoPaymentProvider,
        StripePaymentProvider,
    )

    method = (code or PROVIDER_USDT).lower()
    if method not in {PROVIDER_USDT, PROVIDER_BTC, PROVIDER_VISA}:
        method = PROVIDER_USDT
    if _live():
        # 正式模式绝不退回演示通道：配置不对就明确报错
        if method == PROVIDER_VISA:
            if _card_gateway() != "stripe":
                raise PaymentConfigError("正式收款模式下 VISA 未配置 Stripe，已拒绝使用测试支付通道。")
            if not _stripe_ready():
                raise PaymentConfigError("正式收款模式下 Stripe 密钥未配置，暂时无法使用 VISA 支付。")
            return StripePaymentProvider()
        gateway = _crypto_gateway()
        if gateway not in LIVE_CRYPTO_GATEWAYS:
            raise PaymentConfigError("正式收款模式下加密货币网关未配置，已拒绝使用测试支付通道。")
        if not _crypto_ready(gateway):
            raise PaymentConfigError(f"正式收款模式下 {gateway} 网关密钥未配置，暂时无法支付。")
        return CryptoGatewayProvider(method, gateway)
    return DemoPaymentProvider(method)


def list_providers() -> list[dict]:
    from app.site_settings import payment_enabled

    items = []
    for code in (PROVIDER_USDT, PROVIDER_BTC, PROVIDER_VISA):
        if not payment_enabled(code):
            continue
        try:
            provider = get_provider(code)
            configured = provider.is_configured()
            if _live() and not configured:
                configured = _stripe_ready() if code == PROVIDER_VISA else _crypto_ready(_crypto_gateway())
            sandbox = provider.sandbox
        except PaymentConfigError:
            configured = False
            sandbox = False
        items.append(
            {
                "code": code,
                "name": PROVIDER_LABELS[code],
                "configured": configured,
                "sandbox": sandbox,
            }
        )
    return items
