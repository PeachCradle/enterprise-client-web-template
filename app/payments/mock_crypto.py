"""USDT (ERC20) / BTC 演示通道：生成收款地址、报价、过期时间，并用 webhook 确认到账。"""
from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import timedelta

from flask import current_app, url_for

from app.constants import NETWORK_BITCOIN, NETWORK_ERC20, PROVIDER_BTC, PROVIDER_USDT
from app.models import utcnow
from app.payments.base import PaymentIntent, PaymentProvider, PaymentResult, Quote, RefundResult
from app.payments.rates import quote_btc, quote_usdt


def _sandbox_address(method: str, token: str) -> str:
    digest = hashlib.sha256(f"{method}:{token}".encode()).hexdigest()
    if method == PROVIDER_BTC:
        return "bc1q" + digest[:38]
    return "0x" + digest[:40]


class MockCryptoProvider(PaymentProvider):
    sandbox = True

    def __init__(self, method: str):
        self.method = method
        self.code = method
        self.name = "USDT (ERC20)" if method == PROVIDER_USDT else "比特币 BTC"

    def is_configured(self) -> bool:
        return True

    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        if self.method == PROVIDER_USDT:
            amount, rate = quote_usdt(fiat_amount)
            net = NETWORK_ERC20
            currency = "USDT"
        else:
            amount, rate = quote_btc(fiat_amount)
            net = NETWORK_BITCOIN
            currency = "BTC"
        return Quote(
            method=self.method,
            network=net,
            fiat_amount=str(fiat_amount),
            crypto_amount=str(amount),
            exchange_rate=str(rate),
            currency=currency,
        )

    def create_payment(self, payment, order, network: str | None = None) -> PaymentIntent:
        quote = self.quote(order.total_amount)
        payment.method = self.method
        payment.network = quote.network
        payment.crypto_amount = quote.crypto_amount
        payment.exchange_rate = quote.exchange_rate
        payment.pay_address = _sandbox_address(self.method, payment.checkout_token)
        minutes = int(current_app.config.get("PAYMENT_EXPIRE_MINUTES", 30))
        payment.expires_at = utcnow() + timedelta(minutes=minutes)
        return PaymentIntent(
            provider=self.code,
            payment_no=payment.payment_no,
            checkout_url=url_for("shop.pay_crypto", token=payment.checkout_token),
            extra={"address": payment.pay_address, "amount": quote.crypto_amount, "network": quote.network},
        )

    def confirm_sandbox(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        extra = extra or {}
        expires = payment.expires_at
        if expires is not None:
            now = utcnow()
            if expires.tzinfo is None:
                from datetime import timezone

                expires = expires.replace(tzinfo=timezone.utc)
            if expires < now and payment.status == "unpaid":
                return PaymentResult(success=False, message="支付已过期，请重新发起。")
        if not succeed:
            return PaymentResult(success=False, message="链上支付未确认。")
        if payment.method == PROVIDER_BTC:
            tx = extra.get("tx_hash") or ("btc" + uuid.uuid4().hex)
        else:
            tx = extra.get("tx_hash") or ("0x" + uuid.uuid4().hex + uuid.uuid4().hex)
        return PaymentResult(success=True, provider_trade_no=tx, tx_hash=tx, message="沙箱链上确认成功", raw=extra)

    def refund(self, payment, reason: str = "") -> RefundResult:
        refund_hash = "refund_" + uuid.uuid4().hex[:24]
        return RefundResult(success=True, message="沙箱退款已记账", raw={"reason": reason, "refund_hash": refund_hash})

    def verify_webhook_signature(self, headers: dict, payload: dict) -> bool:
        secret = current_app.config.get("PAYMENT_WEBHOOK_SECRET", "")
        if not secret:
            return False
        signature = headers.get("X-Sandbox-Signature") or headers.get("x-sandbox-signature") or ""
        token = str(payload.get("token") or "")
        expected = hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature.encode(), expected.encode())

    def handle_webhook(self, headers: dict, payload: dict) -> PaymentResult:
        if not self.verify_webhook_signature(headers, payload):
            return PaymentResult(success=False, message="webhook 签名无效。")
        status = str(payload.get("status") or "").lower()
        tx = str(payload.get("tx_hash") or "")
        if status in {"paid", "confirmed", "finished"}:
            return PaymentResult(success=True, tx_hash=tx, provider_trade_no=tx, raw=payload)
        return PaymentResult(success=False, message="尚未确认到账。", raw=payload)


class MockUsdtProvider(MockCryptoProvider):
    def __init__(self):
        super().__init__(PROVIDER_USDT)


class MockBtcProvider(MockCryptoProvider):
    def __init__(self):
        super().__init__(PROVIDER_BTC)
