"""数据库站点设置：初始化、读取、校验和安全渲染。"""
from __future__ import annotations

import json
import re

from email_validator import EmailNotValidError, validate_email
from flask import current_app, g, has_app_context
from markupsafe import Markup, escape
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.config import parse_bool
from app.extensions import db
from app.models import SiteSetting
from app.site_defaults import BASE_DEFAULTS, PAYMENT_SWITCHES

# key -> (显示名称, 最大长度, 是否必填)
FIELDS = {
    "site_name": ("网站名称", 60, True),
    "site_tagline": ("网站标语", 120, False),
    "footer_copyright": ("页脚版权信息", 200, False),
    "support_email": ("客服邮箱", 120, False),
    "support_contact": ("客服联系方式", 300, False),
    "currency_symbol": ("货币符号", 5, True),
    "enable_visa": ("VISA 支付", 5, False),
    "enable_usdt_eth": ("USDT-ETH 支付", 5, False),
    "enable_btc": ("BTC 支付", 5, False),
    "demo_banner_text": ("演示模式提示", 200, True),
    "terms_content": ("服务条款", 15000, True),
    "privacy_content": ("隐私政策", 15000, True),
    "refund_content": ("退款与售后政策", 15000, True),
    "invoice_seller_name": ("发票销售方名称", 120, True),
    "invoice_seller_tax_id": ("发票销售方税号", 60, False),
    "invoice_seller_address": ("发票销售方地址", 200, False),
    "invoice_seller_phone": ("发票销售方电话", 60, False),
}
MULTILINE = {"support_contact", "terms_content", "privacy_content", "refund_content"}
LEGAL_KEYS = {"terms_content", "privacy_content", "refund_content"}


class SettingsError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("；".join(errors))
        self.errors = errors


def default_settings() -> dict[str, str]:
    cfg = current_app.config
    values = dict(BASE_DEFAULTS)
    brand = str(cfg.get("BRAND_NAME") or BASE_DEFAULTS["site_name"]).strip()
    values["site_name"] = brand
    for key in ("invoice_seller_name", "invoice_seller_tax_id", "invoice_seller_address", "invoice_seller_phone"):
        if key.upper() in cfg:
            values[key] = str(cfg.get(key.upper()) or "")
    # 使用自定义站点名称且未单独设置销售方时，发票销售方跟随站点名称
    if brand != BASE_DEFAULTS["site_name"] and values["invoice_seller_name"] == BASE_DEFAULTS["invoice_seller_name"]:
        values["invoice_seller_name"] = brand
    for key, value in (cfg.get("SITE_DEFAULTS") or {}).items():
        if key not in values:
            continue
        if key in PAYMENT_SWITCHES.values():
            values[key] = "true" if parse_bool(key.upper(), value, True) else "false"
        else:
            values[key] = str(value).strip()
    if not values["currency_symbol"]:
        values["currency_symbol"] = BASE_DEFAULTS["currency_symbol"]
    if not values["demo_banner_text"]:
        values["demo_banner_text"] = BASE_DEFAULTS["demo_banner_text"]
    return values


def clear_cache() -> None:
    if has_app_context():
        g.pop("_site_settings", None)


def init_site_settings() -> None:
    """创建缺失的设置表并补齐默认值；不覆盖管理员已保存的内容。"""
    SiteSetting.__table__.create(bind=db.engine, checkfirst=True)
    defaults = default_settings()
    existing = {row.key for row in SiteSetting.query.all()}
    missing = [key for key in defaults if key not in existing]
    if missing:
        try:
            for key in missing:
                db.session.add(SiteSetting(key=key, value=defaults[key]))
            db.session.commit()
        except IntegrityError:
            # 多个进程同时首次启动时，另一个进程可能已经写入
            db.session.rollback()
            existing = {row.key for row in SiteSetting.query.all()}
            for key in defaults:
                if key not in existing:
                    db.session.add(SiteSetting(key=key, value=defaults[key]))
            db.session.commit()
    clear_cache()


def get_settings() -> dict[str, str]:
    cached = g.get("_site_settings")
    if cached is not None:
        return dict(cached)
    values = default_settings()
    try:
        for row in SiteSetting.query.all():
            if row.key in values and row.value is not None:
                values[row.key] = row.value
    except SQLAlchemyError:
        # 错误页面仍应能显示；不在读取时修改数据库
        current_app.logger.exception("读取站点设置失败，暂时使用默认设置。")
        db.session.rollback()
    g._site_settings = dict(values)
    return values


def payment_enabled(code: str | None) -> bool:
    key = PAYMENT_SWITCHES.get((code or "usdt").lower())
    if key is None:
        return False
    return get_settings().get(key) == "true"


def enabled_payment_methods() -> list[str]:
    settings = get_settings()
    return [code for code in ("usdt", "btc", "visa") if settings.get(PAYMENT_SWITCHES[code]) == "true"]


def validate_settings(data: dict) -> dict[str, str]:
    errors: list[str] = []
    clean: dict[str, str] = {}
    for key, raw in data.items():
        if key not in FIELDS:
            errors.append(f"未知的设置项：{key}")
            continue
        label, limit, required = FIELDS[key]
        value = str(raw if raw is not None else "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if key in PAYMENT_SWITCHES.values():
            if value not in {"true", "false"}:
                errors.append(f"{label}的开关值无效。")
            clean[key] = value
            continue
        if required and not value:
            errors.append(f"{label}不能为空。")
        if len(value) > limit:
            errors.append(f"{label}不能超过 {limit} 个字符。")
        allowed_controls = {"\n", "\t"} if key in MULTILINE else set()
        if any((ord(ch) < 32 and ch not in allowed_controls) or ord(ch) == 127 for ch in value):
            errors.append(f"{label}包含不允许的控制字符。")
        if key == "support_email" and value:
            try:
                validate_email(value, check_deliverability=False)
            except EmailNotValidError:
                # example.com 等保留域名可作为模板占位；仍要求基本格式正确
                if not re.fullmatch(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", value):
                    errors.append("请输入有效的客服邮箱。")
                elif value.rsplit("@", 1)[1].lower() not in {"example.com", "example.org", "example.net"}:
                    errors.append("请输入有效的客服邮箱。")
        clean[key] = value
    return clean, errors  # type: ignore[return-value]


def save_settings(data: dict, actor=None) -> list[str]:
    """校验并保存设置；每个变更项写入一条审计日志，同一事务提交。"""
    from app.security import audit

    clean, errors = validate_settings(data)
    current = get_settings()
    merged = dict(current)
    merged.update(clean)
    if not any(merged.get(key) == "true" for key in PAYMENT_SWITCHES.values()):
        errors.append("请至少启用一种支付方式。")
    if errors:
        raise SettingsError(errors)

    changed = [key for key, value in clean.items() if current.get(key) != value]
    if not changed:
        return []
    try:
        for key in changed:
            row = db.session.get(SiteSetting, key)
            if row is None:
                db.session.add(SiteSetting(key=key, value=clean[key]))
            else:
                row.value = clean[key]
            old, new = current.get(key, ""), clean[key]
            if key in LEGAL_KEYS:
                detail = f"{FIELDS[key][0]}已更新（{len(old)} → {len(new)} 字符）"
            else:
                detail = json.dumps({"old": old[:180], "new": new[:180]}, ensure_ascii=False)
            audit("site_settings.update", detail=detail[:500], actor=actor, target=key)
        db.session.commit()
    except Exception:
        db.session.rollback()
        clear_cache()
        raise
    clear_cache()
    return changed


def delete_setting(key: str, actor=None) -> None:
    """删除单个设置项，使其恢复为环境配置中的默认值。"""
    from app.security import audit

    if key not in FIELDS:
        raise SettingsError([f"未知的设置项：{key}"])
    current = get_settings()
    defaults = default_settings()
    merged = dict(current)
    merged[key] = defaults[key]
    if not any(merged.get(k) == "true" for k in PAYMENT_SWITCHES.values()):
        raise SettingsError(["请至少启用一种支付方式。"])
    row = db.session.get(SiteSetting, key)
    if row is not None:
        db.session.delete(row)
        audit("site_settings.delete", detail=f"恢复默认值：{FIELDS[key][0]}", actor=actor, target=key)
        db.session.commit()
    clear_cache()


def format_copyright(settings: dict, year: int) -> str:
    return (
        settings.get("footer_copyright", "")
        .replace("{year}", str(year))
        .replace("{site_name}", settings.get("site_name", ""))
    )


def _tag(name: str, content) -> Markup:
    """用固定标签包裹内容；Markup 的格式化会自动转义普通字符串。"""
    templates = {
        "h2": Markup("<h2>%s</h2>"),
        "h3": Markup("<h3>%s</h3>"),
        "h4": Markup("<h4>%s</h4>"),
        "p": Markup("<p>%s</p>"),
        "li": Markup("<li>%s</li>"),
        "blockquote": Markup("<blockquote>%s</blockquote>"),
        "strong": Markup("<strong>%s</strong>"),
    }
    return templates[name] % (content,)


def _inline(text: str) -> Markup:
    """行内 Markdown：所有文本均转义，仅支持 **加粗**。"""
    parts = re.split(r"\*\*(.+?)\*\*", text)
    result = Markup("")
    for index, part in enumerate(parts):
        result += _tag("strong", part) if index % 2 else escape(part)
    return result


def render_legal(content: str, site_name: str = "") -> Markup:
    """渲染安全的 Markdown 子集。原始 HTML 一律转义，不执行任何脚本。"""
    text = (content or "").replace("{site_name}", site_name)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[Markup] = []
    paragraph: list[str] = []
    list_type: str | None = None

    def flush_paragraph():
        if paragraph:
            out.append(_tag("p", Markup("<br>").join(_inline(p) for p in paragraph)))
            paragraph.clear()

    def close_list():
        nonlocal list_type
        if list_type:
            out.append(Markup("</ul>") if list_type == "ul" else Markup("</ol>"))
            list_type = None

    for raw in lines:
        line = raw.strip()
        if not line:
            flush_paragraph()
            close_list()
            continue
        heading = re.match(r"^(#{1,4})\s+(.+)$", line)
        bullet = re.match(r"^[-*+]\s+(.+)$", line)
        ordered = re.match(r"^\d+[.)]\s+(.+)$", line)
        if heading:
            flush_paragraph()
            close_list()
            level = min(4, max(2, len(heading.group(1))))
            out.append(_tag(f"h{level}", _inline(heading.group(2))))
        elif bullet or ordered:
            flush_paragraph()
            kind = "ul" if bullet else "ol"
            if list_type != kind:
                close_list()
                out.append(Markup("<ul>") if kind == "ul" else Markup("<ol>"))
                list_type = kind
            item = (bullet or ordered).group(1)
            out.append(_tag("li", _inline(item)))
        elif line.startswith(">"):
            flush_paragraph()
            close_list()
            out.append(_tag("blockquote", _inline(line[1:].strip())))
        elif line in {"---", "***"}:
            flush_paragraph()
            close_list()
            out.append(Markup("<hr>"))
        else:
            close_list()
            paragraph.append(line)
    flush_paragraph()
    close_list()
    return Markup("\n").join(out)
