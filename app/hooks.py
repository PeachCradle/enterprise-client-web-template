"""动作钩子与过滤器总线。插件与核心模块通过名称订阅生命周期事件。"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable


class HookBus:
    def __init__(self) -> None:
        self._actions: dict[str, list[Callable]] = defaultdict(list)
        self._filters: dict[str, list[Callable]] = defaultdict(list)

    def on(self, name: str, callback: Callable | None = None, priority: int = 10):
        def decorator(fn: Callable) -> Callable:
            self._actions[name].append((priority, fn))
            self._actions[name].sort(key=lambda item: item[0])
            return fn

        if callback is None:
            return decorator
        decorator(callback)
        return callback

    def add_filter(self, name: str, callback: Callable | None = None, priority: int = 10):
        def decorator(fn: Callable) -> Callable:
            self._filters[name].append((priority, fn))
            self._filters[name].sort(key=lambda item: item[0])
            return fn

        if callback is None:
            return decorator
        decorator(callback)
        return callback

    def emit(self, name: str, **payload: Any) -> None:
        for _priority, callback in list(self._actions.get(name, [])):
            callback(**payload)

    def apply(self, name: str, value: Any, **payload: Any) -> Any:
        current = value
        for _priority, callback in list(self._filters.get(name, [])):
            current = callback(current, **payload)
        return current

    def listeners(self, name: str) -> list[str]:
        actions = [fn.__name__ for _p, fn in self._actions.get(name, [])]
        filters = [fn.__name__ for _p, fn in self._filters.get(name, [])]
        return actions + filters

    def reset(self) -> None:
        self._actions.clear()
        self._filters.clear()


hooks = HookBus()

CORE_EVENTS = (
    "before_order_create",
    "after_order_create",
    "after_payment_confirmed",
    "before_price_calculate",
    "on_user_login",
    "after_refund",
    "plugin_enabled",
    "plugin_disabled",
)
