"""VISA 演示通道。只保留品牌与后四位，绝不保存完整卡号或 CVC。"""
from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import datetime

from flask import current_app, url_for

from app.constants import NETWORK_CARD, PROVIDER_VISA
from app.payments.base import PaymentIntent, PaymentProvider, PaymentResult, Quote, RefundResult

TEST_CARDS = {
    "4242424242424242": True,
    "4000000000000002": False,
}


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def luhn_ok(number: str) -> bool:
    digits = [int(c) for c in number]
    checksum = 0
    parity = len(digits) % 2
    for i, d in enumerate(digits):
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        checksum += d
    return checksum % 10 == 0


class MockVisaProvider(PaymentProvider):
    code = PROVIDER_VISA
    name = "VISA 卡"
    method = PROVIDER_VISA
    sandbox = True

    def is_configured(self) -> bool:
        return True

    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        return Quote(
            method=self.method,
            network=NETWORK_CARD,
            fiat_amount=str(fiat_amount),
            crypto_amount="",
            exchange_rate="1",
            currency="CNY",
        )

    def create_payment(self, payment, order, network: str | None = None) -> PaymentIntent:
        payment.method = self.method
        payment.network = NETWORK_CARD
        payment.crypto_amount = None
        payment.exchange_rate = None
        payment.pay_address = ""
        payment.expires_at = None
        return PaymentIntent(
            provider=self.code,
            payment_no=payment.payment_no,
            checkout_url=url_for("shop.pay_card", token=payment.checkout_token),
        )

    def confirm_sandbox(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        extra = extra or {}
        number = _digits(str(extra.get("card_number") or ""))
        exp = str(extra.get("exp") or "")
        cvc = _digits(str(extra.get("cvc") or ""))
        # 立即丢弃原始卡资料：后续只使用后四位
        last4 = number[-4:] if len(number) >= 4 else ""
        brand = "VISA" if number.startswith("4") else ""
        extra_safe = {"last4": last4, "brand": brand}

        if not succeed:
            return PaymentResult(success=False, message="发卡行拒绝了该笔交易。", card_last4=last4, card_brand=brand, raw=extra_safe)
        if not number.startswith("4") or len(number) not in {13, 16} or not luhn_ok(number):
            return PaymentResult(success=False, message="请输入有效的 VISA 卡号。", raw=extra_safe)
        if not re.match(r"^(0[1-9]|1[0-2])\/\d{2}$", exp):
            return PaymentResult(success=False, message="有效期格式应为 MM/YY。", raw=extra_safe)
        exp_month, exp_year = int(exp[:2]), 2000 + int(exp[3:])
        now = datetime.now()
        if (exp_year, exp_month) < (now.year, now.month):
            return PaymentResult(success=False, message="该银行卡已过期，请检查有效期。", raw=extra_safe)
        if len(cvc) not in {3, 4}:
            return PaymentResult(success=False, message="请输入有效的安全码。", raw=extra_safe)
        if number in TEST_CARDS and TEST_CARDS[number] is False:
            return PaymentResult(success=False, message="演示卡被拒绝，请改用 4242 测试卡。", card_last4=last4, card_brand="VISA", raw=extra_safe)

        charge_id = "ch_sandbox_" + uuid.uuid4().hex[:16]
        return PaymentResult(
            success=True,
            provider_trade_no=charge_id,
            charge_id=charge_id,
            card_brand="VISA",
            card_last4=last4,
            message="沙箱扣款成功",
            raw=extra_safe,
        )

    def refund(self, payment, reason: str = "") -> RefundResult:
        return RefundResult(success=True, message="沙箱退款成功", raw={"reason": reason, "charge_id": payment.charge_id})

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
        if str(payload.get("status")) == "paid":
            charge_id = str(payload.get("charge_id") or "")
            return PaymentResult(success=True, charge_id=charge_id, provider_trade_no=charge_id, raw={"charge_id": charge_id})
        return PaymentResult(success=False, message="支付未完成。")
