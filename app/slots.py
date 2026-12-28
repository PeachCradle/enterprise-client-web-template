"""前端 UI 插槽。插件向命名插槽注入已转义的 HTML 片段。"""
from __future__ import annotations

from collections import defaultdict
from typing import Callable

from markupsafe import Markup, escape

SLOT_NAMES = (
    "layout.head",
    "layout.nav",
    "layout.footer",
    "home.hero",
    "home.after_featured",
    "product.after_summary",
    "checkout.before_form",
    "checkout.after_summary",
    "admin.sidebar",
    "admin.dashboard",
)

_slots: dict[str, list[Callable[[], str]]] = defaultdict(list)


def register_slot(name: str, renderer: Callable[[], str]) -> None:
    if name not in SLOT_NAMES:
        raise ValueError(f"未知插槽：{name}")
    _slots[name].append(renderer)


def render_slot(name: str) -> Markup:
    chunks: list[str] = []
    for renderer in _slots.get(name, []):
        try:
            html = renderer() or ""
        except Exception:
            html = ""
        if isinstance(html, Markup):
            chunks.append(html)
        else:
            chunks.append(escape(html))
    return Markup("").join(chunks)


def reset_slots() -> None:
    _slots.clear()


def slot_escape(text: str) -> str:
    return str(escape(text))
