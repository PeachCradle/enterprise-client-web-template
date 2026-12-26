"""支付提供方接口。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Quote:
    method: str
    network: str
    fiat_amount: str
    crypto_amount: str
    exchange_rate: str
    currency: str


@dataclass
class PaymentIntent:
    provider: str
    payment_no: str
    checkout_url: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class PaymentResult:
    success: bool
    provider_trade_no: str = ""
    tx_hash: str = ""
    charge_id: str = ""
    card_brand: str = ""
    card_last4: str = ""
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class RefundResult:
    success: bool
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class PaymentProvider(ABC):
    code: str = ""
    name: str = ""
    method: str = ""
    sandbox: bool = True

    @abstractmethod
    def is_configured(self) -> bool:
        """是否具备发起支付的配置。沙箱通道始终可用。"""

    @abstractmethod
    def quote(self, fiat_amount, network: str | None = None) -> Quote:
        """按当前汇率报价。银行卡通道返回原币金额。"""

    @abstractmethod
    def create_payment(self, payment, order, network: str | None = None) -> PaymentIntent:
        """创建支付单：加密货币返回地址/二维码页，银行卡返回收银台。"""

    @abstractmethod
    def confirm_sandbox(self, payment, succeed: bool = True, extra: dict | None = None) -> PaymentResult:
        """沙箱确认。真实渠道应通过 webhook 完成。"""

    @abstractmethod
    def refund(self, payment, reason: str = "") -> RefundResult:
        """退款。加密货币演示通道记一笔退款哈希；银行卡走处理器退款。"""

    def handle_webhook(self, headers: dict, payload: dict) -> PaymentResult:
        return PaymentResult(success=False, message="该渠道尚未接入 webhook。")

    def verify_webhook_signature(self, headers: dict, payload: dict) -> bool:
        """回调签名是否有效。未接入 webhook 的渠道一律视为无效。"""
        return False
