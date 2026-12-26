"""演示汇率。生产环境应改为网关实时报价。"""
from __future__ import annotations

from decimal import Decimal, ROUND_UP

from flask import current_app


def usdt_rate() -> Decimal:
    return Decimal(str(current_app.config.get("USDT_CNY_RATE", "7.20")))


def btc_rate() -> Decimal:
    return Decimal(str(current_app.config.get("BTC_CNY_RATE", "680000")))


def quote_usdt(fiat_amount) -> tuple[Decimal, Decimal]:
    rate = usdt_rate()
    amount = (Decimal(str(fiat_amount)) / rate).quantize(Decimal("0.000001"), rounding=ROUND_UP)
    return amount, rate


def quote_btc(fiat_amount) -> tuple[Decimal, Decimal]:
    rate = btc_rate()
    amount = (Decimal(str(fiat_amount)) / rate).quantize(Decimal("0.00000001"), rounding=ROUND_UP)
    return amount, rate
