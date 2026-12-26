"""真实加密货币网关适配器占位：NOWPayments / BTCPay Server / Coinbase Commerce。

PAYMENT_MODE=live 且 CRYPTO_GATEWAY 指向对应网关后才会启用。
未配置密钥时 is_configured() 为 False，结账页会提示改用沙箱或补齐环境变量。

NOWPayments:
  NOWPAYMENTS_API_KEY, NOWPAYMENTS_IPN_SECRET
  创建支付后展示 pay_address / 二维码，IPN 回调 /pay/webhook/nowpayments

BTCPay Server:
  BTCPAY_URL, BTCPAY_API_KEY, BTCPAY_STORE_ID, BTCPAY_WEBHOOK_SECRET
  创建 invoice，webhook /pay/webhook/btcpay 在 InvoiceSettled 后入账

Coinbase Commerce:
  COINBASE_COMMERCE_API_KEY, COINBASE_COMMERCE_WEBHOOK_SECRET
  创建 charge，webhook /pay/webhook/coinbase 在 charge:confirmed 后入账
"""
from __future__ import annotations

from flask import current_app

from app.payments.base import PaymentIntent, PaymentProvider, PaymentResult, Quote, RefundResult
from app.payments.rates import quote_btc, quote_usdt


class LiveCryptoProvider(PaymentProvider):
    sandbox = False

    def __init__(self, method: str, gateway: str):
        self.method = method
        self.code = method
        self.gateway = gateway
        self.name = "USDT (ERC20)" if method == "usdt" else "比特币 BTC"

    def is_configured(self) -> bool:
        cfg = current_app.config
        if self.gateway == "nowpayments":
            return bool(cfg.get("NOWPAYMENTS_API_KEY"))
        if self.gateway == "btcpay":
            return bool(cfg.get("BTCPAY_URL") and cfg.get("BTCPAY_API_KEY") and cfg.get("BTCPAY_STORE_ID"))
        if self.gateway == "coinbase":
            return bool(cfg.get("COINBASE_COMMERCE_API_KEY"))
        return False

    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        if self.method == "usdt":
            amount, rate = quote_usdt(fiat_amount)
            currency = "USDT"
            net = "erc20"
        else:
            amount, rate = quote_btc(fiat_amount)
            currency = "BTC"
            net = "bitcoin"
        return Quote(self.method, net, str(fiat_amount), str(amount), str(rate), currency)

    def create_payment(self, payment, order, network: str | None = None) -> PaymentIntent:
        if not self.is_configured():
            raise RuntimeError(f"{self.gateway} 尚未配置，请填写对应环境变量。")
        raise NotImplementedError(
            f"请按 README 接入 {self.gateway}：创建收款单并返回支付地址或托管收银台 URL。"
        )

    def confirm_sandbox(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        return PaymentResult(success=False, message="真实加密货币渠道需等待链上确认与 webhook。")

    def refund(self, payment, reason: str = "") -> RefundResult:
        if not self.is_configured():
            return RefundResult(success=False, message=f"{self.gateway} 尚未配置，无法退款。")
        raise NotImplementedError(f"请按 {self.gateway} 文档实现退款或人工出款流程。")
