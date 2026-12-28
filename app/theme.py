"""主题 token：强调色、圆角、品牌副标题与 Logo，兼容浅色/深色。"""
from __future__ import annotations

import json
import re

from app.extensions import db
from app.models import SiteSetting

THEME_DEFAULTS = {
    "theme_accent": "#0071e3",
    "theme_radius": "22",
    "theme_subtitle": "",
    "theme_logo": "",
}

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def ensure_theme_defaults() -> None:
    """主题 token 使用内存默认值；仅在管理员保存后写入数据库，避免改动 V6 设置键集合。"""
    return


def get_theme() -> dict[str, str]:
    values = dict(THEME_DEFAULTS)
    for key in THEME_DEFAULTS:
        row = db.session.get(SiteSetting, key)
        if row and row.value is not None:
            values[key] = row.value
    return values


def save_theme(data: dict) -> dict[str, str]:
    accent = str(data.get("theme_accent") or THEME_DEFAULTS["theme_accent"]).strip()
    if not HEX_RE.match(accent):
        raise ValueError("强调色必须是 #RRGGBB 格式。")
    try:
        radius = int(str(data.get("theme_radius") or "22"))
    except ValueError as exc:
        raise ValueError("圆角必须是数字。") from exc
    radius = max(8, min(36, radius))
    subtitle = str(data.get("theme_subtitle") or "").strip()[:120]
    if any(token in subtitle.lower() for token in ("<", ">", "javascript:", "expression(", "@import", "url(")):
        raise ValueError("品牌副标题包含不安全内容。")
    logo = str(data.get("theme_logo") or "").strip()[:255]
    if logo:
        lowered = logo.lower()
        if ".." in logo or any(ch in logo for ch in "\"'<> \t\r\n"):
            raise ValueError("Logo 地址包含非法字符。")
        if not (logo.startswith("/static/") or logo.startswith("https://")):
            raise ValueError("Logo 地址只允许 /static/ 或 https:// 开头。")
        if any(token in lowered for token in ("javascript:", "data:", "vbscript:")):
            raise ValueError("Logo 地址协议不被允许。")
    payload = {
        "theme_accent": accent,
        "theme_radius": str(radius),
        "theme_subtitle": subtitle,
        "theme_logo": logo,
    }
    for key, value in payload.items():
        row = db.session.get(SiteSetting, key)
        if row is None:
            db.session.add(SiteSetting(key=key, value=value))
        else:
            row.value = value
    db.session.commit()
    return payload


def theme_css() -> str:
    theme = get_theme()
    accent = theme["theme_accent"] if HEX_RE.match(theme.get("theme_accent") or "") else THEME_DEFAULTS["theme_accent"]
    try:
        radius_num = int(str(theme.get("theme_radius") or THEME_DEFAULTS["theme_radius"]))
    except ValueError:
        radius_num = int(THEME_DEFAULTS["theme_radius"])
    radius = str(max(8, min(36, radius_num)))
    return (
        ":root{"
        f"--accent:{accent};"
        f"--accent-hover:{accent};"
        f"--radius:{radius}px;"
        f"--radius-lg:{int(radius) + 6}px;"
        "}"
        f'[data-theme="dark"]{{--accent:{accent};--accent-hover:{accent};}}'
    )


def export_config_bundle() -> dict:
    from app.features import all_flags
    from app.site_settings import get_settings

    return {"settings": get_settings(), "theme": get_theme(), "features": all_flags()}


def import_config_bundle(payload: dict) -> None:
    from app.features import DEFAULT_FLAGS, set_flag
    from app.site_settings import save_settings

    if not isinstance(payload, dict):
        raise ValueError("配置文件必须是 JSON 对象。")
    settings = payload.get("settings") or {}
    if settings:
        save_settings(settings)
    theme = payload.get("theme") or {}
    if theme:
        save_theme(theme)
    features = payload.get("features") or {}
    for key, enabled in features.items():
        if key in DEFAULT_FLAGS:
            set_flag(key, bool(enabled))
