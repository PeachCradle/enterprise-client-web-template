"""可插拔支付提供方：USDT、BTC、VISA。"""
from app.payments.registry import get_provider, list_providers

__all__ = ["get_provider", "list_providers"]
