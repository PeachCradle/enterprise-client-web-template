"""统一的可插拔支付层。

V7 通过这一层创建、验证和处理支付回调。V5 的具体支付实现仍保留在
app/payments/，本模块负责把它们包装成统一接口。
接入真实支付请参阅 docs/PAYMENT_INTEGRATION.md。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import timezone
from decimal import Decimal

from flask import current_app

from app.constants import (
    NETWORK_CARD,
    PAY_PAID,
    PAY_UNPAID,
    PROVIDER_BTC,
    PROVIDER_USDT,
    PROVIDER_VISA,
)
from app.payments.base import PaymentIntent, PaymentResult, Quote, RefundResult


class PaymentProvider(ABC):
    """所有支付渠道必须实现的接口。"""

    code: str = ""
    name: str = ""
    method: str = ""
    sandbox: bool = False

    @abstractmethod
    def create_payment_intent(self, payment, order, network: str | None = None) -> PaymentIntent:
        """创建支付意图，并填写 payment 上的收款信息。"""

    @abstractmethod
    def verify_payment(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        """验证用户提交的支付。真实渠道不得仅凭浏览器提交就确认收款。"""

    @abstractmethod
    def handle_webhook(self, headers: dict, payload: dict) -> PaymentResult:
        """验证并解析支付回调。实现必须先验证签名。"""

    @abstractmethod
    def is_configured(self) -> bool:
        """渠道是否已具备所需配置。"""

    @abstractmethod
    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        """返回报价。"""

    @abstractmethod
    def refund(self, payment, reason: str = "") -> RefundResult:
        """退款。"""

    def verify_webhook_signature(self, headers: dict, payload: dict) -> bool:
        return False

    # 兼容 V5 调用方式
    def create_payment(self, payment, order, network: str | None = None) -> PaymentIntent:
        return self.create_payment_intent(payment, order, network=network)

    def confirm_sandbox(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        return self.verify_payment(payment, succeed=succeed, extra=extra)


class DemoPaymentProvider(PaymentProvider):
    """演示支付：VISA 测试卡、USDT-ETH（ERC20）和 BTC。不会产生真实扣款。"""

    sandbox = True

    def __init__(self, method: str = PROVIDER_VISA):
        from app.payments.mock_card import MockVisaProvider
        from app.payments.mock_crypto import MockBtcProvider, MockUsdtProvider

        implementations = {
            PROVIDER_VISA: MockVisaProvider,
            PROVIDER_USDT: MockUsdtProvider,
            PROVIDER_BTC: MockBtcProvider,
        }
        if method not in implementations:
            raise ValueError(f"不支持的支付方式：{method}")
        self._impl = implementations[method]()
        self.code = self._impl.code
        self.name = self._impl.name
        self.method = self._impl.method

    def _require_demo(self) -> None:
        if str(current_app.config.get("PAYMENT_MODE", "sandbox")).lower() == "live":
            raise RuntimeError("正式收款模式下禁止使用演示支付。")

    def is_configured(self) -> bool:
        return str(current_app.config.get("PAYMENT_MODE", "sandbox")).lower() != "live"

    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        return self._impl.quote(fiat_amount, network=network)

    def create_payment_intent(self, payment, order, network: str | None = None) -> PaymentIntent:
        self._require_demo()
        if self.method == PROVIDER_USDT and network not in (None, "", "erc20"):
            raise ValueError("USDT 仅支持以太坊网络（ERC20）。")
        return self._impl.create_payment(payment, order, network=network)

    def verify_payment(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        self._require_demo()
        from app.models import utcnow

        if payment.status == PAY_PAID:
            return PaymentResult(success=False, message="该支付单已支付，请勿重复支付。")
        if payment.status != PAY_UNPAID:
            if payment.status == "expired":
                return PaymentResult(success=False, message="支付已过期，请重新发起。")
            return PaymentResult(success=False, message="该支付单当前无法支付，请重新发起。")
        expires = payment.expires_at
        if expires is not None:
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if expires < utcnow():
                return PaymentResult(success=False, message="支付已过期，请重新发起。")
        return self._impl.confirm_sandbox(payment, succeed=succeed, extra=extra)

    def verify_webhook_signature(self, headers: dict, payload: dict) -> bool:
        if not self.is_configured():
            return False
        return self._impl.verify_webhook_signature(headers, payload)

    def handle_webhook(self, headers: dict, payload: dict) -> PaymentResult:
        self._require_demo()
        return self._impl.handle_webhook(headers, payload)

    def refund(self, payment, reason: str = "") -> RefundResult:
        self._require_demo()
        return self._impl.refund(payment, reason=reason)


class _LiveStub(PaymentProvider):
    sandbox = False
    label = "真实支付渠道"

    def _credentials(self) -> dict[str, str]:
        raise NotImplementedError

    def is_configured(self) -> bool:
        return all(bool(v) for v in self._credentials().values())

    def _unavailable(self):
        missing = [name for name, value in self._credentials().items() if not value]
        if missing:
            raise NotImplementedError(
                f"{self.label} 尚未配置，缺少：{', '.join(missing)}。"
                "请在 .env 中填写这些变量，并按照 docs/PAYMENT_INTEGRATION.md 完成接入。"
                "仅体验功能时请设置 DEMO_MODE=true。"
            )
        raise NotImplementedError(
            f"{self.label} 的密钥已填写，但本模板尚未实现真实收款。"
            "请按照 docs/PAYMENT_INTEGRATION.md 在 app/services/payment_providers.py 中实现该渠道。"
        )

    def create_payment_intent(self, payment, order, network: str | None = None) -> PaymentIntent:
        self._unavailable()

    def verify_payment(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        self._unavailable()

    def handle_webhook(self, headers: dict, payload: dict) -> PaymentResult:
        self._unavailable()

    def refund(self, payment, reason: str = "") -> RefundResult:
        self._unavailable()


class StripePaymentProvider(_LiveStub):
    """Stripe Checkout 扩展点。银行卡资料应由 Stripe 托管页面收集。"""

    code = PROVIDER_VISA
    method = PROVIDER_VISA
    name = "VISA 卡"
    label = "Stripe"

    def _credentials(self) -> dict[str, str]:
        cfg = current_app.config
        return {
            "STRIPE_SECRET_KEY": cfg.get("STRIPE_SECRET_KEY", ""),
            "STRIPE_WEBHOOK_SECRET": cfg.get("STRIPE_WEBHOOK_SECRET", ""),
        }

    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        return Quote(PROVIDER_VISA, NETWORK_CARD, str(Decimal(str(fiat_amount))), "", "1", "CNY")


class CryptoGatewayProvider(_LiveStub):
    """加密货币网关扩展点，适用于 NOWPayments、BTCPay Server 等。

    USDT 仅支持 ERC20；BTC 使用 Bitcoin 主网。
    """

    label = "加密货币支付网关"

    def __init__(self, method: str = PROVIDER_USDT, gateway: str = "generic"):
        if method not in {PROVIDER_USDT, PROVIDER_BTC}:
            raise ValueError(f"不支持的加密货币：{method}")
        self.method = method
        self.code = method
        self.gateway = gateway
        self.name = "USDT (ERC20)" if method == PROVIDER_USDT else "比特币 BTC"
        if gateway != "generic":
            self.label = f"加密货币支付网关 {gateway}"

    def _credentials(self) -> dict[str, str]:
        cfg = current_app.config
        api = cfg.get("CRYPTO_GATEWAY_API_KEY", "")
        hook = cfg.get("CRYPTO_WEBHOOK_SECRET", "")
        if self.gateway == "nowpayments":
            return {
                "NOWPAYMENTS_API_KEY": cfg.get("NOWPAYMENTS_API_KEY") or api,
                "NOWPAYMENTS_IPN_SECRET": cfg.get("NOWPAYMENTS_IPN_SECRET") or hook,
            }
        if self.gateway == "btcpay":
            return {
                "BTCPAY_URL": cfg.get("BTCPAY_URL", ""),
                "BTCPAY_API_KEY": cfg.get("BTCPAY_API_KEY") or api,
                "BTCPAY_STORE_ID": cfg.get("BTCPAY_STORE_ID", ""),
                "BTCPAY_WEBHOOK_SECRET": cfg.get("BTCPAY_WEBHOOK_SECRET") or hook,
            }
        if self.gateway == "coinbase":
            return {
                "COINBASE_COMMERCE_API_KEY": cfg.get("COINBASE_COMMERCE_API_KEY") or api,
                "COINBASE_COMMERCE_WEBHOOK_SECRET": cfg.get("COINBASE_COMMERCE_WEBHOOK_SECRET") or hook,
            }
        return {"CRYPTO_GATEWAY_API_KEY": api, "CRYPTO_WEBHOOK_SECRET": hook}

    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        from app.payments.live_crypto import LiveCryptoProvider

        return LiveCryptoProvider(self.method, self.gateway).quote(fiat_amount, network=network)

    def create_payment_intent(self, payment, order, network: str | None = None) -> PaymentIntent:
        if self.method == PROVIDER_USDT and network not in (None, "", "erc20"):
            raise ValueError("USDT 仅支持以太坊网络（ERC20）。")
        return super().create_payment_intent(payment, order, network=network)


def resolve_payment_provider(code: str | None = None) -> PaymentProvider:
    """按当前运行模式选择支付渠道。正式模式绝不回退到演示支付。"""
    from app.payments.registry import get_provider

    return get_provider(code)
