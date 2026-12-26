"""Stripe 银行卡适配器占位。

生产接入：
1. 设置 CARD_GATEWAY=stripe、PAYMENT_MODE=live
2. 配置 STRIPE_SECRET_KEY、STRIPE_PUBLISHABLE_KEY、STRIPE_WEBHOOK_SECRET
3. create_payment 创建 Checkout Session 或 PaymentIntent，跳转 Stripe 托管页
4. webhook /pay/webhook/stripe 在 payment_intent.succeeded 后入账
5. 退款调用 Refund.create

本系统永不接触或存储完整卡号、有效期与 CVC；这些数据只进入 Stripe。
演示环境默认使用 MockVisaProvider，测试卡 4242 4242 4242 4242。
"""
from __future__ import annotations

from flask import current_app

from app.constants import NETWORK_CARD, PROVIDER_VISA
from app.payments.base import PaymentIntent, PaymentProvider, PaymentResult, Quote, RefundResult


class StripeCardProvider(PaymentProvider):
    code = PROVIDER_VISA
    name = "VISA 卡"
    method = PROVIDER_VISA
    sandbox = False

    def is_configured(self) -> bool:
        cfg = current_app.config
        return bool(cfg.get("STRIPE_SECRET_KEY") and cfg.get("STRIPE_PUBLISHABLE_KEY"))

    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        return Quote(PROVIDER_VISA, NETWORK_CARD, str(fiat_amount), "", "1", "CNY")

    def create_payment(self, payment, order, network: str | None = None) -> PaymentIntent:
        if not self.is_configured():
            raise RuntimeError("Stripe 尚未配置。请设置 STRIPE_SECRET_KEY 与 STRIPE_PUBLISHABLE_KEY。")
        raise NotImplementedError("请接入 Stripe Checkout / PaymentIntents 后实现 create_payment。")

    def confirm_sandbox(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        return PaymentResult(success=False, message="Stripe 支付需在托管收银台完成。")

    def refund(self, payment, reason: str = "") -> RefundResult:
        if not self.is_configured():
            return RefundResult(success=False, message="Stripe 尚未配置，无法退款。")
        raise NotImplementedError("请调用 Stripe Refund API 实现退款。")
